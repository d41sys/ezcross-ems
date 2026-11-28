// InteractiveBoard — tiltable DigiRES-themed card with live theme controls
function InteractiveBoard() {
  const [shape, setShape] = React.useState('rounded');
  const [accent, setAccent] = React.useState('green');
  const [surface, setSurface] = React.useState('filled');
  const [liked, setLiked] = React.useState(false);
  const [likes, setLikes] = React.useState(847);

  const accentMap = {
    green:  { hex:'#17A957', border:'rgba(120,220,160,.5)', light:'#7EE27E' },
    solar:  { hex:'#F2C94C', border:'rgba(242,201,76,.5)',  light:'#F7E08A' },
    wind:   { hex:'#3b82f6', border:'rgba(90,147,252,.5)',  light:'#93c5fd' },
    violet: { hex:'#7c3aed', border:'rgba(149,133,250,.5)', light:'#a78bfa' },
    ember:  { hex:'#f97316', border:'rgba(251,146,60,.5)',  light:'#fdba74' },
  };
  const a = accentMap[accent];
  const radius = { rounded:20, soft:12, sharp:4 }[shape];
  const innerRadius = { rounded:14, soft:8, sharp:2 }[shape];
  const cardBg = surface === 'translucent' ? 'rgba(21,21,21,0.55)' : '#151515';
  const cardBorder = surface === 'translucent' ? 'rgba(149,149,149,0.35)' : '#3F3F3F';

  const ref = React.useRef(null);
  const [tilt, setTilt] = React.useState({ x:0, y:0 });
  const onMove = (e) => {
    const r = ref.current.getBoundingClientRect();
    const px = (e.clientX - r.left) / r.width - 0.5;
    const py = (e.clientY - r.top) / r.height - 0.5;
    setTilt({ x: -py * 8, y: px * 8 });
  };
  const onLeave = () => setTilt({ x:0, y:0 });

  const Chip = ({ active, onClick, children }) => (
    <button onClick={onClick} style={{ background: active ? '#fff' : '#0a0a0a', color: active ? '#0a0a0a' : '#EDEDED', border: active ? '1px solid #fff' : '1px solid #3F3F3F', borderRadius:8, padding:'6px 10px', font:'500 12px "Be Vietnam Pro"', cursor:'pointer', transition:'all .15s ease-out' }}>{children}</button>
  );
  const Swatch = ({ name, hex, active, onClick }) => (
    <button onClick={onClick} title={name} style={{ width:22, height:22, borderRadius:'50%', background:hex, border: active ? '2px solid #fff' : '2px solid #3F3F3F', padding:0, cursor:'pointer', boxShadow: active ? `0 0 0 3px ${hex}44` : 'none', transition:'all .15s ease-out' }} />
  );

  return (
    <div style={{ perspective:1200, display:'flex', flexDirection:'column', gap:16 }}>
      {/* Card */}
      <div ref={ref} onMouseMove={onMove} onMouseLeave={onLeave} style={{ position:'relative', background:cardBg, border:`1px solid ${cardBorder}`, borderRadius:radius, padding:16, transform:`rotateX(${tilt.x}deg) rotateY(${tilt.y}deg)`, transformStyle:'preserve-3d', transition:'transform .2s ease-out', boxShadow:`0 20px 60px rgba(0,0,0,0.5), 0 0 120px ${a.hex}22`, backdropFilter: surface==='translucent' ? 'blur(20px)' : 'none' }}>
        <div style={{ display:'flex', alignItems:'center', gap:10, padding:'4px 6px 12px' }}>
          <div style={{ width:24, height:24, borderRadius:'50%', background:`linear-gradient(135deg,${a.hex},${a.light})`, border:'1px solid #3F3F3F' }} />
          <span style={{ font:'500 13px "Be Vietnam Pro"', color:'#fff' }}>Amsterdam District</span>
          <span style={{ marginLeft:'auto', font:'500 11px "Be Vietnam Pro"', color:'#959595' }}>live</span>
        </div>
        {/* Media — energy asset visual */}
        <div style={{ position:'relative', aspectRatio:'16/9', borderRadius:innerRadius, overflow:'hidden', border:'1px solid #3F3F3F', background:`radial-gradient(ellipse at 30% 40%, ${a.hex} 0%, transparent 55%), radial-gradient(ellipse at 80% 70%, #17A957 0%, transparent 60%), radial-gradient(ellipse at 50% 50%, ${a.light}44 0%, transparent 70%), #0a0a0a` }}>
          <div style={{ position:'absolute', inset:0, background:'radial-gradient(circle at 50% 50%, transparent 40%, rgba(0,0,0,.8) 100%)' }} />
          <div style={{ position:'absolute', top:12, left:12, font:'700 11px "Be Vietnam Pro"', color:'#fff', background:'rgba(0,0,0,.5)', border:'1px solid rgba(255,255,255,.2)', borderRadius:999, padding:'2px 8px', backdropFilter:'blur(8px)' }}>
            Battery · 200 kWh · Solar PV 120 kW
          </div>
          {/* KPI row overlay */}
          <div style={{ position:'absolute', bottom:10, left:10, right:10, display:'flex', gap:6 }}>
            {[{v:'73%',l:'Self-use'},{v:'2.4 MW',l:'Flex'},{v:'142 t',l:'CO₂/yr'}].map(k => (
              <div key={k.l} style={{ flex:1, background:'rgba(0,0,0,.55)', border:'1px solid rgba(255,255,255,.12)', borderRadius:8, padding:'6px 8px', backdropFilter:'blur(8px)' }}>
                <div style={{ font:`700 14px/1 "Be Vietnam Pro"`, color:a.light }}>{k.v}</div>
                <div style={{ font:'400 10px "Be Vietnam Pro"', color:'#959595', marginTop:2 }}>{k.l}</div>
              </div>
            ))}
          </div>
        </div>
        {/* Content */}
        <div style={{ padding:'16px 8px 8px', display:'flex', flexDirection:'column', gap:8 }}>
          <h3 style={{ font:'700 18px/1.25 "Be Vietnam Pro"', letterSpacing:'-0.01em', color:'#fff', margin:0 }}>FCR eligible — revenue ready.</h3>
          <p style={{ font:'400 13px/1.55 "Be Vietnam Pro"', color:'#959595', margin:0 }}>Your portfolio meets FCR and aFRR Up requirements in NL. Estimated annual revenue: €34,200.</p>
          <div style={{ display:'flex', gap:8, paddingTop:6 }}>
            <button onClick={() => { setLiked(!liked); setLikes(n => liked ? n-1 : n+1); }} style={{ display:'flex', alignItems:'center', gap:6, background: liked ? `${a.hex}22` : 'transparent', color: liked ? a.hex : '#EDEDED', border:`1px solid ${liked ? a.border : '#3F3F3F'}`, borderRadius:8, padding:'6px 10px', font:'500 12px "Be Vietnam Pro"', cursor:'pointer', transition:'all .15s' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill={liked ? a.hex : 'none'} stroke="currentColor" strokeWidth="1.8"><path strokeLinecap="round" strokeLinejoin="round" d="M21 8.25c0-2.485-2.099-4.5-4.688-4.5-1.935 0-3.597 1.126-4.312 2.733-.715-1.607-2.377-2.733-4.313-2.733C5.1 3.75 3 5.765 3 8.25c0 7.22 9 12 9 12s9-4.78 9-12Z"/></svg>
              {likes.toLocaleString()}
            </button>
            <button style={{ display:'flex', alignItems:'center', gap:6, background:'transparent', color:'#EDEDED', border:'1px solid #3F3F3F', borderRadius:8, padding:'6px 10px', font:'500 12px "Be Vietnam Pro"', cursor:'pointer' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path strokeLinecap="round" strokeLinejoin="round" d="M7.217 10.907a2.25 2.25 0 1 0 0 2.186m0-2.186c.18.324.283.696.283 1.093s-.103.77-.283 1.093m0-2.186 9.566-5.314m-9.566 7.5 9.566 5.314m0 0a2.25 2.25 0 1 0 3.935 2.186 2.25 2.25 0 0 0-3.935-2.186Zm0-12.814a2.25 2.25 0 1 0 3.933-2.185 2.25 2.25 0 0 0-3.933 2.185Z"/></svg>
              Share
            </button>
          </div>
        </div>
      </div>

      {/* Controls */}
      <div style={{ background:'rgba(21,21,21,0.8)', border:'1px solid #3F3F3F', borderRadius:16, padding:16, display:'flex', flexDirection:'column', gap:12, backdropFilter:'blur(12px)' }}>
        <div style={{ display:'flex', justifyContent:'space-between', alignItems:'center' }}>
          <span style={{ font:'600 11px "Be Vietnam Pro"', color:'#959595', textTransform:'uppercase', letterSpacing:'.08em' }}>Theme · live</span>
          <span style={{ font:'500 11px "Be Vietnam Pro"', color:a.light, background:`${a.hex}22`, border:`1px solid ${a.border}`, borderRadius:999, padding:'2px 8px' }}>single file</span>
        </div>
        <CtrlRow label="Shape">
          <Chip active={shape==='rounded'} onClick={() => setShape('rounded')}>Rounded</Chip>
          <Chip active={shape==='soft'}    onClick={() => setShape('soft')}>Soft</Chip>
          <Chip active={shape==='sharp'}   onClick={() => setShape('sharp')}>Sharp</Chip>
        </CtrlRow>
        <CtrlRow label="Accent">
          <div style={{ display:'flex', gap:8 }}>
            <Swatch name="Green"  hex="#17A957" active={accent==='green'}  onClick={() => setAccent('green')} />
            <Swatch name="Solar"  hex="#F2C94C" active={accent==='solar'}  onClick={() => setAccent('solar')} />
            <Swatch name="Wind"   hex="#3b82f6" active={accent==='wind'}   onClick={() => setAccent('wind')} />
            <Swatch name="Violet" hex="#7c3aed" active={accent==='violet'} onClick={() => setAccent('violet')} />
            <Swatch name="Ember"  hex="#f97316" active={accent==='ember'}  onClick={() => setAccent('ember')} />
          </div>
        </CtrlRow>
        <CtrlRow label="Surface">
          <Chip active={surface==='filled'}      onClick={() => setSurface('filled')}>Filled</Chip>
          <Chip active={surface==='translucent'} onClick={() => setSurface('translucent')}>Translucent</Chip>
        </CtrlRow>
      </div>
    </div>
  );
}

function CtrlRow({ label, children }) {
  return (
    <div style={{ display:'flex', alignItems:'center', justifyContent:'space-between', gap:12 }}>
      <span style={{ font:'500 12px "Be Vietnam Pro"', color:'#EDEDED', minWidth:56 }}>{label}</span>
      <div style={{ display:'flex', gap:6, flexWrap:'wrap', justifyContent:'flex-end' }}>{children}</div>
    </div>
  );
}

window.InteractiveBoard = InteractiveBoard;
