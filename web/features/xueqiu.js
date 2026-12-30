(() => {
  const el = id => document.getElementById('heat-'+id);
  const tabs = [...el('tabs').querySelectorAll('button')];
  const labels = ['发帖量','独立发言账号','独立发帖账号','中位数分','平均值分'];
  const displayOrder = [3,4,0,1,2];
  const rankingLabels = displayOrder.map(i=>labels[i]);
  const values = item => [...(item?.values || [null,null,null]),item?.median,item?.mean];
  const fmt = (v,i) => v == null ? '—' : i>=3 || !Number.isInteger(v) ? v.toFixed(1) : String(v);
  let current, name, hidden, active=false, payload, generation=0;

  let stockNames;
  function paintScore(node) {
    const score=Number(node.textContent);
    if (Number.isFinite(score)) node.dataset.heat=String(Math.min(4,Math.floor(score/25)));
  }

  function table(id,head,rows) {
    const box=document.createElement('div'), t=document.createElement('table');
    box.className='chip-table-wrap';t.className='chip-data-table';
    [head,...rows].forEach((cells,i)=>{
      const tr=t.insertRow();
      const {ticker}=cells;
      if(ticker===payload.target)tr.className='current';
      cells.forEach((text,j)=>{
        const td=document.createElement(i?'td':'th');
        td.textContent=text;
        if(ticker && j===0){
          td.title=ticker;
          if(id==='board'){
            const code=document.createElement('small');
            code.textContent=ticker;
            td.append(code);
          }
        }
        if(ticker && displayOrder[j-1]>=3)paintScore(td);
        tr.append(td);
      });
    });
    box.append(t);
    el(id).replaceChildren(box);
  }

  function render() {
    if(!payload?.days.length)return;
    const {days,target}=payload, d=days.find(x=>x.day===el('day').value);
    const range=days.filter(x=>x.day>=el('from').value && x.day<=d.day);
    const row=d.scores[target], timestamp=d.board[0]?.time;
    el('status').textContent=[name,current,d.day,'07:00 至次日 07:00（北京时间）',d.category,
      row?'完整覆盖，未知作者 '+row.unknown+' 条':'当前股票覆盖不足',
      timestamp?(d.board[0].official?'正式榜单 · ':'手动榜单 · ')+new Date(timestamp).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'缺少可用榜单',...(timestamp&&!d.bases.mean?['前三股覆盖不全，暂缺评分']:[])].join(' · ');
    const complete=range.filter(x=>x.scores[target]).length;
    if(el('coverage'))el('coverage').textContent=range.length
      ? '所选区间完整覆盖 '+complete+' / '+range.length+' 天'+(complete<range.length?'，未完整采集的日期留空。':'。')
      : '起始日应早于或等于归属日。';
    const metrics=values(row);
    el('values').replaceChildren(...displayOrder.map(i=>{
      const card=document.createElement('div'), label=document.createElement('div');
      const value=document.createElement('div'), number=document.createElement('strong');
      card.className='heat-card';
      label.className='heat-card-label';
      label.textContent=labels[i];
      value.className='heat-card-value';
      number.textContent=fmt(metrics[i],i);
      value.append(number);
      if(i>=3 && Number.isFinite(metrics[i])){
        paintScore(number);
        card.dataset.heat=number.dataset.heat;
        const badge=document.createElement('span');
        badge.className='heat-badge';
        badge.textContent=['极低','偏低','适中','偏高','极高'][card.dataset.heat];
        value.append(badge);
      }
      card.append(label,value);
      return card;
    }));
    const ranked=(ticker,label)=>{
      const metrics=values(d.scores[ticker]);
      return Object.assign([label,...displayOrder.map(i=>fmt(metrics[i],i))],{ticker});
    };
    const board=d.board.map((r,i)=>ranked(r.ticker,(i+1)+' '+r.name));
    for(const key of ['median','mean'])board.push([key==='median'?'前三中位数':'前三平均值',
      '—','—',...(d.bases[key]||[null,null,null]).map(fmt)]);
    table('board',['股票',...rankingLabels],board);
    const sort=displayOrder[el('sort').selectedIndex];
    const value=t=>values(d.scores[t])[sort]??-1;
    table('watch',['关注股',...rankingLabels],[...d.watch].sort((a,b)=>value(b)-value(a))
      .map((t,i)=>ranked(t,(value(t)<0?'—':i+1)+' '+(stockNames.get(t.slice(2))||t))));
    const metric=el('metric').selectedIndex;
    function plot(id,names,get) {
      const traces=names.map((name,i)=>({name,x:range.map(x=>x.day),y:range.map(x=>get(x,i)??null),
        type:'scatter',mode:'lines+markers',connectgaps:false,
        hovertemplate:name+'：%{y:'+ (id==='volume'?'.0f':'.1f')+'} '+(id==='scores'?'分':name==='发帖量'||id==='base'&&!metric?'条':'个')+'<extra></extra>'}));
      (globalThis.ResearchTheme?.plot??Plotly.react)('heat-'+id,traces,{
        hovermode:'x unified',xaxis:{type:'date',hoverformat:'%Y-%m-%d'},legend:{orientation:'h'},
        margin:{t:16,b:50,l:54,r:24},paper_bgcolor:'transparent',plot_bgcolor:'transparent'
      },{responsive:true,displayModeBar:false});
    }
    plot('volume',labels.slice(0,3),(x,i)=>values(x.scores[target])[i]);
    plot('scores',labels.slice(3),(x,i)=>values(x.scores[target])[i+3]);
    plot('base',['前三中位数','前三平均值'],(x,i)=>x.bases[i?'mean':'median']?.[metric]);
    const stats=[];
    for(const type of ['交易日','非交易日','日历未知'])labels.forEach((label,i)=>{
      const a=range.filter(x=>x.category===type).map(x=>values(x.scores[target])[i]).filter(Number.isFinite).sort((a,b)=>a-b);
      const n=a.length;
      if(n)stats.push([type,label,n,(a.reduce((s,v)=>s+v,0)/n).toFixed(1),
        ((a[Math.floor((n-1)/2)]+a[Math.floor(n/2)])/2).toFixed(1),fmt(a[0],i)+' – '+fmt(a[n-1],i)]);
    });
    table('stats',['日期','指标','有效天数','均值','中位数','范围'],stats);
  }

  async function load() {
    const ticket=++generation;
    payload=null;el('data').hidden=true;el('day').replaceChildren();el('status').textContent='正在读取本地窗口…';
    try {
      const r=await fetch('/api/xueqiu-heat?code='+encodeURIComponent(current));
      if(!r.ok)throw Error();
      const data=await r.json();
      if(ticket!==generation)return;
      payload=data;
      if(!data.days.length){el('status').textContent='暂无雪球热度记录。可在后台维护 → 采集管理中配置。';return;}
      for(const d of data.days)el('day').add(new Option(d.day,d.day));
      el('day').value=data.days.at(-1).day;
      el('from').value=data.days[0].day;
      el('data').hidden=false;render();
    }catch{if(ticket===generation)el('status').textContent='本地雪球数据读取失败';}
  }
  function show() {
    el('tabs').hidden=hidden;
    el('panel').hidden=hidden||!active;
    document.querySelectorAll('.chip-region .chip-panel').forEach(p=>p.hidden=hidden||active);
    tabs.forEach((b,i)=>{b.classList.toggle('active',active===!!i);b.setAttribute('aria-pressed',String(active===!!i));});
    if(!hidden&&active)load();
    else window.dispatchEvent(new Event('resize'));
  }
  window.heatStock=(code,title,hk,stocks=[])=>{
    stockNames=new Map(stocks.map(s=>[s.code,s.name]));
    if(current===code&&hidden===hk)return;
    current=code;name=title||'';hidden=hk;generation++;show();
  };
  tabs.forEach((b,i)=>b.onclick=()=>{active=!!i;show();});
  for(const id of ['from','day','metric','sort'])el(id).onchange=render;
})();
