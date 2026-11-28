const DIGIRES_FEATURES = [
  { title:'Interactive District Planning', body:'Place buildings on a live OpenStreetMap, configure demand parameters, and generate annual 8,760-timestep energy profiles.' },
  { title:'Flexibility Calculation', body:'Per-asset and portfolio-level flexibility curves across Solar PV, Battery, EV Charger, Heat Pump, and CHP.' },
  { title:'Market Eligibility', body:'Browse 11+ flexibility market services across NL, SE, and BE. Instantly check if your portfolio qualifies.' },
];

function FeatureGrid() {
  return (
    <section style={{ padding:'96px 64px', display:'flex', flexDirection:'column', gap:40, maxWidth:1440, margin:'0 auto' }}>
      <div style={{ display:'flex', alignItems:'flex-end', justifyContent:'space-between', gap:40 }}>
        <h2 style={{ font:'800 48px/1.05 "Be Vietnam Pro"', letterSpacing:'-0.025em', color:'#fff', margin:0, maxWidth:640 }}>
          Everything you need<br/>for district flexibility.
        </h2>
        <p style={{ font:'400 17px/1.55 "Be Vietnam Pro"', color:'#959595', margin:0, maxWidth:400 }}>From asset modelling to market access — built for the EU energy transition.</p>
      </div>
      <div style={{ display:'grid', gridTemplateColumns:'repeat(3, 1fr)', gap:16 }}>
        {DIGIRES_FEATURES.map(f => (
          <div key={f.title} style={{ background:'#151515', border:'1px solid #3F3F3F', borderRadius:20, padding:28, display:'flex', flexDirection:'column', gap:14, minHeight:220 }}>
            <div style={{ width:36, height:36, display:'flex', alignItems:'center', justifyContent:'center', background:'rgba(23,169,87,.12)', border:'1px solid rgba(120,220,160,.3)', borderRadius:10 }}>
              <svg width="16" height="16" fill="none" stroke="#17A957" strokeWidth="2" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z"/></svg>
            </div>
            <h3 style={{ font:'600 20px/1.25 "Be Vietnam Pro"', letterSpacing:'-0.01em', color:'#fff', margin:0 }}>{f.title}</h3>
            <p style={{ font:'400 14px/1.55 "Be Vietnam Pro"', color:'#959595', margin:0 }}>{f.body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
window.FeatureGrid = FeatureGrid;
