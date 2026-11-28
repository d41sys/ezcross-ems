function Topbar() {
  // Same dark color as sidebar, no border beneath
  return (
    <header style={{ display:'flex', alignItems:'center', gap:16, padding:'16px 20px 8px 8px', background:'#0a0a0a' }}>
      <div style={{ display:'flex', alignItems:'center', gap:8, font:'500 13px "Be Vietnam Pro"', color:'#959595' }}>
        <span>Workspace</span>
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#3F3F3F" strokeWidth="2"><path d="M9 6l6 6-6 6" strokeLinecap="round" strokeLinejoin="round"/></svg>
        <span style={{ color:'#fff' }}>Home</span>
      </div>
      <div style={{ flex:1, maxWidth:420, marginLeft:24 }}>
        <div style={{ display:'flex', alignItems:'center', gap:10, background:'rgba(255,255,255,0.04)', border:'none', borderRadius:10, padding:'8px 12px' }}>
          <svg width="14" height="14" fill="none" stroke="#959595" strokeWidth="2" viewBox="0 0 24 24"><path d="m21 21-4.3-4.3M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16Z" strokeLinecap="round" strokeLinejoin="round"/></svg>
          <input placeholder="Search components, pages, people…" style={{ background:'transparent', border:'none', outline:'none', color:'#fff', font:'400 13px "Be Vietnam Pro"', flex:1 }} />
          <span style={{ font:'500 10px "Be Vietnam Pro"', color:'#959595', padding:'2px 6px', background:'rgba(255,255,255,0.06)', borderRadius:5 }}>⌘K</span>
        </div>
      </div>
      <div style={{ marginLeft:'auto', display:'flex', gap:8, alignItems:'center' }}>
        <button className="tb-icon" style={{ background:'rgba(255,255,255,0.04)', border:'none', borderRadius:10, padding:8, cursor:'pointer', color:'#EDEDED', transition:'background .15s ease-out' }}
          onMouseEnter={e => e.currentTarget.style.background='rgba(255,255,255,0.08)'}
          onMouseLeave={e => e.currentTarget.style.background='rgba(255,255,255,0.04)'}>
          <svg width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.6" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="M14.857 17.082a23.848 23.848 0 0 0 5.454-1.31A8.967 8.967 0 0 1 18 9.75V9A6 6 0 0 0 6 9v.75a8.967 8.967 0 0 1-2.312 6.022c1.733.64 3.56 1.085 5.455 1.31m5.714 0a24.255 24.255 0 0 1-5.714 0m5.714 0a3 3 0 1 1-5.714 0"/></svg>
        </button>
        <button style={{ background:'#033CF8', color:'#fff', border:'none', borderRadius:10, padding:'8px 14px', font:'600 13px "Be Vietnam Pro"', cursor:'pointer' }}>+ New</button>
        <div style={{ width:32, height:32, borderRadius:'50%', background:'linear-gradient(135deg, #9585FA, #033CF8)' }} />
      </div>
    </header>
  );
}
window.Topbar = Topbar;
