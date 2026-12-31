//! The textures the map is drawn into and weft shows, on the GPU all the way. This is the only
//! place with `unsafe`: it hands Metal objects from one library to the other.
#![allow(unsafe_code)]

use std::collections::HashMap;
use std::ffi::c_void;
use std::fmt;
use std::ptr::NonNull;
use std::sync::Arc;
use std::sync::mpsc::{Receiver, Sender, channel};

use mln_rs::mln_gfx::Size as Pixels;
use mln_rs::mln_mtl::{self, BorrowedTextures};
use mln_rs::mln_style::size::Size;
use mln_rs::*;
use objc2::rc::Retained;
use objc2::runtime::ProtocolObject;
use objc2_metal::*;
use weft_gfx::{NativeTexture, RendererId};

/// One is shown, one is waited for by the GPU, one is drawn into.
const RING: usize = 3;

type Texture = Retained<ProtocolObject<dyn MTLTexture>>;
type Event = Retained<ProtocolObject<dyn MTLSharedEvent>>;
/// Which set of textures, and which one of it.
type Slot = (u64, usize);

/// The logical size of the map, and the pixels to one of its units.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Extent {
    pub width: u32,
    pub height: u32,
    pub scale: f64,
}

impl Extent {
    pub fn pixels(self) -> (u32, u32) {
        let of = |v: u32| (f64::from(v) * self.scale) as u32;
        (of(self.width), of(self.height))
    }

    fn logical(self) -> Size {
        Size::new(self.width, self.height)
    }
}

struct Held {
    texture: Texture,
    /// Signalled with this value once the map's GPU work on the texture is done.
    drawn: (Event, u64),
    slot: Slot,
    back: Sender<Slot>,
}

// SAFETY: Metal lets textures and shared events be used from any thread, and nothing here
// changes them after they are made.
unsafe impl Send for Held {}
// SAFETY: as above.
unsafe impl Sync for Held {}

impl Drop for Held {
    fn drop(&mut self) {
        // The map may be gone, and then nobody waits for the slot.
        let _ = self.back.send(self.slot);
    }
}

/// A drawn frame. Its texture goes back to the map when weft and its GPU work let go of it.
struct Shown(Arc<Held>);

impl fmt::Debug for Shown {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("a frame of the map")
    }
}

impl NativeTexture for Shown {
    fn import(
        &self,
        _: &RendererId,
        device: &wgpu::Device,
        queue: &wgpu::Queue,
    ) -> Option<wgpu::Texture> {
        use wgpu::hal::api::Metal;
        // SAFETY: the raw objects are borrowed, and only while the wgpu ones live.
        let (d, q) = unsafe { (device.as_hal::<Metal>()?, queue.as_hal::<Metal>()?) };
        let held = &self.0;
        let theirs: *const ProtocolObject<dyn MTLDevice> = &**d.raw_device();
        if Retained::as_ptr(&held.texture.device()) != theirs {
            return None; // weft draws on another GPU of this Mac
        }
        // weft's queue waits for the map's GPU work, so that no thread does.
        let wait = q.as_raw().commandBuffer()?;
        wait.encodeWaitForEvent_value(ProtocolObject::from_ref(&*held.drawn.0), held.drawn.1);
        wait.commit();

        let (width, height) = (held.texture.width() as u32, held.texture.height() as u32);
        let format = wgpu::TextureFormat::Bgra8Unorm;
        let keep = Arc::clone(held);
        // SAFETY: a live 2D BGRA8Unorm texture of this size with one level and one layer, and
        // `keep` lets the map draw into it again only once wgpu has dropped it.
        let raw = unsafe {
            wgpu::hal::metal::Device::texture_from_raw(
                held.texture.clone(),
                format,
                MTLTextureType::Type2D,
                1,
                1,
                wgpu::hal::CopyExtent { width, height, depth: 1 },
                Some(Box::new(move || drop(keep))),
            )
        };
        let about = wgpu::TextureDescriptor {
            label: Some("map"),
            size: wgpu::Extent3d { width, height, depth_or_array_layers: 1 },
            mip_level_count: 1,
            sample_count: 1,
            dimension: wgpu::TextureDimension::D2,
            format,
            usage: wgpu::TextureUsages::TEXTURE_BINDING,
            view_formats: &[],
        };
        // SAFETY: `raw` is of this device, is as `about` says, and has been drawn.
        Some(unsafe {
            device.create_texture_from_hal::<Metal>(raw, &about, wgpu::TextureUses::RESOURCE)
        })
    }
}

pub struct Frames {
    device: mln_mtl::Device,
    textures: Vec<Texture>,
    /// Grows with every new set of textures.
    set: u64,
    out: HashMap<usize, AcquiredFrame>,
    back: (Sender<Slot>, Receiver<Slot>),
}

impl Frames {
    /// Has `map` draw into textures of this size.
    pub fn attach(map: &mut Map, extent: Extent) -> Result<Frames, Error> {
        let device = mln_mtl::Device::new(None).map_err(|e| Error::failed(e.message))?;
        let textures = textures(&device, extent)?;
        map.set_target(MapTarget::Borrowed {
            size: extent.logical(),
            ring: ring(&textures, extent),
            device: Device::Metal(device.clone()),
            producer_sync_kinds: SyncKinds::of(&[SyncKind::MetalSharedEvent]),
        })?;
        Ok(Frames { device, textures, set: 0, out: HashMap::new(), back: channel() })
    }

    pub fn resize(&mut self, map: &mut Map, extent: Extent) -> Result<(), Error> {
        let textures = textures(&self.device, extent)?;
        // weft may still show an old one, and keeps its texture: the map only forgets it.
        for (_, frame) in self.out.drain() {
            map.discard_frame(frame).map_err(|e| e.error)?;
        }
        self.set += 1;
        self.textures = textures;
        let logical = LogicalExtent { size: extent.logical(), scale_factor: extent.scale };
        // Nothing waits for the map to be done with the old ones: whatever Metal still draws
        // into, it keeps.
        map.set_ring(logical, ring(&self.textures, extent))?;
        Ok(())
    }

    /// Gives the map the textures back that weft is done with.
    pub fn give_back(&mut self, map: &mut Map) -> Result<(), Error> {
        while let Ok((set, slot)) = self.back.1.try_recv() {
            if set == self.set
                && let Some(frame) = self.out.remove(&slot)
            {
                let done = ConsumerSync::of(GpuSync::of(SyncKind::CpuComplete));
                map.release_frame(frame, done).map_err(|e| e.error)?;
            }
        }
        Ok(())
    }

    /// The frame that was drawn last.
    pub fn take(&mut self, map: &mut Map) -> Result<Option<Arc<dyn NativeTexture>>, Error> {
        let Some(frame) = map.acquire_frame()? else { return Ok(None) };
        let (sync, slot) = (frame.producer_sync(), frame.slot());
        self.out.insert(slot, frame);
        let event = NonNull::new(sync.handle as *mut c_void).and_then(|event| {
            // SAFETY: the map was asked for `MetalSharedEvent` syncs, whose handle is a live
            // `id<MTLSharedEvent>`. It is retained here.
            unsafe { Retained::retain(event.as_ptr().cast::<ProtocolObject<dyn MTLSharedEvent>>()) }
        });
        let event = event.ok_or_else(|| Error::failed("the map gave no event for its frame"))?;
        Ok(Some(Arc::new(Shown(Arc::new(Held {
            texture: self.textures[slot].clone(),
            drawn: (event, sync.value),
            slot: (self.set, slot),
            back: self.back.0.clone(),
        })))))
    }
}

fn textures(device: &mln_mtl::Device, extent: Extent) -> Result<Vec<Texture>, Error> {
    let (width, height) = extent.pixels();
    // SAFETY: plain values, and a size that is not zero (`SiteMap::show`).
    let about = unsafe {
        MTLTextureDescriptor::texture2DDescriptorWithPixelFormat_width_height_mipmapped(
            MTLPixelFormat::BGRA8Unorm,
            width as usize,
            height as usize,
            false,
        )
    };
    about.setUsage(MTLTextureUsage::RenderTarget | MTLTextureUsage::ShaderRead);
    about.setStorageMode(MTLStorageMode::Private);
    let one = || device.device().newTextureWithDescriptor(&about);
    (0..RING)
        .map(|_| one().ok_or_else(|| Error::failed("there is no graphics memory left")))
        .collect()
}

fn ring(textures: &[Texture], extent: Extent) -> BorrowedRing {
    let (width, height) = extent.pixels();
    BorrowedRing::metal(BorrowedTextures {
        textures: textures.to_vec(),
        size: Pixels::new(width, height),
        depth_textures: Vec::new(),
    })
}
