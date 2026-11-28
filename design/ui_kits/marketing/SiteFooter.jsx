function SiteFooter() {
  const cols = [
    { h:'Platform', links:['Demo Sites','Documentation','Changelog','Roadmap'] },
    { h:'Learn',    links:['About','Blog','Pricing','Services'] },
    { h:'Legal',    links:['Terms','Privacy','License'] },
  ];
  return (
    <footer style={{ margin:'48px 24px', padding:'48px 48px', background:'#151515', border:'1px solid #3F3F3F', borderRadius:24, display:'flex', flexDirection:'column', gap:36 }}>
      <div style={{ display:'grid', gridTemplateColumns:'1.5fr repeat(3, 1fr)', gap:40 }}>
        <div style={{ display:'flex', flexDirection:'column', gap:14 }}>
          <div style={{ display:'flex', alignItems:'center', gap:10 }}>
            <div style={{ width:28, height:28, borderRadius:8, background:'linear-gradient(135deg,#22c55e,#17A957)', display:'flex', alignItems:'center', justifyContent:'center' }}>
              <svg width="14" height="14" fill="none" stroke="#fff" strokeWidth="2.5" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z"/></svg>
            </div>
            <span style={{ font:'700 15px "Be Vietnam Pro"', color:'#fff' }}>Digi<span style={{ color:'#7EE27E' }}>RES</span></span>
          </div>
          <p style={{ font:'400 13px/1.5 "Be Vietnam Pro"', color:'#959595', margin:0, maxWidth:280 }}>EU-funded Flexibility-as-a-Service platform. CETP-2023-00493 · NL · SE · BE.</p>
        </div>
        {cols.map(c => (
          <div key={c.h} style={{ display:'flex', flexDirection:'column', gap:10 }}>
            <h4 style={{ font:'600 13px "Be Vietnam Pro"', color:'#fff', margin:0 }}>{c.h}</h4>
            {c.links.map(l => <a href="#" key={l} style={{ font:'400 13px "Be Vietnam Pro"', color:'#959595', textDecoration:'none' }}>{l}</a>)}
          </div>
        ))}
      </div>
      <div style={{ display:'flex', justifyContent:'space-between', paddingTop:24, borderTop:'1px solid #3F3F3F', font:'400 12px "Be Vietnam Pro"', color:'#959595' }}>
        <span>© DigiRES 2026</span>
        <span>EU-funded · Open-source</span>
      </div>
    </footer>
  );
}
window.SiteFooter = SiteFooter;
