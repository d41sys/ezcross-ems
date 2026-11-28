function Sidebar() {
  const [active, setActive] = React.useState('Home');
  const [hover, setHover] = React.useState(null);
  const items = [
    { icon:'M2.25 12 11.204 3.045a1.125 1.125 0 0 1 1.59 0L21.75 12M4.5 9.75v10.125c0 .621.504 1.125 1.125 1.125H9.75v-4.875c0-.621.504-1.125 1.125-1.125h4.25c.621 0 1.125.504 1.125 1.125V21h4.125c.621 0 1.125-.504 1.125-1.125V9.75M8.25 21h8.25', label:'Home' },
    { icon:'M3.75 6A2.25 2.25 0 0 1 6 3.75h2.25A2.25 2.25 0 0 1 10.5 6v2.25a2.25 2.25 0 0 1-2.25 2.25H6a2.25 2.25 0 0 1-2.25-2.25V6ZM3.75 15.75A2.25 2.25 0 0 1 6 13.5h2.25a2.25 2.25 0 0 1 2.25 2.25V18a2.25 2.25 0 0 1-2.25 2.25H6A2.25 2.25 0 0 1 3.75 18v-2.25ZM13.5 6a2.25 2.25 0 0 1 2.25-2.25H18A2.25 2.25 0 0 1 20.25 6v2.25A2.25 2.25 0 0 1 18 10.5h-2.25a2.25 2.25 0 0 1-2.25-2.25V6ZM13.5 15.75a2.25 2.25 0 0 1 2.25-2.25H18a2.25 2.25 0 0 1 2.25 2.25V18A2.25 2.25 0 0 1 18 20.25h-2.25A2.25 2.25 0 0 1 13.5 18v-2.25Z', label:'Components' },
    { icon:'M3.75 6.75h16.5M3.75 12h16.5m-16.5 5.25h16.5', label:'Library' },
    { icon:'M15.75 17.25v3.375c0 .621-.504 1.125-1.125 1.125h-9.75a1.125 1.125 0 0 1-1.125-1.125V7.875c0-.621.504-1.125 1.125-1.125H6.75a9.06 9.06 0 0 1 1.5.124m7.5 10.376h3.375c.621 0 1.125-.504 1.125-1.125V11.25c0-4.46-3.243-8.161-7.5-8.876a9.06 9.06 0 0 0-1.5-.124H9.375c-.621 0-1.125.504-1.125 1.125v3.5m7.5 10.375H9.375a1.125 1.125 0 0 1-1.125-1.125v-9.25m12 6.625v-1.875a3.375 3.375 0 0 0-3.375-3.375h-1.5a1.125 1.125 0 0 1-1.125-1.125v-1.5a3.375 3.375 0 0 0-3.375-3.375H9.75', label:'Projects' },
    { icon:'M9 17.25v1.007a3 3 0 0 1-.879 2.122L7.5 21h9l-.621-.621A3 3 0 0 1 15 18.257V17.25m6-12V15a2.25 2.25 0 0 1-2.25 2.25H5.25A2.25 2.25 0 0 1 3 15V5.25m18 0A2.25 2.25 0 0 0 18.75 3H5.25A2.25 2.25 0 0 0 3 5.25m18 0V12a2.25 2.25 0 0 1-2.25 2.25H5.25A2.25 2.25 0 0 1 3 12V5.25', label:'Insights' },
    { icon:'M10.343 3.94c.09-.542.56-.94 1.11-.94h1.093c.55 0 1.02.398 1.11.94l.149.894c.07.424.384.764.78.93.398.164.855.142 1.205-.108l.737-.527a1.125 1.125 0 0 1 1.45.12l.773.774c.39.389.44 1.002.12 1.45l-.527.737c-.25.35-.272.806-.107 1.204.165.397.505.71.93.78l.893.15c.543.09.94.56.94 1.109v1.094c0 .55-.397 1.02-.94 1.11l-.894.149c-.424.07-.764.383-.929.78-.165.398-.143.854.107 1.204l.527.738c.32.447.269 1.06-.12 1.45l-.774.773a1.125 1.125 0 0 1-1.449.12l-.738-.527c-.35-.25-.806-.272-1.203-.107-.398.165-.71.505-.781.929l-.149.894c-.09.542-.56.94-1.11.94h-1.094c-.55 0-1.019-.398-1.11-.94l-.148-.894c-.071-.424-.384-.764-.781-.93-.398-.164-.854-.142-1.204.108l-.738.527c-.447.32-1.06.269-1.45-.12l-.773-.774a1.125 1.125 0 0 1-.12-1.45l.527-.737c.25-.35.273-.806.108-1.204-.165-.397-.505-.71-.93-.78l-.894-.15c-.542-.09-.94-.56-.94-1.109v-1.094c0-.55.398-1.02.94-1.11l.894-.149c.424-.07.764-.383.93-.78.165-.398.143-.854-.108-1.204l-.526-.738a1.125 1.125 0 0 1 .12-1.45l.773-.773a1.125 1.125 0 0 1 1.45-.12l.737.527c.35.25.807.272 1.204.107.397-.165.71-.505.78-.929l.15-.894Z', label:'Settings' },
  ];
  // Shell color matches topbar — no border line
  return (
    <aside style={{ width:248, background:'#0a0a0a', display:'flex', flexDirection:'column', padding:'16px 12px', gap:18, flexShrink:0 }}>
      <div style={{ display:'flex', alignItems:'center', gap:10, padding:'8px 10px' }}>
        <img src="../../assets/once-ui-mark.svg" style={{ width:22, height:22 }} />
        <img src="../../assets/once-ui-wordmark.svg" style={{ height:14 }} />
      </div>
      {/* Workspace switcher — no border, subtle surface */}
      <button style={{ display:'flex', alignItems:'center', gap:10, padding:10, background:'rgba(255,255,255,0.04)', border:'none', borderRadius:12, cursor:'pointer', textAlign:'left' }}>
        <div style={{ width:28, height:28, borderRadius:8, background:'#033CF8', display:'flex', alignItems:'center', justifyContent:'center', color:'#fff', font:'700 12px "Be Vietnam Pro"' }}>A</div>
        <div style={{ display:'flex', flexDirection:'column', flex:1, minWidth:0 }}>
          <span style={{ font:'600 13px "Be Vietnam Pro"', color:'#fff' }}>Acme Studio</span>
          <span style={{ font:'400 11px "Be Vietnam Pro"', color:'#959595' }}>Free plan</span>
        </div>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#959595" strokeWidth="2"><path d="M8 9l4-4 4 4M16 15l-4 4-4-4" strokeLinecap="round" strokeLinejoin="round"/></svg>
      </button>
      <nav style={{ display:'flex', flexDirection:'column', gap:2 }}>
        {items.map(i => {
          const isActive = active === i.label;
          const isHover = hover === i.label && !isActive;
          return (
            <a key={i.label} href="#"
              onClick={(e) => { e.preventDefault(); setActive(i.label); }}
              onMouseEnter={() => setHover(i.label)}
              onMouseLeave={() => setHover(null)}
              style={{
                position:'relative',
                display:'flex', alignItems:'center', gap:10,
                padding:'10px 12px', borderRadius:10,
                background: isActive
                  ? 'linear-gradient(90deg, rgba(3,60,248,0.22) 0%, rgba(3,60,248,0.08) 100%)'
                  : isHover
                    ? 'rgba(255,255,255,0.05)'
                    : 'transparent',
                color: isActive ? '#fff' : (isHover ? '#fff' : '#959595'),
                font:'500 14px "Be Vietnam Pro"', textDecoration:'none',
                transition:'background .18s ease-out, color .18s ease-out',
              }}>
              {/* Active indicator bar on the left */}
              <span style={{
                position:'absolute', left:-4, top:'50%', transform:'translateY(-50%)',
                width:3, height: isActive ? 18 : 0,
                background:'#5A93FC', borderRadius:4,
                transition:'height .2s ease-out',
              }} />
              <svg width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d={i.icon}/></svg>
              {i.label}
            </a>
          );
        })}
      </nav>
      <div style={{ marginTop:'auto', padding:14, background:'rgba(3,60,248,0.08)', borderRadius:14, display:'flex', flexDirection:'column', gap:8 }}>
        <span style={{ font:'600 12px "Be Vietnam Pro"', color:'#E0EFFC' }}>You're on Free</span>
        <span style={{ font:'400 12px/1.4 "Be Vietnam Pro"', color:'#959595' }}>Upgrade to unlock team workspaces and priority support.</span>
        <button style={{ marginTop:4, background:'#033CF8', color:'#fff', border:'none', borderRadius:10, padding:'8px 12px', font:'600 12px "Be Vietnam Pro"', cursor:'pointer' }}>Upgrade</button>
      </div>
    </aside>
  );
}
window.Sidebar = Sidebar;
