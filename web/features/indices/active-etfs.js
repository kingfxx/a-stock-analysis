(()=>{
'use strict';
const el=id=>document.getElementById('etf-'+id);
const pricing=el('pricing'), date=el('date'), search=el('search'), table=el('table');
const tabs=document.querySelectorAll('.ix-tabs button'), modes=el('modes').children;
const number=(x,unit=1)=>x==null?'—':(x/unit).toFixed(2);
const signed=(x,unit=1)=>x==null?'—':(x>0?'+':'')+number(x,unit);
const percent=x=>x==null?'—':signed(x)+'%';
let data, mode=0, page=1, pageSize=50;

const dialog=el('dialog');
dialog.addEventListener('click',event=>{
  if(event.target!==dialog) return;
  const {left,right,top,bottom}=dialog.getBoundingClientRect();
  if(event.clientX<left || event.clientX>right || event.clientY<top || event.clientY>bottom){
    dialog.close();
  }
});
document.addEventListener('click',event=>{
  if(dialog.contains(event.target)) return;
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
    const response=await fetch('/api/indices/active-etfs?date='+encodeURIComponent(day)+'&pricing='+pricing.value);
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
      ['可估算股票',d.rows.length+' 只'],['清单',d.pcf+'/'+d.count],
      ['份额',d.shares+'/'+d.count],['参考价覆盖',d.priced+'/'+d.securities],
      ['相邻日可比 ETF',d.paired+'/'+d.count]]){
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
  mode=i; search.value=''; page=1; render();
});
search.oninput=()=>{if(mode!==3) mode=2; page=1; render();};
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
function showFunds(cell,row){
  const list=document.createElement('div');
  list.className='fund-list';
  const entries=[...row.funds];
  for(const [code,fund] of Object.entries(data.funds)){
    if(fund.unknown.some(stock=>stock.code===row.code)) entries.push([code,null]);
  }
  const labels=['主动 ETF','代码 ↗','持股（万股）','变化（万股）','市值（万元）','占基金净值','基金规模（亿元）'];
  function line(values,code){
    const div=document.createElement('div');
    values.forEach((text,i)=>{
      const item=document.createElement(i===1&&code?'button':'div');
      item.textContent=text;
      if(item.tagName==='BUTTON'){
        item.setAttribute('aria-label','查看'+data.funds[code].name+' '+code+' 持仓');
        item.onclick=()=>openFund(code,row.code);
      }
      div.append(item);
    });
    list.append(div);
  }
  line(labels);
  for(const [code,q] of entries){
    const fund=data.funds[code], value=stockValue(row,q);
    line([fund.name,code,q==null?'数量未知':number(q,1e4),
          row.transitions[code]??signed(row.changes[code],1e4),number(value,1e4),
          weight(value,fund.assets),number(fund.assets,1e8)],code);
  }
  cell.append(list);
  if(entries.length>row.funds.length) cell.append('数量未知的基金仅列作参考，不计入持有 ETF 数。');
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
    (query?'匹配 ':'共 ')+entries.length+' 只 · 按基金规模排序 · 点击任意一行查看持仓':
    (query?'没有匹配的 ETF，请更换关键词。':'当日暂无可用基金清单。');
  if(!entries.length) return;
  const head=table.createTHead().insertRow();
  for(const name of ['排名','主动 ETF','规模（亿元）','估算股票市值（亿元）','可估算持股','数量未知','份额（亿份）','单位净值']){
    const th=document.createElement('th');
    th.textContent=name;
    head.append(th);
  }
  const body=table.createTBody();
  entries.forEach(([code,fund],i)=>{
    const tr=body.insertRow(), button=document.createElement('button');
    tr.insertCell().textContent=String(i+1).padStart(2,'0');
    button.textContent=fund.name;
    button.setAttribute('aria-haspopup','dialog');
    const id=document.createElement('small');
    id.textContent=code;
    button.append(id);
    tr.insertCell().append(button);
    const {rows,total}=fundPortfolio(code);
    const assets=tr.insertCell();
    assets.textContent=number(fund.assets,1e8);
    assets.className='etf-metric';
    assets.style.setProperty('--width',100*fund.assets/(entries[0][1].assets||1)+'%');
    for(const value of [number(total,1e8),fund.shares==null?'—':rows.length,fund.unknown.length,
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
  if(mode===3) return renderFunds(query);
  let rows=data.rows;
  if(gain) rows=rows.filter(r=>r.delta>0).sort((a,b)=>b.delta-a.delta);
  else if(mode===0) rows=rows.filter(r=>r.value!=null);
  else rows=rows.filter(r=>[r.name,r.code,...(r.industry_path||[])].join(' ').toUpperCase().includes(query));
  const waiting=!data.paired;
  const hint=el('hint');
  hint.textContent=gain && waiting?'暂无相邻交易日清单与份额均齐备的基金。':
    !rows.length?(query?'没有匹配的股票，请更换关键词。':gain?'暂无可比净增持。':'尚无可排名数据，请检查份额和行情覆盖。'):
    (mode===2?'共 '+rows.length+' 只':gain?'按净增股数排序':'按估算市值排序')+' · 点击股票查看基金明细 · * 部分数量未知'+
    (waiting?' · 相邻日数据不足，持股变化暂缺':' · 变化仅汇总两日均有正股数的 ETF');
  table.replaceChildren();
  const start=mode===2?(page-1)*pageSize:0;
  pagers.forEach(update=>update(rows.length,start));
  if(!rows.length) return;
  const head=table.createTHead().insertRow();
  const columns=['排名','股票','市值（亿元）','持股（万股）','净变化（万股）','变化率','当日涨跌','可比 / 持有','申万二级'];
  for(const label of columns){
    const th=document.createElement('th'); th.textContent=label; head.append(th);
  }
  const body=table.createTBody();
  rows.slice(start,mode===2?start+pageSize:10).forEach((r,i)=>{
    const tr=body.insertRow(), btn=document.createElement('button');
    tr.insertCell().textContent=String(start+i+1).padStart(2,'0');
    btn.textContent=r.name+(r.partial?' *':'');
    const code=document.createElement('small'); code.textContent=r.code;
    btn.append(code);
    btn.setAttribute('aria-expanded','false');
    tr.insertCell().append(btn);
    const value=tr.insertCell();
    value.textContent=number(r.value,1e8);
    tr.insertCell().textContent=number(r.quantity,1e4);
    const delta=tr.insertCell();
    delta.textContent=signed(r.delta,1e4);
    delta.className=r.delta>0?'etf-up':r.delta<0?'etf-down':'';
    const metric=gain?delta:value;
    metric.classList.add('etf-metric');
    metric.style.setProperty('--width',100*(gain?r.delta/rows[0].delta:r.value/(rows[0].value||1))+'%');
    for(const [index,x] of [r.rate,r.change].entries()){
      const cell=tr.insertCell();
      cell.textContent=index===1 && x==null?'':percent(x);
      cell.className=x>0?'etf-up':x<0?'etf-down':'';
    }
    tr.insertCell().textContent=Object.keys(r.changes).length+' / '+r.funds.length;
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
