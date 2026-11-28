// Hero — dark, big type, DigiRES copy, interactive board on the right
function Hero() {
  return (
    <section style={{ position:'relative', padding:'96px 64px 48px', display:'grid', gridTemplateColumns:'1.1fr 1fr', gap:64, alignItems:'center', maxWidth:1440, margin:'0 auto' }}>
      <div style={{ display:'flex', flexDirection:'column', gap:24 }}>
        <a href="#" style={{ alignSelf:'flex-start', display:'inline-flex', alignItems:'center', gap:8, background:'rgba(21,21,21,0.6)', border:'1px solid #3F3F3F', color:'#EDEDED', borderRadius:999, padding:'6px 12px 6px 6px', font:'500 12px "Be Vietnam Pro"', textDecoration:'none' }}>
          <span style={{ background:'#17A957', color:'#fff', borderRadius:999, padding:'2px 8px', font:'700 11px "Be Vietnam Pro"' }}>NEW</span>
          EU-funded · CETP-2023-00493 →
        </a>
        <h1 style={{ font:'800 72px/1.02 "Be Vietnam Pro"', letterSpacing:'-0.035em', color:'#fff', margin:0 }}>
          District energy flows<br/>
          <span style={{ color:'#7EE27E' }}>when everything clicks.</span>
        </h1>
        <p style={{ font:'400 18px/1.55 "Be Vietnam Pro"', color:'#959595', margin:0, maxWidth:520 }}>
          DigiRES gives prosumers and aggregators one platform to model assets, calculate flexibility, and access EU energy markets — across NL, SE, and BE.
        </p>
        <div style={{ display:'flex', gap:12, marginTop:4 }}>
          <a href="#" style={{ background:'#17A957', color:'#fff', border:'1px solid rgba(120,220,160,.5)', borderRadius:12, padding:'12px 20px', font:'600 14px "Be Vietnam Pro"', textDecoration:'none' }}>Get Started — Free</a>
          <a href="#" style={{ background:'#151515', color:'#fff', border:'1px solid #3F3F3F', borderRadius:12, padding:'12px 20px', font:'600 14px "Be Vietnam Pro"', textDecoration:'none' }}>View Demo Sites</a>
        </div>
        <div style={{ display:'flex', alignItems:'center', gap:16, marginTop:8 }}>
          <div style={{ display:'flex' }}>
            {['#17A957','#22c55e','#F2C94C','#3b82f6','#7c3aed'].map((c,i) => (
              <div key={i} style={{ width:28, height:28, borderRadius:'50%', background:c, border:'2px solid #0a0a0a', marginLeft: i===0 ? 0 : -8 }} />
            ))}
          </div>
          <div style={{ font:'400 12px/1.4 "Be Vietnam Pro"', color:'#959595' }}>
            <strong style={{ color:'#fff', fontWeight:600 }}>EU partners</strong> — TU Delft · KTH · KU Leuven · Alliander
          </div>
        </div>
      </div>
      <InteractiveBoard />
    </section>
  );
}
window.Hero = Hero;
