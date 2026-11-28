// Sticky pill header — dark Once UI style, DigiRES branding
function SiteHeader() {
  const link = { color: '#EDEDED', font: '500 13px "Be Vietnam Pro"', textDecoration: 'none', padding: '8px 12px', borderRadius: 8 };
  return (
    <header style={{ position:'sticky', top:16, zIndex:10, display:'flex', justifyContent:'center', padding:'0 24px', marginTop:16 }}>
      <div style={{
        display:'flex', alignItems:'center', gap:8,
        padding:'8px 10px 8px 16px',
        background:'rgba(21,21,21,0.72)',
        border:'1px solid rgba(63,63,63,.8)',
        backdropFilter:'blur(20px)',
        WebkitBackdropFilter:'blur(20px)',
        borderRadius:999,
        boxShadow:'0 8px 32px rgba(0,0,0,0.5)',
      }}>
        <a href="#" style={{ display:'flex', alignItems:'center', gap:8, color:'#fff', textDecoration:'none', paddingRight:10, borderRight:'1px solid #3F3F3F', marginRight:4 }}>
          <div style={{ width:20, height:20, borderRadius:6, background:'linear-gradient(135deg,#22c55e,#17A957)', display:'flex', alignItems:'center', justifyContent:'center' }}>
            <svg width="11" height="11" fill="none" stroke="#fff" strokeWidth="2.5" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="M3.75 13.5l10.5-11.25L12 10.5h8.25L9.75 21.75 12 13.5H3.75z"/></svg>
          </div>
          <span style={{ font:'700 14px "Be Vietnam Pro"', color:'#fff' }}>Digi<span style={{ color:'#7EE27E' }}>RES</span></span>
        </a>
        <a href="#" style={link}>Demo Sites</a>
        <a href="#" style={link}>Docs</a>
        <a href="#" style={link}>Pricing</a>
        <a href="#" style={link}>About</a>
        <div style={{ width:1, height:20, background:'#3F3F3F', margin:'0 4px' }} />
        <a href="#" style={{ ...link, display:'flex', alignItems:'center', gap:6, background:'#0a0a0a', border:'1px solid #3F3F3F', padding:'6px 10px' }}>
          <svg width="12" height="12" fill="none" stroke="#959595" strokeWidth="2" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="m21 21-4.3-4.3M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16Z"/></svg>
          <span style={{ color:'#959595' }}>Search…</span>
          <span style={{ color:'#959595', padding:'1px 5px', border:'1px solid #3F3F3F', borderRadius:4, fontSize:10, fontWeight:500 }}>⌘K</span>
        </a>
        <a href="#" style={{ ...link, color:'#fff', background:'#17A957', border:'1px solid rgba(120,220,160,.5)', padding:'8px 14px', fontWeight:700 }}>Get Started</a>
      </div>
    </header>
  );
}
window.SiteHeader = SiteHeader;
