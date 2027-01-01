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
  let openHeatLink=location.hash==='#heat-tabs';
  let current, name, hidden, active=openHeatLink, payload, generation=0;
  const dateLabels={from:'起始日',day:'归属日'};
  const dates={from:null,day:null};
  let calendarField, month, chartDays=[];
  let sort = defaultSort();
  let sentimentRequest=0, sentimentDay, sentimentOffset=0, sentimentNext=null;
  let sentimentChoice=null, sentimentCardDay=null;
  const sentimentFilters={days:'7',author_name:'',content_type:'',stance:''};
  const sentimentPeriods=[['7','最近 7 天'],['30','最近 30 天'],['60','最近 60 天'],['all','全部']];
  const sentimentSeries=[['bullish','看多','#ff9698','#a93d41'],['bearish','看空','#70d6ad','#197559'],
    ['neutral','中立','#9ebfed','#3d6290']];
  const sentimentLightColors=new Map(sentimentSeries.map(([,,dark,light])=>[dark,light]));
  const priceColors=['#ff9698','#70d6ad'];
  const priceLightColors=[['#ff9698','#a93d41'],['#70d6ad','#197559']];
  const sentimentStatuses={queued:'待处理',running:'处理中',classified:'已分类',no_text:'缺正文',
    failed:'失败',expired:'已过期',cancelled:'已取消',not_queued:'未入队'};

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
      }else th.append(label);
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
          const label=document.createElement(id==='watch'?'a':'span');
          label.className='heat-stock-name';
          label.textContent=value;
          if(id==='watch'){
            label.href='/?'+new URLSearchParams({code:ticker.slice(2),tab:'trend'})+'#heat-tabs';
          }
          if(position!=null)td.append(position+' ');
          td.append(label);
          if(id==='board'){
            const code=document.createElement('small');
            code.textContent=ticker;
            td.append(code);
          }
        }else if((column===1||column===2) && Number.isFinite(score)){
          td.append(scoreBadge(score,value));
        }else if(value instanceof HTMLElement){
          td.append(value);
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
        sentimentCardDay=null;
        updateDateButton(calendarField,day);
        el('calendar').close();
        render();
      };
      grid.append(button);
    }
  }

  function plot(id,names,get,units,options={}) {
    const {days:points=chartDays,colors=seriesColors,lightColors=lightSeriesColors,
      integer=id==='volume',empty='所选区间暂无可显示的数据',height,price=false}=options;
    const traces=names.map((name,i)=>({name,x:points.map(d=>d.day),y:points.map(d=>get(d,i)??null),
      type:'scatter',mode:'lines+markers',connectgaps:false,
      line:{color:colors[i],width:2},marker:{size:options.markerSize??5},
      hovertemplate:name+'：%{y:'+(integer?'.0f':'.1f')+'} '+units[i]+'<extra></extra>',meta:options.version}));
    const hasValues=traces.some(trace=>trace.y.some(Number.isFinite));
    const first=points[0]?.day,last=points.at(-1)?.day;
    const range=first?[Date.parse(first)-43200000,Date.parse(last)+43200000]:undefined;
    const axisStyle={gridcolor:'#30434d',zerolinecolor:'#405663',tickfont:{color:'#afc2c9'}};
    const annotations=hasValues?[]:[{text:empty,xref:'paper',yref:'paper',x:0.5,y:price?0.68:0.5,showarrow:false}];
    if(price){
      const changes=points.map(point=>payload.prices?.[point.day]);
      if(!changes.some(row=>Number.isFinite(row?.[1]))){
        annotations.push({text:'所选区间暂无可比较的前复权涨跌幅',xref:'paper',yref:'paper',x:0.5,y:0.13,showarrow:false});
      }
      for(const [i,color] of priceColors.entries()){
        traces.push({type:'bar',yaxis:'y2',name:'前复权日涨跌幅',showlegend:false,
          x:points.map(point=>point.day),y:changes.map(row=>Number.isFinite(row?.[1])&&(row[1]<0)===(i===1)?row[1]:null),
          customdata:changes.map(row=>row?.[0]??null),width:51840000,marker:{color},
          hovertemplate:'前复权日涨跌幅：%{y:+.2f}%<br>前复权收盘价：%{customdata:.2f} 元/股<extra></extra>'});
      }
    }
    return (globalThis.ResearchTheme?.plot??Plotly.react)('heat-'+id,traces,{
      font:{color:'#edf4f4'},hovermode:'x unified',
      hoverlabel:{bgcolor:'#23343d',bordercolor:'#49616b',font:{color:'#edf4f4'}},
      xaxis:{...axisStyle,type:'date',tickformat:'%m-%d',hoverformat:'%Y-%m-%d',visible:!!range,range,
        ...(price?{anchor:'y2'}:{})},
      yaxis:{...axisStyle,visible:hasValues,...(options.zeroBased?{rangemode:'tozero',tickformat:'d'}:{}),
        ...(price?{domain:[0.34,1]}:{})},
      ...(price?{barmode:'overlay',hoversubplots:'axis',yaxis2:{...axisStyle,domain:[0,0.25],rangemode:'tozero',
        zeroline:true,ticksuffix:'%',title:{text:'日涨跌幅',font:{size:11}},automargin:true}}:{}),
      legend:{orientation:'h',x:0,y:-0.17,yanchor:'top'},showlegend:hasValues,
      annotations,height,
      margin:{t:16,b:62,l:54,r:24},paper_bgcolor:'transparent',plot_bgcolor:'transparent'
    },{responsive:true,displayModeBar:false},price?new Map([...lightColors,...priceLightColors]):lightColors);
  }

  function renderSentimentCard(day, chosen) {
    const total=day.scores[payload.target]?.values[0];
    const analyzed=chosen?.analyzed||0;
    el('sentiment-card-day').dateTime=day.day;
    el('sentiment-card-day').textContent=day.day;
    el('sentiment-coverage').textContent=total==null
      ? (analyzed?'已分析 '+analyzed+' 条 · 采集覆盖未确认':'采集覆盖未确认')
      : '已分析 '+analyzed+' / '+total+' 条';
    el('sentiment-measures').replaceChildren(...sentimentSeries.map(([key,label])=>{
      const item=document.createElement('div'), title=document.createElement('dt'), values=document.createElement('dd');
      const count=document.createElement('strong'), share=document.createElement('small');
      item.dataset.stance=key;title.textContent=label;
      count.textContent=analyzed?chosen[key]:'—';
      if(analyzed)share.textContent=(chosen[key]*100/analyzed).toLocaleString('zh-CN',{maximumFractionDigits:1})+'%';
      values.append(count,share);item.append(title,values);return item;
    }));
    const segments=analyzed?[...sentimentSeries.map(([key])=>key),'unknown']: [];
    el('sentiment-strip').replaceChildren(...segments.filter(key=>chosen[key]>0).map(key=>{
      const segment=document.createElement('span');
      segment.dataset.stance=key;segment.style.flexGrow=chosen[key];return segment;
    }));
    el('sentiment-caption').textContent=analyzed?'无法判断 '+chosen.unknown+' 条 · 占比按已分析帖子计算':'该归属日暂无已分类帖子';
  }

  function selectSentimentPoint(event) {
    const point=event.points?.find(point=>Number.isFinite(point.y)&&point.data?.meta!=null);
    const day=payload?.days.find(day=>day.day===point?.x);
    const chosen=day?.sentiment?.find(row=>row.version_id===point?.data?.meta);
    if(!chosen)return;
    sentimentCardDay=day.day;
    renderSentimentCard(day,chosen);
    el('sentiment-card').scrollIntoView({block:'nearest'});
  }

  function renderSentimentOverview(day, range) {
    const available=day.sentiment||[];
    const chosen=available.find(row=>row.version_id===sentimentChoice)??available[0];
    const recent=range.findLast(d=>d.sentiment?.some(row=>row.analyzed));
    const version=chosen??recent?.sentiment.find(row=>row.analyzed);
    const points=range.map(d=>({day:d.day,summary:d.sentiment?.find(row=>row.version_id===version?.version_id&&row.analyzed>0)}));
    const selected=points.find(point=>point.day===sentimentCardDay)?.summary;
    renderSentimentCard(selected?range.find(item=>item.day===sentimentCardDay):day,selected??chosen);
    const n=points.filter(point=>point.summary).length;
    el('sentiment-period').textContent=n?n+' / '+points.length+' 天有分类 · '+version.model
      : range.length?'按归属日统计':'起始日应早于或等于归属日';
    plot('sentiment-chart',sentimentSeries.map(([,label])=>label),(d,i)=>d.summary?.[sentimentSeries[i][0]],
      ['条','条','条'],{days:points,colors:sentimentSeries.map(([,,dark])=>dark),lightColors:sentimentLightColors,
        integer:true,zeroBased:true,markerSize:7,height:340,price:true,empty:'所选区间暂无逐帖分类',
        version:version?.version_id}).then(chart=>{
          chart.removeListener('plotly_click',selectSentimentPoint);
          chart.on('plotly_click',selectSentimentPoint);
        });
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
        +(covered.length?' 评分与基准图显示 '+first+(first===last?'':' 至 '+last)+'，区间内缺失值留空。':'')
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
    renderSentimentOverview(d,range);
    renderRankings(d);
    if(el('sentiment-panel').open&&sentimentDay!==current+sentimentLatestDay())loadSentiment();
    plot('volume',labels.slice(0,3),(x,i)=>x.scores[target]?.values[i],['条','个','个'],
      {days:range,price:true,height:470});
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

  function sentimentLatestDay(){
    return payload?.days.findLast(day=>day.scores?.[payload.target]||day.sentiment?.length)?.day
      || payload?.days.at(-1)?.day;
  }

  async function loadSentiment(offset=0,version=null) {
    const restoreFilter=document.activeElement?.dataset.sentimentFilter;
    const request=++sentimentRequest;
    const day=sentimentLatestDay();
    if(!day)return;
    const key=current+day;
    sentimentDay=key;
    const query=new URLSearchParams({code:current,day,offset});
    if(version)query.set('version',version);
    for(const [field,value] of Object.entries(sentimentFilters))if(value)query.set(field,value);
    el('sentiment-status').textContent='正在读取本地分类…';
    for(const id of ['sentiment-version-label','sentiment-prev','sentiment-next'])el(id).hidden=true;
    for(const id of ['sentiment-summary','sentiment-rows'])el(id).replaceChildren();
    try {
      const response=await fetch('/api/xueqiu-heat?'+query,{cache:'no-store'});
      if(!response.ok)throw Error();
      const data=await response.json();
      if(request!==sentimentRequest||key!==current+sentimentLatestDay())return;
      sentimentOffset=offset;sentimentNext=data.next_offset;
      const period=data.start?`${data.start} 至 ${day}`:`全部历史（截至 ${day}）`;
      el('sentiment-status').textContent=`${period} · 已分析 ${data.analyzed} / ${data.total} 条 · 已确认覆盖 ${data.covered_days} 天`;
      const selector=el('sentiment-version');
      selector.replaceChildren(...data.versions.map(item=>new Option(`${item.model} · ${item.prompt_version}`,item.id)));
      selector.value=data.version;el('sentiment-version-label').hidden=!data.versions.length;
      const labels=['看多','看空','中性','无法判断'];
      const kinds=['观点','新闻／公告','其他','无法判断'];
      const state=Object.entries(data.statuses).filter(([key])=>key!=='classified')
        .map(([key,count])=>sentimentStatuses[key]+' '+count).join('、');
      table('sentiment-summary',['立场','帖子数','内容类型','帖子数'],
        labels.map((label,i)=>[label,data.stances[label]||0,kinds[i],data.content_types[kinds[i]]||0]));
      if(state)el('sentiment-status').textContent+=' · '+state;
      if(query.has('author_name')||query.has('content_type')||query.has('stance')){
        el('sentiment-status').textContent+=data.matched?` · 筛选结果 ${data.matched} 条`:' · 没有符合条件的帖子';
      }
      table('sentiment-rows',[sentimentFilter('发布时间','days',sentimentPeriods),'帖子链接',
        sentimentFilter('作者','author_name',data.author_names.map(value=>[value,value])),
        sentimentFilter('内容','content_type',kinds.map(value=>[value,value])),
        sentimentFilter('立场','stance',labels.map(value=>[value,value])),'短理由'],
        data.rows.map(row=>{
          let post=row.post_id;
          if(row.post_url){
            post=document.createElement('a');
            post.href=row.post_url;
            post.target='_blank';
            post.rel='noopener noreferrer';
            post.textContent='link';
            post.setAttribute('aria-label','在新标签页打开雪球帖子 '+row.post_id);
          }
          const author=document.createElement('span');
          author.className='heat-post-author';
          author.textContent=row.author_name||'—';
          if(row.author_name)author.title=row.author_name;
          return [DashboardTime.format(new Date(row.created_ms).toISOString()),post,author,row.content_type||'—',
            row.stance||sentimentStatuses[row.status],row.reason?(row.reason+(row.flags?'（输入截断）':'')):'—'];
        }));
      el('sentiment-prev').hidden=offset===0;
      el('sentiment-next').hidden=sentimentNext==null;
      if(restoreFilter&&document.activeElement===document.body){
        el('sentiment-rows').querySelector(`[data-sentiment-filter="${restoreFilter}"]`)?.focus({preventScroll:true});
      }
    }catch{if(request===sentimentRequest)el('sentiment-status').textContent='读取逐帖分类失败';}
  }

  function sentimentFilter(label,field,options) {
    const wrapper=document.createElement('span');
    const select=document.createElement('select');
    const selected=sentimentFilters[field];
    wrapper.className='heat-sentiment-filter';
    wrapper.classList.toggle('filtered',field==='days'?selected!=='7':Boolean(selected));
    select.dataset.sentimentFilter=field;
    select.setAttribute('aria-label',label+'筛选');
    if(field!=='days')select.append(new Option('全部',''));
    for(const [value,title] of options)select.append(new Option(title,value));
    if(selected&&!options.some(([value])=>value===selected))select.append(new Option(selected,selected));
    select.value=selected;
    select.onchange=()=>{
      sentimentFilters[field]=select.value;
      loadSentiment(0,field==='days'?null:el('sentiment-version').value);
    };
    wrapper.append(label,select);
    return wrapper;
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
    if(!hidden&&active){
      const fromLink=openHeatLink;
      openHeatLink=false;
      load().then(()=>{
        if(fromLink&&active&&!el('tabs').hidden)el('tabs').scrollIntoView({block:'start'});
      });
    }
    else{
      generation++;
      window.dispatchEvent(new Event('resize'));
    }
  }
  window.heatStock=(code,title,hk,stocks=[])=>{
    stockNames=new Map(stocks.map(s=>[s.code,s.name]));
    if(current===code&&hidden===hk)return;
    current=code;name=title||'';hidden=hk;
    sentimentChoice=sentimentCardDay=null;
    sentimentFilters.content_type=sentimentFilters.stance=sentimentFilters.author_name='';
    sentimentFilters.days='7';
    dates.day=null;dates.from=null;sort=defaultSort();
    show();
  };
  tabs.forEach((b,i)=>b.onclick=()=>{active=!!i;show();});
  el('sentiment-panel').ontoggle=()=>{if(el('sentiment-panel').open&&sentimentLatestDay())loadSentiment();};
  el('sentiment-version').onchange=()=>{
    sentimentChoice=Number(el('sentiment-version').value);
    render();
    loadSentiment(0,sentimentChoice);
  };
  el('sentiment-prev').onclick=()=>loadSentiment(Math.max(0,sentimentOffset-50),el('sentiment-version').value);
  el('sentiment-next').onclick=()=>{if(sentimentNext!=null)loadSentiment(sentimentNext,el('sentiment-version').value);};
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
