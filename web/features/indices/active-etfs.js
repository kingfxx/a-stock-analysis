(()=>{
'use strict';
const el=id=>document.getElementById('etf-'+id);
const pricing=el('pricing'), date=el('date'), search=el('search'), table=el('table');
const tabs=document.querySelectorAll('.ix-tabs button'), modes=el('modes').children;
const number=(x,unit=1,digits=2)=>x==null?'—':(x/unit).toFixed(digits);
const signed=(x,unit=1,digits=2)=>x==null?'—':(x>0?'+':'')+number(x,unit,digits);
const percent=x=>x==null?'—':signed(x)+'%';
let data, mode=0, page=1, pageSize=50;

const controls=el('window'), sorts=[];
let days=1, direction=1;
const period=()=>mode===1?days:1;
const dialog=el('dialog'), trend=el('trend');
document.addEventListener('click',event=>{
  if(dialog.contains(event.target)||trend.contains(event.target)) return;
  const expanded=table.querySelector('button[aria-expanded="true"]');
  if(!expanded) return;
  const row=expanded.closest('tr'), detail=row.nextElementSibling;
  if(row.contains(event.target) || detail.contains(event.target)) return;
  detail.hidden=true;
  expanded.setAttribute('aria-expanded','false');
},true);

function showTab(active){
  tabs.forEach((button,i)=>{
    const selected=i===Number(active);
    button.setAttribute('aria-pressed',selected);
    document.getElementById(button.getAttribute('aria-controls')).hidden=!selected;
  });
  if(active && !date.disabled) load(date.value);
  if(!active) window.dispatchEvent(new Event('resize'));
}
tabs.forEach((button,i)=>button.onclick=()=>{
  const url=new URL(location.href);
  url.hash=i?'active-etfs':'';
  history.replaceState(history.state,'',url);
  showTab(Boolean(i));
});
if(location.hash==='#active-etfs') showTab(true);

async function load(day){
  pricing.disabled=date.disabled=true;
  el('data').hidden=true;
  el('status').textContent='正在读取本地清单…';
  try{
    const response=await fetch('/api/indices/active-etfs?date='+encodeURIComponent(day)+'&pricing='+pricing.value+'&days='+period());
    const d=await response.json();
    if(!response.ok) throw Error(d.error);
    if(!d.dates.length){
      el('status').textContent='暂无本地清单，请在后台维护的采集管理中查看进度。';
      return;
    }
    data=d;
    date.replaceChildren(...d.dates.map(x=>new Option(x,x,false,x===d.day)));
    const lag=d.lag?'（滞后 '+d.lag+' 个交易日）':'';
    el('status').textContent='份额与净值 '+d.reference+'　·　参考收盘价 '+(d.price_day||'暂无')+lag+
      (d.price_day && d.price_day!==d.reference?'　·　价格与净值不同日，占比仅供参考':'');
    const total=d.rows.reduce((sum,r)=>sum+(r.value??0),0);
    el('summary').replaceChildren();
    for(const [label,value] of [
      ['已估算市值（亿元）',d.rows.some(r=>r.value!=null)?number(total,1e8):'—'],
      ['可估算股票',d.rows.filter(r=>r.quantity!=null).length+' 只'],['清单',d.pcf+'/'+d.count],
      ['份额',d.shares+'/'+d.count],['参考价覆盖',d.priced+'/'+d.securities],
      [d.days===1?'相邻日可比 ETF':'区间可比 ETF',d.paired+'/'+d.count]]){
      const item=document.createElement('div'), strong=document.createElement('strong');
      strong.textContent=value;
      item.append(label,strong);
      el('summary').append(item);
    }
    el('data').hidden=false;
    page=1;
    render();
  }catch(error){el('status').textContent='读取失败，请切换标签重试。'+error.message;}
  finally{pricing.disabled=date.disabled=false;}
}
pricing.onchange=date.onchange=()=>load(date.value);
Array.from(modes).forEach((button,i)=>button.onclick=()=>{
  mode=i; search.value=''; refreshMode();
});
search.oninput=()=>{if(mode!==3) mode=2; refreshMode();};
function refreshMode(){
  page=1;
  if(data.days!==period()) load(date.value);
  else render();
}
controls.querySelectorAll('button').forEach((button,i)=>button.onclick=()=>{
  if(button.dataset.etfDays) days=Number(button.dataset.etfDays);
  else direction=i===0?1:-1;
  modes[1].textContent=direction===1?'十大增持股':'十大减持股';
  for(const sibling of button.parentElement.children) sibling.setAttribute('aria-pressed',sibling===button);
  sorts[1]=null;
  refreshMode();
});

const collator=new Intl.Collator('zh-CN',{numeric:true});
function sortable(rows,labels,fields,defaultColumn,defaultOrder=-1){
  const {column,order}=sorts[mode]||{column:defaultColumn,order:defaultOrder};
  const head=table.createTHead().insertRow();
  labels.forEach((label,index)=>{
    const th=document.createElement('th'), button=document.createElement('button');
    th.setAttribute('aria-sort',index!==column?'none':order===1?'ascending':'descending');
    button.textContent=label;
    button.onclick=()=>{
      const ascending=['rank','name','industry'].includes(fields[index][0]);
      sorts[mode]={column:index,order:index===column?-order:ascending?1:-1};
      page=1;
      render();
      table.tHead.rows[0].cells[index].firstChild.focus();
    };
    th.append(button);
    head.append(th);
  });
  return rows.map((row,i)=>({...row,rank:i+1})).sort((a,b)=>{
    for(const key of fields[column]){
      const x=a[key],y=b[key];
      if(x==null||y==null){
        if(x==null&&y==null) continue;
        return x==null?1:-1;
      }
      const diff=typeof x==='string'?collator.compare(x,y):x-y;
      if(diff) return order*diff;
    }
    return a.rank-b.rank;
  });
}
const pagers=['before','after'].map(position=>{
  const bar=el('pager').content.firstElementChild.cloneNode(true);
  table.parentElement[position](bar);
  const [range,size,prev,jump,next]=bar.children;
  function go(target){
    page=target;
    render();
    if(position==='after') el('modes').scrollIntoView({block:'start'});
  }
  size.onchange=()=>{pageSize=Number(size.value); go(1);};
  prev.onclick=()=>go(page-1);
  next.onclick=()=>go(page+1);
  jump.onchange=()=>go(Number(jump.value));
  return (total,start)=>{
    bar.hidden=mode!==2||!total;
    if(bar.hidden) return;
    const pages=Math.ceil(total/pageSize);
    range.textContent=(start+1)+'–'+Math.min(start+pageSize,total)+' / '+total+' 只';
    size.value=pageSize;
    prev.disabled=page===1;
    next.disabled=page===pages;
    jump.replaceChildren(...Array.from({length:pages},(_,i)=>new Option((i+1)+' / '+pages+' 页',i+1)));
    jump.value=page;
  };
});

function stockValue(row,q){
  return q==null||row.price==null?null:q*row.price;
}
function weight(value,assets){
  return value==null||!assets?'—':number(value/assets*100)+'%';
}
function openTrend(stock){
  const chart=el('trend-chart'), status=el('trend-status');
  const buttons=trend.querySelectorAll('button[value]');
  const day=data.day, earliest=data.dates.at(-1);
  let points=[], request;
  el('trend-title').textContent=stock.name+' · '+stock.code+' 持仓趋势';
  chart.hidden=true;
  trend.showModal();
  trend.onclose=()=>request?.abort();
  buttons.forEach(button=>button.onclick=()=>draw(Number(button.value)));
  async function draw(days){
    buttons.forEach(button=>button.setAttribute('aria-pressed',Number(button.value)===days));
    request?.abort();
    request=new AbortController();
    const {signal}=request;
    chart.hidden=true;
    status.textContent='正在读取持仓趋势…';
    try{
      if(!points.length || (days>points.length && points[0].day>earliest)){
        const params=new URLSearchParams({code:stock.code,date:day,days});
        const response=await fetch('/api/indices/active-etfs/trend?'+params,{signal});
        const result=await response.json();
        if(signal.aborted) return;
        if(!response.ok) throw Error(result.error);
        points=result.points;
      }
      const range=points.slice(-days);
      const count=range.filter(p=>p.quantity!=null).length;
      status.textContent='截至 '+day+' · 近 '+days+' 个交易日 · '+count+' 日有可估算持股';
      if(!count) return;
      const visible=range.slice(range.findIndex(p=>p.quantity!=null));
      chart.hidden=false;
      const ticks=visible.filter((_,i)=>i%Math.ceil(visible.length/(chart.clientWidth<600?2:6))===0);
      await ResearchTheme.plot(chart,[{
        x:visible.map(p=>p.day),y:visible.map(p=>p.quantity==null?null:p.quantity/1e4),
        type:'bar',name:'合计持股',width:Math.min(0.7,48*visible.length/chart.clientWidth),
        marker:{color:visible.map(p=>p.change>0?'#ff897d':p.change<0?'#49cda5':'#68d6e6')},
        customdata:visible.map(p=>p.change==null?'—':signed(p.change,1e4)+' 万股'),
        hovertemplate:'合计持股：%{y:.2f} 万股<br>较上一交易日：%{customdata}<extra></extra>'
      }],{
        autosize:true,margin:{l:66,r:28,t:18,b:44},hovermode:'x unified',
        xaxis:{type:'category',tickmode:'array',tickvals:ticks.map(p=>p.day),
          fixedrange:true},
        yaxis:{rangemode:'tozero',tickformat:'.2f',automargin:true,fixedrange:true},
        paper_bgcolor:'rgba(0,0,0,0)',plot_bgcolor:'rgba(0,0,0,0)',font:{color:'#edf4f4'}
      },{responsive:true,displayModeBar:false},new Map([['#68d6e6','#08728b'],['#ff897d','#c54432'],['#49cda5','#008267']]));
    }catch(error){
      if(!signal.aborted){
        chart.hidden=true;
        status.textContent='趋势加载失败，请点击时间范围重试。'+error.message;
      }
    }
  }
  draw(30);
}

function showFunds(cell,row){
  if(mode===2){
    const button=document.createElement('button');
    button.className='etf-trend-open';
    button.textContent='趋势';
    button.setAttribute('aria-haspopup','dialog');
    button.onclick=()=>openTrend(row);
    cell.prepend(button);
  }
  const list=document.createElement('div');
  list.className='fund-list';
  const entries=[...row.funds];
  for(const [code,fund] of Object.entries(data.funds)){
    if(fund.unknown.some(stock=>stock.code===row.code)) entries.push([code,null]);
  }
  const currentCodes=new Set(entries.map(([code])=>code));
  for(const code of [...Object.keys(row.changes),...Object.keys(row.transitions)]){
    if(!currentCodes.has(code)) entries.push([code,undefined]);
  }
  const labels=['主动 ETF','代码 ↗','持股（万股）','变化（万股）','市值（万元）','占基金净值','基金规模（亿元）'];
  function line(values,code){
    const div=document.createElement('div');
    values.forEach((text,i)=>{
      const item=document.createElement(i===1&&data.funds[code]?'button':'div');
      item.textContent=text;
      if(item.tagName==='BUTTON'){
        item.setAttribute('aria-label','查看'+data.funds[code].name+' '+code+' 持仓');
        item.onclick=()=>openFund(code,row.code);
      }
      if(i===3 && mode===1 && code && data.comparison[code] &&
         (code in row.changes || code in row.transitions)){
        const {start,end}=data.comparison[code], dates=document.createElement('small');
        dates.textContent=start+' → '+end;
        item.append(document.createElement('br'),dates);
      }
      div.append(item);
    });
    list.append(div);
  }
  line(labels);
  for(const [code,q] of entries){
    const fund=data.funds[code], value=stockValue(row,q);
    line([fund?.name??data.comparison[code].name,code,q===null?'数量未知':number(q,1e4),
          row.transitions[code]??signed(row.changes[code],1e4),number(value,1e4),
          weight(value,fund?.assets),number(fund?.assets,1e8)],code);
  }
  cell.append(list);
  if(entries.some(([,q])=>q===null)) cell.append('数量未知的基金仅列作参考，不计入持有 ETF 数。');
}

function fundPortfolio(code){
  const rows=[];
  for(const stock of data.rows){
    const entry=stock.funds.find(([id])=>id===code);
    if(entry) rows.push({...stock,q:entry[1],amount:stockValue(stock,entry[1])});
  }
  rows.sort((a,b)=>(b.amount??-1)-(a.amount??-1));
  const priced=rows.filter(r=>r.amount!=null);
  const total=priced.reduce((sum,r)=>sum+r.amount,0);
  return {rows,total:priced.length?total:null};
}

function renderFunds(query){
  pagers.forEach(update=>update(0,0));
  table.replaceChildren();
  const entries=Object.entries(data.funds)
    .filter(([code,f])=>(f.name+' '+code).toUpperCase().includes(query))
    .sort(([a,x],[b,y])=>(y.assets??-1)-(x.assets??-1)||a.localeCompare(b));
  el('hint').textContent=entries.length?
    (query?'匹配 ':'共 ')+entries.length+' 只 · 排名按基金规模 · 点击任意一行查看持仓':
    (query?'没有匹配的 ETF，请更换关键词。':'当日暂无可用基金清单。');
  if(!entries.length) return;
  const maxAssets=entries[0][1].assets||1;
  const funds=entries.map(([code,fund])=>{
    const {rows,total}=fundPortfolio(code);
    return {...fund,code,total,estimated:fund.shares==null?null:rows.length,missing:fund.unknown.length};
  });
  const sorted=sortable(funds,['排名','主动 ETF','规模（亿元）','估算股票市值（亿元）','可估算持股','数量未知','份额（亿份）','单位净值'],
    [['rank'],['name','code'],['assets'],['total'],['estimated'],['missing'],['shares'],['nav']],2);
  const body=table.createTBody();
  sorted.forEach(fund=>{
    const {code,total}=fund;
    const tr=body.insertRow(), button=document.createElement('button');
    tr.insertCell().textContent=String(fund.rank).padStart(2,'0');
    button.textContent=fund.name;
    button.setAttribute('aria-haspopup','dialog');
    const id=document.createElement('small');
    id.textContent=code;
    button.append(id);
    tr.insertCell().append(button);
    const assets=tr.insertCell();
    assets.textContent=number(fund.assets,1e8);
    assets.className='etf-metric';
    assets.style.setProperty('--width',100*fund.assets/maxAssets+'%');
    for(const value of [number(total,1e8),fund.estimated??'—',fund.unknown.length,
                        number(fund.shares,1e8),fund.nav==null?'—':fund.nav.toFixed(4)]){
      tr.insertCell().textContent=value;
    }
    tr.onclick=()=>openFund(code);
  });
}

function appendIndustry(tr,stock){
  const cell=tr.insertCell();
  cell.textContent=stock.industry||'';
  cell.title=(stock.industry_path||[]).join(' › ');
}

function openFund(code,source){
  const fund=data.funds[code], filter=el('filter'), positions=el('positions');
  const {rows,total}=fundPortfolio(code);
  el('title').textContent=fund.name+' · '+code;
  el('basis').textContent='清单 '+data.day+'　份额与净值 '+data.reference+'　参考收盘价 '+(data.price_day||'暂无')+'　基金规模 '+number(fund.assets,1e8)+
    ' 亿元　已估算股票市值 '+number(total,1e8)+' 亿元　可估算持股 '+rows.length+' 只　数量未知 '+fund.unknown.length+' 只';
  rows.push(...fund.unknown);
  const head=['股票','代码','持股（万股）','市值（万元）','占基金净值','申万二级'];
  positions.replaceChildren();
  const header=positions.createTHead().insertRow();
  for(const name of head){
    const th=document.createElement('th'); th.textContent=name; header.append(th);
  }
  const body=positions.createTBody();
  function draw(){
    const query=filter.value.trim().toUpperCase();
    const matches=rows.filter(r=>[r.name,r.code,...(r.industry_path||[])].join(' ').toUpperCase().includes(query));
    el('count').textContent=query?'匹配 '+matches.length+' 只':'持仓明细';
    body.replaceChildren();
    for(const r of matches){
      const tr=body.insertRow();
      if(r.code===source) tr.className='fund-source';
      for(const value of [r.name,r.code,r.q==null?'数量未知':number(r.q,1e4),
                          number(r.amount,1e4),weight(r.amount,fund.assets)]){
        tr.insertCell().textContent=value;
      }
      appendIndustry(tr,r);
    }
    positions.parentElement.scrollTo(0,0);
  }
  filter.value='';
  filter.oninput=draw;
  draw();
  dialog.showModal();
}

function render(){
  Array.from(modes).forEach((btn,i)=>btn.setAttribute('aria-pressed',i===mode));
  const gain=mode===1, query=search.value.trim().toUpperCase();
  search.placeholder=mode===3?'搜索 ETF 名称或代码':'搜索股票名、代码或行业';
  search.setAttribute('aria-label',search.placeholder);
  table.classList.toggle('etf-directory',mode===3);
  controls.hidden=!gain;
  if(mode===3) return renderFunds(query);
  let rows=data.rows;
  if(gain) rows=rows.filter(r=>direction*r.delta>0).sort((a,b)=>direction*(b.delta-a.delta));
  else if(mode===0) rows=rows.filter(r=>r.value!=null);
  else rows=rows.filter(r=>r.quantity!=null && [r.name,r.code,...(r.industry_path||[])].join(' ').toUpperCase().includes(query));
  if(mode!==2) rows=rows.slice(0,10);
  const waiting=!data.paired;
  const action=direction===1?'增持':'减持';
  const hint=el('hint');
  if(gain){
    const ranges=Object.values(data.comparison);
    const requested=data.baseline?data.baseline+' → '+data.day:'截至 '+data.day+' 近 '+data.days+' 个交易日';
    const coverage=['所选 '+requested,'可比 ETF '+data.paired+'/'+data.count];
    const shortened=ranges.filter(r=>r.start!==data.baseline || r.end!==data.day).length;
    if(shortened){
      const start=ranges.map(r=>r.start).sort()[0], end=ranges.map(r=>r.end).sort().at(-1);
      coverage.push('可比数据 '+start+' → '+end,shortened+' 只按区间内已有快照计算');
    }
    coverage.push(waiting?'区间内暂无具备两日可比数据的 ETF。':rows.length?
      '按净'+action+'股数入榜，点击股票查看各基金实际对比日期 · * 部分数量未知':'暂无可比净'+action+'。');
    hint.textContent=coverage.join(' · ');
  }else{
    hint.textContent=!rows.length?(query?'没有匹配的股票，请更换关键词。':'尚无可排名数据，请检查份额和行情覆盖。'):
      (mode===2?'共 '+rows.length+' 只':'按估算市值入榜')+' · 点击股票查看基金明细 · * 部分数量未知'+
      (waiting?' · 相邻日数据不足，持股变化暂缺':' · 变化仅汇总两日均有正股数的 ETF');
  }
  table.replaceChildren();
  const start=mode===2?(page-1)*pageSize:0;
  pagers.forEach(update=>update(rows.length,start));
  if(!rows.length) return;
  const columns=['排名','股票','市值（亿元）','持股（万股）','净变化（万股）','变化率','当日涨跌',gain?'可比 / 当日持有':'可比 / 持有','申万二级'];
  const fields=[['rank'],['name','code'],['value'],['quantity'],['delta'],['rate'],['change'],['paired','held'],['industry']];
  if(gain){
    columns.splice(3,0,'净变化');
    fields.splice(3,0,['change_value']);
  }
  const maxMetric=gain?rows[0].delta:rows[0].value||1;
  const sorted=sortable(rows.map(r=>({...r,paired:Object.keys(r.changes).length,held:r.funds.length})),columns,
    fields,fields.findIndex(([field])=>field===(gain?'delta':'value')),gain?-direction:-1);
  const body=table.createTBody();
  sorted.slice(start,start+pageSize).forEach(r=>{
    const tr=body.insertRow(), btn=document.createElement('button');
    tr.insertCell().textContent=String(r.rank).padStart(2,'0');
    btn.textContent=r.name+(r.partial?' *':'');
    const code=document.createElement('small'); code.textContent=r.code;
    btn.append(code);
    btn.setAttribute('aria-expanded','false');
    tr.insertCell().append(btn);
    const value=tr.insertCell();
    value.textContent=number(r.value,1e8);
    if(gain){
      const changeValue=tr.insertCell();
      changeValue.textContent=signed(r.change_value,1e8,3);
      changeValue.className=r.change_value>0?'etf-up':r.change_value<0?'etf-down':'';
      changeValue.title=r.change_price==null?'暂无未复权收盘价':
        r.change_price_day+' 未复权收盘价 '+r.change_price+' 元';
    }
    tr.insertCell().textContent=number(r.quantity,1e4);
    const delta=tr.insertCell();
    delta.textContent=signed(r.delta,1e4);
    delta.className=r.delta>0?'etf-up':r.delta<0?'etf-down':'';
    const metric=gain?delta:value;
    metric.classList.add('etf-metric');
    metric.style.setProperty('--width',100*(gain?r.delta:r.value)/maxMetric+'%');
    for(const [index,x] of [r.rate,r.change].entries()){
      const cell=tr.insertCell();
      cell.textContent=index===1 && x==null?'':percent(x);
      cell.className=x>0?'etf-up':x<0?'etf-down':'';
    }
    tr.insertCell().textContent=r.paired+' / '+r.held;
    appendIndustry(tr,r);
    const detail=body.insertRow(); detail.hidden=true;
    const cell=detail.insertCell(); cell.colSpan=columns.length;
    if(r.delta!=null) cell.append('净变化 '+signed(r.delta,1e4)+' 万股　申赎影响 '+signed(r.flow,1e4)+' 万股　配置影响 '+signed(r.allocation,1e4)+' 万股',document.createElement('br'));
    tr.onclick=()=>{
      if(!cell.querySelector('.fund-list')) showFunds(cell,r);
      detail.hidden=!detail.hidden;
      btn.setAttribute('aria-expanded',!detail.hidden);
    };
  });
}
})();
