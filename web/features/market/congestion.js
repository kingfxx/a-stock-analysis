(() => {
  'use strict';
  function periodKey(day,frequency) {
    if(frequency==='day')return day;
    if(frequency==='month')return day.slice(0,7);
    const date=new Date(day+'T00:00:00Z');
    date.setUTCDate(date.getUTCDate()-(date.getUTCDay()+6)%7);
    return date.toISOString().slice(0,10);
  }
  function chartSeries(channels,pointRows,frequency,pointFrequency='daily') {
    const congestion=new Map(),points=new Map(pointRows.map(row=>[row.observation_date,row.close]));
    for(const channel of ['bigquant_calculated','api_history','html_recent_table']) {
      for(const row of channels[channel]?.rows||[]) {
        if(!congestion.has(row.observation_date)||row.value!==null)congestion.set(row.observation_date,row.value);
      }
    }
    const allDates=[...new Set([...congestion.keys(),...points.keys()])].sort(),periods=new Map();
    for(const day of allDates)periods.set(periodKey(day,frequency),day);
    // A monthly source keeps its actual observation dates, never fictitious daily/weekly closes.
    if(pointFrequency==='monthly') {
      for(const row of pointRows)periods.set(periodKey(row.observation_date,frequency),row.observation_date);
    }
    const dates=[...periods.values()];
    const pointDates=pointFrequency==='monthly'?pointRows.map(row=>row.observation_date):dates;
    return {dates,congestion:dates.map(day=>congestion.get(day)??null),pointDates,points:pointDates.map(day=>points.get(day)??null),firstCongestion:[...congestion.keys()].sort()[0]};
  }
  function leguCloseOverlay(channels) {
    const byDate=new Map();
    for(const channel of ['bigquant_calculated','api_history','html_recent_table']) {
      for(const row of channels[channel]?.rows||[]) {
        if(!byDate.has(row.observation_date)||row.close!==null)byDate.set(row.observation_date,row.close??null);
      }
    }
    const rows=[...byDate].sort(([a],[b])=>a.localeCompare(b)).map(([observation_date,close])=>({observation_date,close}));
    const valid=rows.filter(row=>row.close!==null);
    return {available:valid.length>0,provider:'legu',frequency:'daily',return_type:'congestion_close',
      first_date:valid[0]?.observation_date,last_date:valid.at(-1)?.observation_date,rows};
  }
  function dailyStatistics(channels,lower='',upper='9999-12-31') {
    const byDate=new Map();
    for(const channel of ['bigquant_calculated','api_history','html_recent_table']) {
      for(const row of channels[channel]?.rows||[]) {
        if(row.observation_date>=lower&&row.observation_date<=upper&&typeof row.value==='number'&&Number.isFinite(row.value))byDate.set(row.observation_date,row.value);
      }
    }
    const rows=[...byDate].sort(([a],[b])=>a.localeCompare(b));
    if(!rows.length)return {count:0,current:null,percentile:null,rank:-1};
    const values=rows.map(([,value])=>value).sort((a,b)=>a-b),count=values.length,current=rows.at(-1)[1];
    const quantile=fraction=>{const at=(count-1)*fraction,lo=Math.floor(at),hi=Math.ceil(at);return values[lo]+(values[hi]-values[lo])*(at-lo);};
    const mean=values.reduce((sum,value)=>sum+value,0)/count;
    const stddev=Math.sqrt(values.reduce((sum,value)=>sum+(value-mean)**2,0)/count);
    const percentile=Math.round(1000*values.filter(value=>value<current).length/count)/10;
    const rank=percentile<=5?0:percentile<=20?1:percentile<40?2:percentile<=60?3:percentile<80?4:percentile<95?5:6;
    return {count,current,currentDate:rows.at(-1)[0],firstDate:rows[0][0],percentile,rank,
      high:quantile(.8),median:quantile(.5),low:quantile(.2),mean,stddev,stddevHigh:mean+stddev,stddevLow:mean-stddev};
  }
  function totalAmountSeries(channels,dates,frequency) {
    const byDate=new Map();
    for(const channel of ['bigquant_calculated','api_history','html_recent_table']) {
      for(const row of channels[channel]?.rows||[]) {
        const value=row.total_amount_yi;
        if(Number.isFinite(value)&&value>=0)byDate.set(row.observation_date,value);
      }
    }
    const totals=new Map();
    for(const [day,value] of byDate) {
      const key=periodKey(day,frequency);
      totals.set(key,(totals.get(key)||0)+value);
    }
    return dates.map(day=>totals.get(periodKey(day,frequency))??null);
  }
  function dailyDetails(channels, pointRows, pointFrequency, end, days) {
    const cutoff = new Date(end + 'T00:00:00Z');
    cutoff.setUTCDate(cutoff.getUTCDate() - (days - 1));
    const start = cutoff.toISOString().slice(0, 10);
    const market = chartSeries(channels, pointFrequency === 'daily' ? pointRows : [], 'day');
    const amounts = totalAmountSeries(channels, market.dates, 'day');
    const rows = new Map();
    market.dates.forEach((date, i) => {
      if (date < start || date > end) return;
      const amount = amounts[i];
      const previous = amounts[i - 1];
      rows.set(date, {date, congestion: market.congestion[i], amount,
        change: amount != null && previous != null ? amount - previous : null});
    });
    for (const {observation_date: date, close} of pointRows) {
      if (date < start || date > end) continue;
      rows.set(date, {...rows.get(date), date, close});
    }
    return [...rows.values()].sort((a, b) => b.date.localeCompare(a.date));
  }
  if(typeof module!=='undefined'&&module.exports)module.exports={periodKey,chartSeries,leguCloseOverlay,dailyStatistics,totalAmountSeries,dailyDetails};
  if(typeof window!=='undefined')window.CongestionStats={periodKey,dailyStatistics};
  if(typeof document==='undefined')return;
  const el=id=>document.getElementById('congestion-'+id);
  const leguCloseKey='legu:congestion-close';
  let data=null,controller=null,requestNumber=0,pollTimer=null,amountOverlay=false,crosshairTimer=null;
  let detailDays = 30, detailIndex = null;
  const fmt=(value, digits=2)=>value===null||value===undefined?'—':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:digits,minimumFractionDigits:digits});
  const time=value=>window.DashboardTime.format(value);
  const today=()=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  async function api(url,body,signal) {
    const response=await fetch(url,{cache:'no-store',signal,...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'请求失败');
    return result;
  }
  function lowerBound() {
    if(el('range').value==='all')return '';
    const [year,month,day]=today().split('-').map(Number),target=year-Number(el('range').value);
    const last=new Date(Date.UTC(target,month,0)).getUTCDate();
    return `${target}-${String(month).padStart(2,'0')}-${String(Math.min(day,last)).padStart(2,'0')}`;
  }
  function selectedOverlay() {
    return el('index').value === leguCloseKey ? leguCloseOverlay(data.channels) : data.overlay;
  }
  function renderDetails() {
    const dates = el('detail-dates');
    const body = el('detail-body');
    dates.replaceChildren(dates.firstElementChild);
    body.replaceChildren();
    const overlay = detailIndex === el('index').value ? selectedOverlay() : null;
    const rows = overlay ? dailyDetails(data.channels, overlay.rows || [], overlay.frequency, today(), detailDays) : [];
    if (!rows.length) {
      body.insertRow().insertCell().textContent = overlay ? '当前范围暂无日度明细' : '等待所选指数数据…';
      return;
    }
    for (const row of rows) {
      const heading = document.createElement('th');
      heading.scope = 'col';
      heading.textContent = row.date;
      dates.append(heading);
    }
    const pointName = el('index').selectedOptions[0]?.textContent || '指数';
    const metrics = [
      [`${pointName}（点）`, row => fmt(row.close)],
      ['大盘拥挤度', row => row.congestion == null ? '—' : fmt(row.congestion * 100) + '%'],
      ['全 A 成交额（亿元）', row => fmt(row.amount, 0), true],
    ];
    for (const [name, format, showChange] of metrics) {
      const tr = body.insertRow();
      const heading = document.createElement('th');
      heading.scope = 'row';
      heading.textContent = name;
      tr.append(heading);
      for (const row of rows) {
        const cell = tr.insertCell();
        cell.textContent = format(row);
        if (!showChange) continue;
        const change = document.createElement('span');
        const delta = row.change == null ? null : Number(row.change.toFixed(0)) + 0;
        change.textContent = (delta > 0 ? '+' : '') + fmt(delta, 0);
        if (delta > 0) change.className = 'amount-up';
        if (delta < 0) change.className = 'amount-down';
        cell.append(' ', change);
      }
    }
  }
  function draw() {
    if(!data)return;
    const lower=lowerBound(),upper=today();
    const stats=dailyStatistics(data.channels,lower,upper),std=el('benchmark').value==='stddev';
    const span=el('range').value==='all'?'全部历史':`近 ${el('range').value} 年`;
    const percent=value=>value===null||value===undefined?'—':fmt(value*100)+'%';
    const levels=std?[stats.stddevHigh,stats.mean,stats.stddevLow]:[stats.high,stats.median,stats.low];
    const colors=['#ed8180','#f4b560','#6ac9aa'];
    el('position').textContent=stats.count?['极低','低拥挤','偏低','适中','偏高','拥挤','极拥挤'][stats.rank]:'待判断';
    el('position').dataset.tone=stats.count?String(stats.rank):'';
    el('basis').textContent=stats.count?`${span} · 历史分位 ${stats.percentile.toFixed(1)}%`:'暂无有效分位';
    el('history-summary').textContent=stats.count?`历史：当前高于${span} ${stats.percentile.toFixed(1)}% 的日样本（${stats.count} 个）。切换展示频率和叠加指数不改变分位。`:'所选时间范围暂无有效日频样本。';
    el('comparison').textContent='按所选区间的有效日频拥挤度判断自身历史位置，不代表后续指数涨跌。'+(std&&stats.count?` 均值 ${percent(stats.mean)}，总体标准差 ${percent(stats.stddev)}。`:'');
    ['high','median','low'].forEach((id,i)=>{el(id).textContent=percent(levels[i]);el(id+'-label').textContent=std?['上限（均值 +1σ）','均值','下限（均值 −1σ）'][i]:['高拥挤（80% 分位）','中值（50% 分位）','低拥挤（20% 分位）'][i];});
    el('current').textContent=percent(stats.current);
    if (stats.currentDate) {
      const [currentAmount] = totalAmountSeries(data.channels, [stats.currentDate], 'day');
      const amountText = currentAmount == null ? '—' : currentAmount.toFixed(0);
      el('date').textContent = `${stats.currentDate}  ${amountText} 亿`;
    } else {
      el('date').textContent = '暂无有效观察';
    }
    const visible=row=>row.observation_date>=lower&&row.observation_date<=upper;
    const overlay=selectedOverlay();
    const pointRows=(overlay.rows||[]).filter(visible);
    const channels=Object.fromEntries(Object.entries(data.channels).map(([key,series])=>[key,{rows:series.rows.filter(visible)}]));
    const frequency=el('frequency').value==='auto'?(el('range').value==='5'?'day':'week'):el('frequency').value;
    const series=chartSeries(channels,pointRows,frequency,overlay.frequency),dates=series.dates;
    const amountValues=totalAmountSeries(channels,dates,frequency),hasAmountSeries=amountOverlay&&amountValues.some(value=>value!==null);
    const amountByPeriod=new Map(dates.map((date,index)=>[periodKey(date,frequency),amountValues[index]]));
    const traces=[{x:dates,y:series.congestion,type:'scatter',mode:'lines',name:'大盘拥挤度',
      ...(hasAmountSeries?{customdata:amountValues}:{}),line:{color:'#66aaf0',width:2},connectgaps:false,
      hovertemplate:'拥挤度：%{y:.2%}'+(hasAmountSeries?'<br>市场成交总额：%{customdata:.2f} 亿元':'')+'<extra></extra>'}];
    const pointName=el('index').selectedOptions[0]?.textContent||'指数';
    const hasPointSeries=overlay.available&&pointRows.some(row=>row.close!==null);
    if(hasPointSeries) {
      traces.push({x:series.pointDates,y:series.points,type:'scatter',mode:'lines',name:pointName,yaxis:'y2',
        line:{color:'#f4d35e',width:1.8},connectgaps:false,
        hovertemplate:pointName+'：%{y:.2f} 点<extra></extra>'});
    }
    if(hasAmountSeries)traces.push({x:dates,y:amountValues,type:'bar',name:'全A成交额',xaxis:'x2',yaxis:'y3',
      marker:{color:'#c792ea'},opacity:.62,hovertemplate:'市场成交总额：%{y:.2f} 亿元<extra></extra>'});
    el('amount').setAttribute('aria-pressed',String(amountOverlay));
    el('detail').hidden = !hasAmountSeries;
    if (hasAmountSeries) renderDetails();
    el('amount-note').hidden=!amountOverlay;
    el('amount-note').textContent=amountOverlay?(hasAmountSeries?'全A成交额按亿元显示；日频显示当日值，周／月频显示区间内有效日成交额合计，缺值不补。':'当前区间暂无有效全A成交额。'):'';
    el('chart').setAttribute('aria-label',hasAmountSeries?'大盘拥挤度、指数点位与全A成交额走势':'大盘拥挤度与所选宽基指数双轴趋势图');
    const axes={},mainYaxis={title:{text:'拥挤度（%）'},tickformat:'.0%',gridcolor:'#30434d'};
    if(hasPointSeries)axes.yaxis2={title:{text:'指数点位',font:{color:'#f4d35e'}},overlaying:'y',side:'right',showgrid:false,tickfont:{color:'#f4d35e'},rangemode:'tozero'};
    if(hasAmountSeries) {
      axes.xaxis2={type:'date',matches:'x',anchor:'y3',gridcolor:'#30434d',tickformat:'%Y-%m',hoverformat:'%Y-%m-%d'};
      axes.yaxis3={domain:[0,.2],anchor:'x2',title:{text:'成交额（亿元）',font:{color:'#c792ea'}},side:'right',showgrid:false,tickfont:{color:'#c792ea'},rangemode:'tozero'};
      mainYaxis.domain=[.3,1];
    }
    const thresholdShapes=levels.flatMap((value,i)=>!Number.isFinite(value)?[]:[{type:'line',xref:'paper',yref:'y',x0:0,x1:1,y0:value,y1:value,line:{color:colors[i],dash:'dash',width:1.5}}]);
    const chart=el('chart');
    chart._congestionBaseShapes=thresholdShapes;
    const renderPromise=(globalThis.ResearchTheme?.plot ?? Plotly.react)(chart,traces,{paper_bgcolor:'#1a2429',plot_bgcolor:'#1a2429',font:{color:'#edf4f4'},
      uirevision:JSON.stringify([el('index').value,el('range').value,frequency,amountOverlay]),
      margin:{l:65,r:hasPointSeries?110:75,t:20,b:hasAmountSeries?68:76},hovermode:'x unified',barmode:'overlay',legend:{orientation:'h',x:0.5,xanchor:'center',y:-0.2},
      xaxis:{type:'date',gridcolor:'#30434d',tickformat:'%Y-%m',hoverformat:'%Y-%m-%d',range:[lower||series.firstCongestion||dates[0]||upper,upper],...(hasAmountSeries?{anchor:'y',showticklabels:false,showline:false}:{})},
      yaxis:mainYaxis,
      ...axes,
      shapes:thresholdShapes,
      annotations:!series.firstCongestion?[{text:'暂无本地区间数据，请先获取历史',xref:'paper',yref:'paper',x:0.5,y:0.5,showarrow:false,font:{color:'#9aadb3'}}]:[]
    },{responsive:true,displaylogo:false});
    renderPromise.then(()=>{
      if(!chart._congestionCrosshairBound) {
        chart._congestionCrosshairBound=true;
        chart.on('plotly_hover',event=>{
          clearTimeout(crosshairTimer);
          const hoveredDate=event?.points?.find(point=>point.x!==undefined)?.x;
          if(hoveredDate===undefined)return;
          const line={type:'line',xref:'x',yref:'paper',x0:hoveredDate,x1:hoveredDate,y0:0,y1:1,layer:'above',line:{color:'#9aadb3',width:1,dash:'dot'}};
          (globalThis.ResearchTheme?.relayout ?? Plotly.relayout)(chart,{shapes:[...(chart._congestionBaseShapes||[]),line]});
        });
        chart.on('plotly_unhover',()=>{
          clearTimeout(crosshairTimer);
          crosshairTimer=setTimeout(()=>(globalThis.ResearchTheme?.relayout ?? Plotly.relayout)(chart,{shapes:chart._congestionBaseShapes||[]}),60);
        });
      }
    });
    const providers={csindex:'中证指数',sina:'新浪',sws:'申万宏源',legu:'乐咕乐股'};
    const basis={unspecified:'来源未标识收益口径',price:'价格指数',total_return:'全收益指数',net_return:'净收益指数',congestion_close:'拥挤度采集附带的收盘价'};
    el('points').textContent=overlay.available?`点位：${providers[overlay.provider]||overlay.provider} · ${overlay.frequency==='daily'?'日频':'月频'} · ${basis[overlay.return_type]||overlay.return_type} · ${overlay.first_date}—${overlay.last_date}${pointRows.some(r=>r.close!==null)?'':'；本区间暂无点位'}`:'该指数暂无本地点位数据，可前往后台维护的采集管理补充。';
  }
  function renderProgress(operation=data?.operations[0]) {
    let result={};try{result=JSON.parse(operation?.result_json||'{}');}catch{}
    el('status').textContent=operation?.status==='running'?(result.message||'正在采集，等待任务完成…'):
      result.message||(data.initialized?'本地数据已就绪':'请前往采集管理获取／恢复历史。');

  }
  function schedulePoll() {
    clearTimeout(pollTimer);pollTimer=null;
    if(data?.running&&!document.hidden)pollTimer=setTimeout(pollProgress,10000);
  }
  async function pollProgress() {
    if(!data)return load();
    const number=requestNumber;
    try {
      const status=await api('/api/indices/status');
      if(number!==requestNumber)return;
      data.running=status.operations.some(operation=>operation.status==='running');
      renderProgress(status.operations[0]);
      if(!data.running){await load();return;}
    }catch(error){el('status').textContent='进度读取失败：'+error.message;}
    schedulePoll();
  }
  function render() {
    const selected=el('index').value;
    const indices=[...data.broad_indices];
    if(!indices.some(row=>row.index_code==='cn:000001'))indices.unshift({index_code:'cn:000001',name:'上证指数'});
    indices.splice(indices.findIndex(row=>row.index_code==='cn:000001')+1,0,{index_code:leguCloseKey,name:'上证指数-legu'});
    el('index').replaceChildren(...indices.map(row=>{const option=document.createElement('option');option.value=row.index_code;option.textContent=row.name;return option;}));
    el('index').value=indices.some(row=>row.index_code===selected)?selected:'cn:000001';
    detailIndex = el('index').value;
    const supplemented=data.supplemented_dates||[];
    el('coverage').textContent=`API 有值至 ${data.channels.api_history.last_value_date||'—'}；网页有值至 ${data.channels.html_recent_table.last_value_date||'—'}。共 ${data.valid_dates} 个有值日期，${data.missing_dates.length} 个已知缺值日期；全历史覆盖率未核实。`+(supplemented.length?`其中 ${supplemented.length} 日使用 BigQuant 自算补值，原始 Legu 缺值保留；对应 close 取本地中证上证日频点数，口径可能与 Legu 有差异。`:'');
    el('gaps').textContent=data.missing_dates.length?`待补日期（${data.missing_dates.length}）：${data.missing_dates.join('、')}`:'已返回日期中暂无缺值；未返回的历史日期覆盖情况未知。';
    el('conflicts').textContent=data.conflicts.length?'来源值有差异：'+data.conflicts.map(row=>`${row.date} API ${fmt(row.values.api_history*100)}% / 网页 ${fmt(row.values.html_recent_table*100)}%`).join('；'):'';
    renderProgress();
    el('check').textContent=data.last_check?`最近请求：${time(data.last_check.obtained_at)} · ${data.last_check.parse_status==='complete'?'解析成功':'未通过解析'}${data.last_check.file_path?' · 初始化归档':' · 仅数据库记录'}`:'尚无请求记录';
    el('schedule').textContent=`自动检查${data.schedule.enabled?'已开启':'已关闭'} · 北京时间 ${data.schedule.local_time}；设置统一在采集管理修改。`;
    el('recent').replaceChildren(...data.channels.html_recent_table.rows.filter(r=>r.value!==null).slice(-30).reverse().map(row=>{
      const tr=document.createElement('tr');
      for(const value of [row.observation_date,fmt(row.value*100)+'%',fmt(row.close),fmt(row.top5_amount_yi),fmt(row.total_amount_yi)]){const td=document.createElement('td');td.textContent=value;tr.append(td);}
      return tr;
    }));
    draw();
  }
  async function load() {
    const number=++requestNumber;
    if(controller)controller.abort();controller=new AbortController();
    try {
      const code=el('index').value===leguCloseKey?'cn:000001':el('index').value;
      const result=await api('/api/indices/congestion?'+new URLSearchParams({code,compact:'1'}),null,controller.signal);
      if(result.row_fields){
        const fields=result.row_fields;
        for(const channel of Object.values(result.channels)){
          channel.rows=channel.rows.map(values=>Object.fromEntries(fields.map((key,i)=>[key,values[i]])));
        }
        if(result.overlay.rows)result.overlay.rows=result.overlay.rows.map(([observation_date,close])=>({observation_date,close}));
      }
      if(number!==requestNumber)return;
      data=result;render();
    }catch(error){if(error.name!=='AbortError')el('status').textContent='读取失败：'+error.message;}
    finally {
      if(number===requestNumber) {
        schedulePoll();
      }
    }
  }
  el('range').onchange=draw;
  el('index').onchange=()=>{
    if (!el('detail').hidden) renderDetails();
    load();
  };
  el('frequency').onchange=draw;
  el('benchmark').onchange=draw;
  el('amount').onclick=()=>{amountOverlay=!amountOverlay;draw();};
  el('detail-range').onclick=event=>{
    const button = event.target.closest('button[data-days]');
    if (!button) return;
    detailDays = Number(button.dataset.days);
    for (const option of el('detail-range').querySelectorAll('button')) {
      option.setAttribute('aria-pressed', String(option === button));
    }
    renderDetails();
    el('detail-scroll').scrollLeft = 0;
  };
  document.addEventListener('visibilitychange',()=>{clearTimeout(pollTimer);pollTimer=null;if(!document.hidden)pollProgress();});
  document.addEventListener('index-collection-change',event=>{if(event.detail?.source!=='congestion')pollProgress();});
  function start(){if(!requestNumber)load();}
  document.addEventListener('index-valuation-ready',start,{once:true});
  setTimeout(start,4000);
})();
