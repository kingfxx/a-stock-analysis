(()=>{
'use strict';
const el=id=>document.getElementById('etf-'+id);
const date=el('date'), search=el('search'), table=el('table');
const tabs=document.querySelectorAll('.ix-tabs button'), modes=el('modes').children;
const number=(x,unit=1)=>x==null?'—':(x/unit).toFixed(2);
const signed=(x,unit=1)=>x==null?'—':(x>0?'+':'')+number(x,unit);
const percent=x=>x==null?'—':signed(x)+'%';
let data, mode=0, limit=50;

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
  date.disabled=true;
  el('data').hidden=true;
  el('status').textContent='正在读取本地清单…';
  try{
    const response=await fetch('/api/indices/active-etfs?date='+encodeURIComponent(day));
    const d=await response.json();
    if(!response.ok) throw Error(d.error);
    if(!d.dates.length){
      el('status').textContent='暂无本地清单，请在后台维护的采集管理中查看进度。';
      return;
    }
    data=d;
    date.replaceChildren(...d.dates.map(x=>new Option(x,x,false,x===d.day)));
    el('status').textContent='盘前估算　·　份额与收盘价 '+d.reference+'　·　涨跌幅 '+d.day;
    const total=d.rows.reduce((sum,r)=>sum+(r.value??0),0);
    el('summary').replaceChildren();
    for(const [label,value] of [
      ['已估算市值（亿元）',d.rows.some(r=>r.value!=null)?number(total,1e8):'—'],
      ['可估算股票',d.rows.length+' 只'],['清单',d.pcf+'/'+d.count],
      ['份额',d.shares+'/'+d.count],['前收盘价',d.priced+'/'+d.securities],
      ['相邻日可比 ETF',d.paired+'/'+d.count]]){
      const item=document.createElement('div'), strong=document.createElement('strong');
      strong.textContent=value;
      item.append(label,strong);
      el('summary').append(item);
    }
    el('data').hidden=false;
    render();
  }catch(error){el('status').textContent='读取失败，请切换标签重试。'+error.message;}
  finally{date.disabled=false;}
}
date.onchange=()=>load(date.value);
Array.from(modes).forEach((button,i)=>button.onclick=()=>{
  mode=i; search.value=''; limit=50; render();
});
search.oninput=()=>{mode=2; limit=50; render();};
el('more').onclick=()=>{limit+=50; render();};

function render(){
  Array.from(modes).forEach((btn,i)=>btn.setAttribute('aria-pressed',i===mode));
  const gain=mode===1, query=search.value.trim().toUpperCase();
  let rows=data.rows;
  if(gain) rows=rows.filter(r=>r.delta>0).sort((a,b)=>b.delta-a.delta);
  else if(mode===0) rows=rows.filter(r=>r.value!=null);
  else rows=rows.filter(r=>[r.name,r.code,r.industry].join(' ').toUpperCase().includes(query));
  const waiting=data.paired<data.count;
  const hint=el('hint');
  hint.textContent=gain && waiting?'等待相邻交易日的完整清单与份额，可比 ETF 齐备后按净增股数排名。':
    !rows.length?(query?'没有匹配的股票，请更换关键词。':gain?'暂无可确认的增持。':'尚无可排名数据，请检查份额和行情覆盖。'):
    (mode===2?'共 '+rows.length+' 只':gain?'按净增股数排序':'按估算市值排序')+' · 点击股票查看基金明细 · * 部分数量未知'+
    (waiting?' · 相邻日数据不足，持股变化暂缺':'');
  table.replaceChildren();
  el('more').hidden=mode!==2||limit>=rows.length;
  if(!rows.length) return;
  const head=table.createTHead().insertRow();
  const columns=['排名','股票',gain?'净增（万股）':'市值（亿元）','持股（万股）','股数变化','当日涨跌','持有 ETF','行业'];
  for(const label of columns){
    const th=document.createElement('th'); th.textContent=label; head.append(th);
  }
  const body=table.createTBody();
  rows.slice(0,mode===2?limit:10).forEach((r,i)=>{
    const tr=body.insertRow(), btn=document.createElement('button');
    tr.insertCell().textContent=String(i+1).padStart(2,'0');
    btn.textContent=r.name+(r.partial?' *':'');
    const code=document.createElement('small'); code.textContent=r.code;
    btn.append(code);
    btn.setAttribute('aria-expanded','false');
    tr.insertCell().append(btn);
    const metric=tr.insertCell();
    metric.textContent=gain?signed(r.delta,1e4):number(r.value,1e8);
    metric.style.setProperty('--width',100*(gain?r.delta/rows[0].delta:r.value/(rows[0].value||1))+'%');
    tr.insertCell().textContent=number(r.quantity,1e4);
    for(const x of [r.rate,r.change]){
      const cell=tr.insertCell();
      cell.textContent=percent(x);
      cell.className=x>0?'etf-up':x<0?'etf-down':'';
    }
    if(r.rate==null && r.delta>0) tr.cells[4].textContent='新进';
    tr.insertCell().textContent=r.funds.length;
    tr.insertCell().textContent=r.industry||'—';
    const detail=body.insertRow(); detail.hidden=true;
    const cell=detail.insertCell(); cell.colSpan=columns.length;
    if(r.delta!=null) cell.append('净变化 '+signed(r.delta,1e4)+' 万股　申赎影响 '+signed(r.flow,1e4)+' 万股　配置影响 '+signed(r.allocation,1e4)+' 万股',document.createElement('br'));
    for(const [fund,q] of r.funds){
      const item=document.createElement('span');
      item.textContent=fund+'　'+number(q,1e4)+' 万股';
      cell.append(item);
    }
    tr.onclick=()=>{
      detail.hidden=!detail.hidden;
      btn.setAttribute('aria-expanded',!detail.hidden);
    };
  });
}
})();
