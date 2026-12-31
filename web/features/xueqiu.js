(() => {
  const el = id => document.getElementById('heat-'+id);
  const tabs = [...el('tabs').querySelectorAll('button')];
  const labels = ['发帖量','发言账号','原创账号','中位数分','平均值分'];
  const displayOrder = [3,4,0,1,2];
  const rankingLabels = displayOrder.map(i=>labels[i]);
  const values = item => [...(item?.values || [null,null,null]),item?.median,item?.mean];
  const fmt = (v,i) => v == null ? '—' : i>=3 || !Number.isInteger(v) ? v.toFixed(1) : String(v);
  const seriesColors=['#66aaf0','#f4b560','#72c9b3'];
  const lightSeriesColors=new Map([
    [seriesColors[0],'#235da0'],[seriesColors[1],'#a64025'],[seriesColors[2],'#146d5b'],
  ]);
  let current, name, hidden, active=false, payload, generation=0;
  const dateLabels={from:'起始日',day:'归属日'};
  const dates={from:null,day:null};
  let calendarField, month, chartDays=[];
  let sort = defaultSort();

  let stockNames;
  function defaultSort() {
    return {board:{}, watch:{column:1, ascending:false}};
  }

  function scoreBadge(score,text) {
    const badge=document.createElement('span');
    const level=Math.min(4,Math.floor(score/25));
    badge.className='valuation-position heat-badge';
    badge.dataset.tone=['extreme-low','low','middle','high','extreme-high'][level];
    badge.textContent=text??['极低','偏低','适中','偏高','极高'][level];
    return badge;
  }

  function table(id,head,rows,summary=[]) {
    const box=document.createElement('div'), t=document.createElement('table');
    box.className='chip-table-wrap';t.className='chip-data-table';
    const header=t.createTHead().insertRow();
    const body=t.createTBody();
    const state=sort[id];
    head.forEach((label,column)=>{
      const th=document.createElement('th');
      th.scope='col';
      if(state){
        const button=document.createElement('button');
        button.type='button';
        button.className='heat-sort-button';
        const title=document.createElement('span');
        title.textContent=label;
        button.append(title);
        const arrow=document.createElement('span');
        arrow.setAttribute('aria-hidden','true');
        arrow.textContent='↕';
        button.append(arrow);
        if(state.column===column){
          th.setAttribute('aria-sort',state.ascending?'ascending':'descending');
          arrow.textContent=state.ascending?'↑':'↓';
        }
        button.onclick=()=>{
          sort[id]={column,ascending:state.column===column?!state.ascending:column===0};
          renderRankings(payload.days.find(d=>d.day===dates.day),id);
          el(id).querySelectorAll('th button')[column].focus({preventScroll:true});
        };
        th.append(button);
      }else th.textContent=label;
      header.append(th);
    });
    function append(section,cells,ticker,metrics,position) {
      const tr=section.insertRow();
      if(ticker && ticker===payload.target)tr.className='current';
      cells.forEach((value,column)=>{
        const td=tr.insertCell();
        const score=metrics?.[column-1];
        if(!column && ticker){
          td.title=ticker;
          const label=document.createElement('span');
          label.className='heat-stock-name';
          label.textContent=value;
          if(position!=null)td.append(position+' ');
          td.append(label);
          if(id==='board'){
            const code=document.createElement('small');
            code.textContent=ticker;
            td.append(code);
          }
        }else if((column===1||column===2) && Number.isFinite(score)){
          td.append(scoreBadge(score,value));
        }else{
          td.textContent=value;
          if(value==='—')td.className='heat-missing';
        }
      });
    }
    if(state){
      const {column,ascending}=state;
      const direction=ascending?1:-1;
      if(column===0)rows.sort((a,b)=>direction*a.label.localeCompare(b.label,'zh-CN'));
      else if(column>0)rows.sort((a,b)=>{
        const left=a.metrics[column-1],right=b.metrics[column-1];
        if(left==null || right==null)return Number(left==null)-Number(right==null);
        return direction*(left-right);
      });
      rows.forEach(({ticker,label,metrics,rank},index)=>{
        const position=id==='board'?rank:column===0?null:metrics[column-1]==null?'—':index+1;
        append(body,[label,...metrics.map((v,i)=>fmt(v,displayOrder[i]))],ticker,metrics,position);
      });
    }else rows.forEach(cells=>append(body,cells));
    if(summary.length){
      const footer=t.createTFoot();
      summary.forEach(cells=>append(footer,cells));
    }
    box.append(t);
    el(id).replaceChildren(box);
  }

  function renderRankings(d,only) {
    const ranked=(ticker,label,rank)=>{
      const row=values(d.scores[ticker]);
      return {ticker,label,rank,metrics:displayOrder.map(i=>row[i])};
    };
    if(!only || only==='board'){
      const board=d.board.map((r,i)=>ranked(r.ticker,r.name,i+1));
      const summary=['median','mean'].map(key=>[key==='median'?'前三中位数':'前三平均值',
        '—','—',...(d.bases[key]||[null,null,null]).map(fmt)]);
      table('board',['股票',...rankingLabels],board,summary);
    }
    if(!only || only==='watch'){
      const watch=d.watch.map(t=>ranked(t,stockNames.get(t.slice(2))||t));
      table('watch',['关注股',...rankingLabels],watch);
    }
  }

  function updateDateButton(field,day) {
    const button=el(field);
    button.textContent=day||'选择日期';
    button.setAttribute('aria-label',day?dateLabels[field]+' '+day:dateLabels[field]);
  }

  function renderCalendar() {
    const first=payload.days[0].day,last=payload.days.at(-1).day;
    const year=month.getUTCFullYear(),index=month.getUTCMonth();
    const prefix=month.toISOString().slice(0,7);
    const covered=new Set(payload.days.filter(d=>d.scores[payload.target]).map(d=>d.day));
    el('month').textContent=year+'年'+(index+1)+'月';
    el('prev').disabled=prefix<=first.slice(0,7);
    el('next').disabled=prefix>=last.slice(0,7);
    const grid=el('calendar-grid');
    grid.replaceChildren();
    for(const weekday of '一二三四五六日'){
      const label=document.createElement('span');
      label.className='heat-calendar-weekday';
      label.textContent=weekday;
      grid.append(label);
    }
    const offset=(month.getUTCDay()+6)%7;
    for(let i=0;i<offset;i++)grid.append(document.createElement('span'));
    const length=new Date(Date.UTC(year,index+1,0)).getUTCDate();
    for(let i=1;i<=length;i++){
      const day=prefix+'-'+String(i).padStart(2,'0');
      const button=document.createElement('button');
      button.type='button';
      button.textContent=i;
      button.disabled=day<first||day>last;
      const hasData=covered.has(day);
      button.toggleAttribute('data-covered',hasData);
      button.setAttribute('aria-label',day+(button.disabled?'，超出记录范围':hasData?'，有完整数据':'，无完整数据'));
      if(day===dates[calendarField])button.setAttribute('aria-current','date');
      button.onclick=()=>{
        dates[calendarField]=day;
        updateDateButton(calendarField,day);
        el('calendar').close();
        render();
      };
      grid.append(button);
    }
  }

  function plot(id,names,get,units) {
    const traces=names.map((name,i)=>({name,x:chartDays.map(d=>d.day),y:chartDays.map(d=>get(d,i)??null),
      type:'scatter',mode:'lines+markers',connectgaps:false,
      line:{color:seriesColors[i],width:2},marker:{size:5},
      hovertemplate:name+'：%{y:'+(id==='volume'?'.0f':'.1f')+'} '+units[i]+'<extra></extra>'}));
    const hasValues=traces.some(trace=>trace.y.some(Number.isFinite));
    const first=chartDays[0]?.day,last=chartDays.at(-1)?.day;
    const range=first?[Date.parse(first)-43200000,Date.parse(last)+43200000]:undefined;
    const axisStyle={gridcolor:'#30434d',zerolinecolor:'#405663',tickfont:{color:'#afc2c9'}};
    (globalThis.ResearchTheme?.plot??Plotly.react)('heat-'+id,traces,{
      font:{color:'#edf4f4'},hovermode:'x unified',
      hoverlabel:{bgcolor:'#23343d',bordercolor:'#49616b',font:{color:'#edf4f4'}},
      xaxis:{...axisStyle,type:'date',tickformat:'%m-%d',hoverformat:'%Y-%m-%d',visible:!!range,range},
      yaxis:{...axisStyle,visible:hasValues},
      legend:{orientation:'h',x:0,y:-0.17,yanchor:'top'},showlegend:hasValues,
      annotations:hasValues?[]:[{text:'所选区间暂无可显示的数据',xref:'paper',yref:'paper',x:0.5,y:0.5,showarrow:false}],
      margin:{t:16,b:62,l:54,r:24},paper_bgcolor:'transparent',plot_bgcolor:'transparent'
    },{responsive:true,displayModeBar:false},lightSeriesColors);
  }

  function renderBase() {
    const metric=el('metric').selectedIndex;
    const label=labels[metric];
    const unit=metric?'个':'条';
    plot('base',[label+'前三中位数',label+'前三平均值'],(d,i)=>d.bases[i?'mean':'median']?.[metric],[unit,unit]);
  }

  function render() {
    if(!payload?.days.length)return;
    const {days,target}=payload, d=days.find(x=>x.day===dates.day);
    const range=days.filter(x=>x.day>=dates.from && x.day<=d.day);
    const row=d.scores[target], timestamp=d.board[0]?.time;
    el('window').textContent=[name,current,d.day,'07:00 至次日 07:00（北京时间）',d.category,
      row?'完整覆盖，未知作者 '+row.unknown+' 条':'当前股票覆盖不足',
      timestamp?(d.board[0].official?'正式榜单 · ':'手动榜单 · ')+new Date(timestamp).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'缺少可用榜单',...(timestamp&&!d.bases.mean?['前三股覆盖不全，暂缺评分']:[])].join(' · ');
    const covered=range.filter(x=>x.scores[target]);
    const first=covered[0]?.day,last=covered.at(-1)?.day;
    chartDays=covered.length?range.filter(x=>x.day>=first && x.day<=last):[];
    el('coverage').textContent=range.length
      ? '所选区间完整覆盖 '+covered.length+' / '+range.length+' 天。'
        +(covered.length?' 三图显示 '+first+(first===last?'':' 至 '+last)+'，区间内缺失值留空。':'')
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
        value.append(scoreBadge(metrics[i]));
      }
      card.append(label,value);
      return card;
    }));
    renderRankings(d);
    plot('volume',labels.slice(0,3),(x,i)=>x.scores[target]?.values[i],['条','个','个']);
    plot('scores',labels.slice(3),(x,i)=>values(x.scores[target])[i+3],['分','分']);
    renderBase();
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
    payload=null;el('data').hidden=true;el('window').hidden=true;
    for(const field of Object.keys(dates)){
      el(field).disabled=true;
      updateDateButton(field,null);
    }
    el('status').textContent='正在读取本地窗口…';
    try {
      const r=await fetch('/api/xueqiu-heat?code='+encodeURIComponent(current));
      if(!r.ok)throw Error();
      const data=await r.json();
      if(ticket!==generation)return;
      payload=data;
      if(!data.days.length){el('status').textContent='暂无雪球热度记录。可在后台维护 → 采集管理中配置。';return;}
      if(!data.days.some(d=>d.day===dates.day))dates.day=data.days.at(-1).day;
      if(!data.days.some(d=>d.day===dates.from)){
        dates.from=(data.days.find(d=>d.scores[data.target])||data.days[0]).day;
      }
      for(const field of Object.keys(dates)){
        updateDateButton(field,dates[field]);
        el(field).disabled=false;
      }
      el('status').textContent='';
      el('window').hidden=false;el('data').hidden=false;render();
    }catch{if(ticket===generation)el('status').textContent='本地雪球数据读取失败';}
  }
  function show() {
    el('tabs').hidden=hidden;
    el('panel').hidden=hidden||!active;
    document.querySelectorAll('.chip-region .chip-panel').forEach(p=>p.hidden=hidden||active);
    tabs.forEach((b,i)=>{b.classList.toggle('active',active===!!i);b.setAttribute('aria-pressed',String(active===!!i));});
    for(const id of ['calendar','help'])if(el(id).open)el(id).close();
    if(!hidden&&active)load();
    else{
      generation++;
      window.dispatchEvent(new Event('resize'));
    }
  }
  window.heatStock=(code,title,hk,stocks=[])=>{
    stockNames=new Map(stocks.map(s=>[s.code,s.name]));
    if(current===code&&hidden===hk)return;
    current=code;name=title||'';hidden=hk;
    dates.day=null;dates.from=null;sort=defaultSort();
    show();
  };
  tabs.forEach((b,i)=>b.onclick=()=>{active=!!i;show();});
  el('help-button').onclick=()=>el('help').showModal();
  el('metric').onchange=renderBase;
  for(const field of Object.keys(dates))el(field).onclick=()=>{
    calendarField=field;
    el('calendar-title').textContent='选择'+dateLabels[field];
    month=new Date(dates[field].slice(0,7)+'-01T00:00:00Z');
    renderCalendar();
    el('calendar').showModal();
    el('calendar-grid').querySelector('[aria-current="date"]').focus();
  };
  for(const [id,offset] of [['prev',-1],['next',1]])el(id).onclick=()=>{
    month.setUTCMonth(month.getUTCMonth()+offset);
    renderCalendar();
    if(el(id).disabled)el('calendar-grid').querySelector('button:not(:disabled)').focus();
  };
})();
