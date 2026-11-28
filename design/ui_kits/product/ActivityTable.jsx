function ActivityTable() {
  const rows = [
    { user:'Maya Chen', action:'Published', target:'v3.4.1 — Tag component', time:'2m ago', tag:'Success' },
    { user:'Jules Okafor', action:'Opened PR', target:'Data table column widths', time:'14m ago', tag:'Info' },
    { user:'Arun Patel', action:'Flagged', target:'Icon stroke inconsistency', time:'1h ago', tag:'Warning' },
    { user:'Sofia Ramos', action:'Archived', target:'Legacy button variants', time:'3h ago', tag:'Neutral' },
    { user:'Ben Park', action:'Restored', target:'Marketing hero image', time:'yesterday', tag:'Accent' },
  ];
  const tagColors = {
    Success:{bg:'rgba(8,172,58,.12)', bd:'rgba(8,172,58,.4)', fg:'#08A63A'},
    Info:{bg:'rgba(3,60,248,.12)', bd:'rgba(90,147,252,.4)', fg:'#5A93FC'},
    Warning:{bg:'rgba(224,123,0,.12)', bd:'rgba(224,123,0,.4)', fg:'#E07B00'},
    Neutral:{bg:'rgba(149,149,149,.12)', bd:'rgba(149,149,149,.4)', fg:'#959595'},
    Accent:{bg:'rgba(3,60,248,.12)', bd:'rgba(90,147,252,.4)', fg:'#5A93FC'},
  };
  return (
    <div style={{ background:'#151515', border:'1px solid #3F3F3F', borderRadius:20, overflow:'hidden' }}>
      <div style={{ display:'flex', justifyContent:'space-between', alignItems:'center', padding:'20px 24px', borderBottom:'1px solid #3F3F3F' }}>
        <div>
          <h3 style={{ font:'700 18px Inter', color:'#fff', margin:0 }}>Activity</h3>
          <p style={{ font:'400 13px Inter', color:'#959595', margin:'4px 0 0' }}>What your workspace has been up to.</p>
        </div>
        <button style={{ background:'#0a0a0a', color:'#fff', border:'1px solid #3F3F3F', borderRadius:12, padding:'8px 14px', font:'500 13px Inter', cursor:'pointer' }}>View all</button>
      </div>
      <table style={{ width:'100%', borderCollapse:'collapse' }}>
        <thead>
          <tr style={{ background:'#0a0a0a' }}>
            {['User','Action','Target','Status','Time'].map(h => (
              <th key={h} style={{ textAlign:'left', font:'600 12px Inter', color:'#959595', padding:'10px 24px', borderBottom:'1px solid #3F3F3F', textTransform:'uppercase', letterSpacing:'.04em' }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r,i) => {
            const c = tagColors[r.tag];
            return (
              <tr key={i} style={{ borderBottom: i === rows.length-1 ? 'none' : '1px solid #3F3F3F' }}>
                <td style={{ padding:'14px 24px', font:'500 14px Inter', color:'#fff' }}>
                  <div style={{ display:'flex', alignItems:'center', gap:10 }}>
                    <div style={{ width:24, height:24, borderRadius:'50%', background:`hsl(${i*67},60%,55%)` }} />
                    {r.user}
                  </div>
                </td>
                <td style={{ padding:'14px 24px', font:'400 14px Inter', color:'#959595' }}>{r.action}</td>
                <td style={{ padding:'14px 24px', font:'400 14px Inter', color:'#EDEDED' }}>{r.target}</td>
                <td style={{ padding:'14px 24px' }}>
                  <span style={{ font:'700 11px Inter', color:c.fg, background:c.bg, border:`1px solid ${c.bd}`, borderRadius:999, padding:'2px 10px' }}>{r.tag}</span>
                </td>
                <td style={{ padding:'14px 24px', font:'400 14px Inter', color:'#959595' }}>{r.time}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
window.ActivityTable = ActivityTable;
