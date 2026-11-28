function StatCards() {
  const stats = [
    { label:'Active projects', value:'12', delta:'+2', positive:true },
    { label:'Components used', value:'1,284', delta:'+38', positive:true },
    { label:'Contributors', value:'26', delta:'+3', positive:true },
    { label:'Deploys today', value:'9', delta:'−1', positive:false },
  ];
  return (
    <div style={{ display:'grid', gridTemplateColumns:'repeat(4, 1fr)', gap:16 }}>
      {stats.map(s => (
        <div key={s.label} style={{ background:'#151515', border:'1px solid #3F3F3F', borderRadius:20, padding:20, display:'flex', flexDirection:'column', gap:10 }}>
          <span style={{ font:'500 13px Inter', color:'#959595' }}>{s.label}</span>
          <div style={{ display:'flex', alignItems:'baseline', gap:10 }}>
            <span style={{ font:'700 32px/1 Inter', letterSpacing:'-0.02em', color:'#fff' }}>{s.value}</span>
            <span style={{ font:'700 12px Inter', color: s.positive ? '#08A63A' : '#FF5F53', background: s.positive ? 'rgba(8,172,58,.12)' : 'rgba(255,95,83,.12)', border: s.positive ? '1px solid rgba(8,172,58,.3)' : '1px solid rgba(255,95,83,.3)', borderRadius:999, padding:'2px 8px' }}>{s.delta}</span>
          </div>
        </div>
      ))}
    </div>
  );
}
window.StatCards = StatCards;
