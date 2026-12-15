(() => {
  'use strict';
  const el = id => document.getElementById('ca-' + id);
  const root = document.getElementById('companies');
  const privateMode = () => document.documentElement.hasAttribute('data-hide-amounts');
  const fixed = () => el('mode').value === 'fixed';
  const choice = id => el(id).querySelector('[aria-pressed=true]').value;
  const annual = () => choice('period') === 'year';
  const partial = p => annual() && !p.date.endsWith('-12-31');
  const shortPeriod = () => ['quarter', 'ytd'].includes(choice('period'));
  const fmt = (n, digits = 2, suffix = '') => n == null ? '—' :
    n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits }) + suffix;
  const wan = n => n == null ? '—' : fmt(n / 10000, 2, ' 万');
  const pct = n => fmt(n, 2, '%');
  const share = (n, d) => n != null && d > 0 ? pct(n / d * 100) : '—';
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const note = text => node('p', text, 'muted');
  const action = (text, run) => {
    const b = node('button', text);
    b.type = 'button';
    b.onclick = run;
    return b;
  };
  const group = title => {
    const box = node('details');
    box.append(node('summary', title));
    return box;
  };
  function table(headers, rows) {
    const box = node('div', null, 'ca-scroll');
    const t = node('table');
    const header = t.createTHead().insertRow();
    headers.forEach(k => header.append(node('th', k)));
    const body = t.createTBody();
    for (const cells of rows) {
      const tr = body.insertRow();
      for (const item of cells) tr.insertCell().append(item);
    }
    box.append(t);
    return box;
  }
  function cards(entries) {
    const strip = node('dl', null, 'balance-strip ca-strip');
    for (const [name, value] of entries) {
      const box = node('div');
      box.append(node('dt', name), node('dd', value));
      strip.append(box);
    }
    return strip;
  }

  let basis = {}, codes = [], data, periods, revision = 0;
  const chosen = () => data.companies.filter(c => !codes.length || codes.includes(c.code));
  function label(p) {
    const year = p.date.slice(0,4);
    const month = Number(p.date.slice(5,7));
    if (partial(p)) return year + ' 年 1–' + month + ' 月';
    if (annual()) return year + ' 年';
    if (choice('period') === 'ytd') return year + ' 年 1–' + month + ' 月';
    return year + ' Q' + month/3 + (p.ttm ? ' TTM' : '');
  }
  function clearPlots() {
    for (const plot of root.querySelectorAll('.js-plotly-plot')) window.Plotly.purge(plot);
    el('charts').replaceChildren();
    el('capital').replaceChildren();
  }
  function filter(list) {
    codes = list.length === data.companies.length ? [] : list;
    load();
  }
  function scope() {
    const list = el('scope');
    const select = el('account');
    const account = basis.account || '';
    select.replaceChildren(new Option('全部账户', ''), ...Object.entries(data.accounts).map(([id,name]) => new Option(name,id)));
    select.value = account;
    if (!account && data.brokers.length === 1) {
      select.value = Object.keys(data.accounts).find(k => data.accounts[k] === data.brokers[0]) || '';
    }
    const menu = group('公司筛选 · ' + chosen().length + ' / ' + data.companies.length);
    const items = node('div', null, 'ca-options');
    const apply = action('应用筛选', () => filter([...items.querySelectorAll(':checked')].map(x => x.value)));
    for (const c of data.companies) {
      const box = node('input');
      box.type = 'checkbox';
      box.value = c.code;
      box.checked = !codes.length || codes.includes(c.code);
      box.onchange = () => { apply.disabled = !items.querySelector(':checked'); };
      const l = node('label');
      l.append(box, c.name + (c.qty ? '' : ' · 已清仓'));
      items.append(l);
    }
    menu.append(items, apply);
    list.replaceChildren(menu, action('恢复全部', () => filter([])));
    const top = chosen()[0];
    if (chosen().length > 1) list.append(action('剔除' + top.name, () => filter(chosen().slice(1).map(c => c.code))));
    list.append(note('仅个股 · 同公司 A/H 合并 · 人民币'));
    el('basis').textContent = data.brokers.join('、') + '　持仓 ' + data.day + '　行情 ' + (data.quote || '缺失');
  }

  function overview() {
    const items = chosen().filter(c => c.qty);
    const total = k => items.some(c => c[k] == null) ? null : items.reduce((sum,c) => sum + c[k], 0);
    const detail = group('持仓与成本来源 · ' + items.length + ' 家在持');
    detail.append(table(['公司','证券','账户','持股','持仓成本（元）','依据','总股本日期','公司总股本'],
      items.flatMap(c => c.parts.map(p => [c.name, p.code, p.broker, fmt(p.qty,0), fmt(p.cost), p.basis,
        c.shareDate || '—', fmt(c.capital,0)]))));
    const warnings = group('数据覆盖与计算口径');
    warnings.append(...data.warnings.map(note), ...chosen().flatMap(c => c.errors.map(note)),
      note('动态视图仅汇总当期有账本覆盖的账户。日终股数按自然日加权，股本取同季末近似，红股入账按前后季末拆段。实际股数对应的经营业绩是估算值。'),
      note('固定回溯用基准日股数与最近可得总股本，可能包含上市前业绩，未校正重组。归属期分红仅统计已实施的税前方案。缺失数据留空，横线表示缺资料或指标不适用。'),
      note('净投入覆盖账户全部证券及现金。实收股息按入账日，补税另列。无法换算人民币的港股市值留空。'));
    const extras = node('div', null, 'ca-extras');
    extras.append(detail,warnings);
    el('current').replaceChildren(cards([['基准日个股市值',fmt(total('market'))],['在持成本',fmt(total('cost'))],
      ['账户累计净转入',fmt(data.funds?.balance)],['本季净转入',fmt(data.funds?.transfer)]]),extras);
    if (data.activity.length) {
      const pending = group('最新财报期之后的股数与分红变动 · 暂未计入经营趋势');
      pending.append(table(['账户','公司','日期','事件','股数','收付（元）'],data.activity.flatMap(a =>
        a.trades.map(t => [a.broker,a.name+' '+a.code,t[0],t[1],fmt(t[2],0),fmt(t[3])]))));
      extras.append(pending);
    }
  }

  const colors = ['#54d1c4','#87b6ff','#bca1fa','#f6b970','#ee91a7','#97cf83'];
  const light = new Map(colors.map((c,i) => [c,['#087b78','#3265a7','#7652af','#a86217','#ab4267','#447e32'][i]]));
  function chart(parent, name, key, color, selected, unit = '万元') {
    const card = node('article');
    const accent = colors[color];
    card.style.setProperty('--series', 'light-dark(' + light.get(accent) + ',' + accent + ')');
    const head = node('div', null, 'ca-heading');
    const value = v => v == null ? null : unit === '万元' ? v / 10000 : v;
    head.append(node('h3',name),node('b',fmt(value(selected.total[key]),2,' ' + unit)));
    const plot = node('div', null, 'ca-plot');
    plot.classList.toggle('ca-with-partial', partial(periods.at(-1)));
    card.append(head,plot);
    parent.append(card);
    const x = periods.map(p => annual() ? label(p).replace(' 年 ', '<br>').replace(' 年','') : label(p));
    const selectedTick = x[periods.indexOf(selected)].replace('<br>', '');
    const traces = [];
    function series(title, values, i, line = false) {
      const c = colors[i%colors.length];
      traces.push({name:title, type:line ? 'scatter' : 'bar', x, y:values.map(value),
        ...(line ? {mode:'lines+markers',line:{color:c,width:2}} : { marker:{color:c,
          line:{color:c,width:periods.map(p => partial(p) ? 2 : 0)},
          opacity:periods.map(p => p === selected ? 1 : .5)} }),
        hovertemplate:'%{fullData.name}：%{y:,.2f} ' + unit + '<extra></extra>'});
    }
    if (key === 'profit' && el('stack').checked) {
      chosen().forEach((c,i) => {
        const values = periods.map(p => p.rows.find(r => r.code === c.code)?.profit);
        if (values.some(v => v != null && v !== 0)) series(c.name,values,i);
      });
    } else series(name, periods.map(p => p.total[key]), color);
    if (key === 'profit' && el('compare').checked && el('mode').value === 'current') {
      series('固定比例', periods.map(p => p.total.fixedProfit), 3, true);
    }
    if (!traces.some(t => t.y.some(v => v != null))) {
      plot.append(note('暂无适用数据'));
      return;
    }
    const simple = traces.length === 1 && !(key === 'profit' && el('stack').checked);
    const labelled = simple && periods.length <= Math.min(12, Math.floor(plot.clientWidth / 45));
    if (labelled) {
      Object.assign(traces[0], {
        texttemplate:'%{y:,.2f}', textposition:'outside', cliponaxis:false,
        textangle:0, textfont:{size:13}, constraintext:'none'
      });
    }
    const layout = {height:230,margin:{l:labelled?12:55,r:12,t:30,b:42},paper_bgcolor:'transparent',
      plot_bgcolor:'transparent',font:{color:'#a3b6c1',size:12},hovermode:'x unified',barmode:'relative',
      showlegend:traces.length > 1,legend:{orientation:'h',y:-.25},bargap:.54,barcornerradius:3,
      xaxis:{type:'category',categoryorder:'array',categoryarray:x,automargin:true,ticklabelstandoff:10,
        ...(periods.length <= 12 ? {tickmode:'array',tickvals:x}: {})},
      yaxis:{gridcolor:'#304049',zerolinecolor:'#304049',nticks:5,showticklabels:!labelled,
        ticksuffix:unit === '%' ? '%' : '',automargin:true}};
    ResearchTheme.plot(plot,traces,layout,{displayModeBar:false,responsive:true},light).then(() => {
      if (!plot.isConnected || !plot.on) return;
      function highlightTick() {
        for (const tick of plot.querySelectorAll('.xtick text')) {
          tick.classList.toggle('ca-selected', tick.textContent === selectedTick);
        }
      }
      highlightTick();
      plot.on('plotly_afterplot',highlightTick);
      plot.on('plotly_click', e => {
        el('date').value = label(periods[e.points[0].pointNumber]);
        render();
      });
    });
  }

  function contributions(p) {
    const box = el('contributions');
    const rows = [...p.rows].sort((a,b) => (b.profit ?? -Infinity)-(a.profit ?? -Infinity));
    box.replaceChildren(node('h3', label(p) + ' · 公司贡献（元）'),
      table(['公司',fixed() ? '基准日市值' : '期末市值','市值占比','营收','归母利润','利润占比','同比增减','归母净资产','经营现金流',fixed() ? '基准日成本' : '期末持仓成本','单独查看'],
        rows.map(r => [r.name, fmt(r.market),share(r.market,p.total.market),
          fmt(r.sales),fmt(r.profit),share(r.profit,p.total.profit),fmt(r.delta),fmt(r.equity),fmt(r.cash),
          fixed() ? fmt(r.cost) : fmt(r.endCost) + (r.endCost != null && r.quarters.at(-1).costParts.some(v=>v.basis==='流水估算') ? ' *' : ''),
          action('只看这家', () => filter([r.code]))])));
    if (!rows.length) box.append(note('该期所选公司没有可展示的持仓贡献'));
    if (!fixed() && rows.some(r=>r.quarters.at(-1).costParts.some(v=>v.basis==='流水估算'))) {
      box.append(note('* 缺少同日券商成本，按本轮买入支出减卖出收入、减分红、加补税估算。未记录费用未计入，分户明细见下方「股数与流水核对」。'));
    }
    if (p.closed?.length) {
      const sum = key => p.closed.some(r => r[key] == null) ? null : p.closed.reduce((v,r) => v+r[key],0);
      const signed = n => (n > 0 ? '+' : '') + fmt(n);
      const change = sum('delta');
      const detail = group('已清仓公司同比影响（' + p.closed.length + ' 家，' +
        (change == null ? '数据不完整' : '合计 ' + signed(change) + ' 元') + '）');
      detail.append(table(['公司','清仓日期','上年同期利润（元）','当期利润（元）','同比影响（元）'],[
        ...p.closed.map(r => [r.name,r.date || '—',fmt(r.prior),fmt(r.profit),signed(r.delta)]),
        ['合计','',fmt(sum('prior')),fmt(sum('profit')),signed(change)]
      ]));
      box.append(detail);
    }
    for (const [k,title] of [['profit','归母利润'],['equity','归母净资产'],['sales','营收'],['cash','经营现金流']]) {
      const missing = rows.filter(r => r[k] == null);
      if (missing.length) {
        const valid = rows.filter(r => r[k] != null);
        box.append(note(title + '覆盖 ' + valid.length + '/' + rows.length + '，已覆盖小计 ' +
          (valid.length ? wan(valid.reduce((v,r) => v+r[k],0)) : '—') + '。缺少 ' + missing.map(r => r.name).join('、')));
      }
    }
  }

  function investment(p) {
    const t = p.total;
    const box = el('investment');
    box.replaceChildren(node('h3','成本与估值 · ' + label(p)),
      cards([[fixed()?'基准日在持成本':'期均占用成本',fmt(t.cost)],['每万元成本利润',fmt(t.per10k,2,' 元')],
        ['成本盈利收益率',pct(t.earnCost)],['市值盈利收益率',pct(t.earnMarket)],
        ['成本股息率',pct(t.yieldCost)],['市值股息率',pct(t.yieldMarket)],['自由现金流收益率',pct(t.fcfYield)],
        ['PE / PB',fmt(t.pe) + ' / ' + fmt(t.pb)]]),
      note(fixed() ? '按基准日市值和成本比较历史经营成果。回溯年份不代表实际持有。' :
        '期均成本按买入支出、卖出比例结转后逐日加权，与券商摊薄成本可能不同。期间指标未年化，市值取期末。'),
      node('h3','仓位与本金变化 · ' + label(p)),
      cards([['账户转入',fmt(t.incoming)],['账户转出',fmt(t.outgoing)],['净新增本金',fmt(t.transfer)],
        ['所选个股净买入',fmt(t.net)]]),
      note('转账按账户统计，不随个股筛选改变。资金用途无法逐笔区分，换股买入不等同于新增本金。'));
    if (!fixed()) {
      box.append(cards([['企业业绩影响',fmt(t.operating)],['权益变化影响',fmt(t.position)],
        ['成本规模影响',fmt(t.size)],['单位成本盈利影响',fmt(t.efficiency)]]),
        note('单位为元。前两项与后两项分别解释同一笔利润同比变化，不能相加。权益变化含交易和股本变化。'));
    }
    const area = el('capital');
    chart(area,'账户累计净转入','balance',1,p);
    chart(area,'账户净新增本金','transfer',0,p);
    if (!fixed()) {
      chart(area,'期均占用成本','cost',2,p);
      chart(area,'每万元成本利润','per10k',3,p,'元');
    }
  }

  function ledger(p) {
    const box = el('ledger');
    const rows = [...p.rows, ...(p.cashOnly || [])];
    box.replaceChildren(node('h3','股数与流水核对'));
    if (fixed()) box.append(note('下列为实际账本，未用于固定比例回溯。'));
    box.append(table(['公司','期初股数','买入及配股','卖出','红股','期末股数','净买入（元）','股息入账','补税'],
      rows.map(r => [r.name,...[r.open,r.bought,r.sold,r.credit,r.quarters.at(-1).qty].map(v=>fmt(v,0)),
        fmt(r.net),fmt(r.paid),fmt(r.tax)])));
    for (const r of rows) {
      const info = group(r.name + ' · ' + r.code + '　季度计算及来源');
      for (const q of r.quarters) {
        info.append(node('h4',q.date + ' · 归母利润 ' + fmt(q.underlying) + ' 元'),
          note('总股本 ' + fmt(q.capital,0) + ' 股（' + (q.shareDate || '缺失') + '）　实际平均持股比例 ' +
            fmt(q.weight == null ? null : q.weight*100,7,'%') + '　实际折算利润 ' + fmt(q.profit) + ' 元'),
          note(Object.entries(q.sources).map(([key,v]) => ({profit:'利润',sales:'营收',equity:'净资产',cash:'经营现金流',capex:'资本开支'})[key] + ' ' + v).join(' · ')));
        for (const part of q.costParts) info.append(note(part.broker+' '+part.code+' · 期末持仓成本 '+fmt(part.value)+' 元 · '+part.basis));
        if (q.hkDays.length) info.append(note('港股收盘价日期 '+q.hkDays.join('、')));
        for (const s of q.segments) info.append(note(s.account+' '+s.code+'　'+s.spans.map(([date,days,qty]) =>
          date+' 起 '+days+' 天 × '+fmt(qty,0)+' 股').join('，')));
        if (q.trades.length) info.append(table(['日期','事件','数量','收付（元）'],q.trades.map(t =>
          [t[0],t[1],fmt(t[2],0),fmt(t[3])])));
      }
      box.append(info);
    }
  }

  function render() {
    if (privateMode() || !periods?.length || root.hidden) return;
    clearPlots();
    const p = periods.find(item => label(item) === el('date').value) || periods.at(-1);
    const t = p.total;
    const base = data.periods.find(b => b.date === String(Number(p.date.slice(0,4))-5)+p.date.slice(4));
    const cagr = t.profit > 0 && base?.total.profit > 0 && (fixed() || String(base.scope)===String(p.scope)) &&
      data.periods.filter(b=>b.date>=base.date && b.date<=p.date && b.total.profit != null).length === (annual()?6:21)
      ? ((t.profit/base.total.profit)**.2-1)*100 : null;
    el('summary').replaceChildren(node('h3',label(p)+' · '+ (fixed()?'模拟回溯':(p.scope.join('、') || '暂无覆盖')+' 小计')),
      cards([['归母净利润',fmt(t.profit)],['营业总收入',fmt(t.sales)],['归母净资产',fmt(t.equity)],
        [fixed()?'归属期税前分红':'股息入账',fmt(fixed()?t.distribution:t.paid)]]),
      note('利润同比 '+pct(t.growth)+'　五年复合增长 '+pct(cagr)+'　·　点击柱形切换明细'+
        (partial(periods.at(-1)) ? '　·　虚线柱为当年已披露数据，未年化' : '')+
        (p.excluded.length ? '　·　当期账户未覆盖 '+p.excluded.join('、') : '')));
    const area = el('charts');
    chart(area,'归母净利润','profit',0,p);
    chart(area,'营业总收入','sales',1,p);
    if (!shortPeriod()) chart(area,'估算 ROE','roe',2,p,'%');
    chart(area,'归母净资产','equity',3,p);
    if (shortPeriod() || el('more').checked) chart(area,'经营现金流净额','cash',4,p);
    if (el('more').checked) {
      chart(area,'自由现金流','fcf',5,p);
      chart(area,fixed()?'归属期税前分红':'股息入账',fixed()?'distribution':'paid',0,p);
      if (fixed()) chart(area,'分红率','payout',1,p,'%');
    }
    contributions(p);
    investment(p);
    ledger(p);
  }

  function range() {
    const years = Number(choice('range'));
    const extra = data.periods.length && partial(data.periods.at(-1)) ? 1 : 0;
    periods = years ? data.periods.slice(-(years * (annual() ? 1 : 4) + extra)) : data.periods;
    el('date-label').textContent = annual() ? '查看年度' : '查看报告期';
    const old = el('date').value;
    el('date').replaceChildren(...[...periods].reverse().map(p=>new Option(label(p),label(p))));
    el('date').disabled = !periods.length;
    if (!periods.length) return;
    el('date').value = periods.some(p=>label(p)===old) ? old : label(periods.at(-1));
    render();
  }

  async function load() {
    const request = ++revision;
    clearPlots();
    el('content').hidden = true;
    periods = null;
    if (root.hidden) return;
    if (privateMode()) {
      el('scope').replaceChildren();
      el('status').textContent = '已隐藏金额。显示金额后可查看公司经营图表与明细。';
      return;
    }
    el('compare').disabled = el('mode').value !== 'current';
    el('status').textContent = '正在读取本地持仓与财报…';
    const query = new URLSearchParams({...basis,mode:el('mode').value,period:choice('period')});
    if (codes.length) query.set('codes',codes.join(','));
    try {
      const [res] = await Promise.all([fetch('/api/portfolio/company-analysis?'+query),window.loadPortfolioPlotly()]);
      const result = await res.json();
      if (request !== revision || privateMode() || root.hidden) return;
      if (!res.ok) throw new Error(result.error || '读取失败');
      data = result;
      scope();
      overview();
      el('content').hidden = false;
      el('status').textContent = (fixed() ? '按基准日持股比例回溯，非历史真实仓位。' :
        '按季度内实际持股天数估算 · 股本按季末近似。') + data.warnings.join('。');
      for (const id of ['summary','contributions','investment','ledger']) el(id).replaceChildren();
      range();
      if (!periods.length) el('summary').replaceChildren(note('暂无匹配的完整报告期，可切换周期、固定比例回溯或更换账户。'));
    } catch (error) {
      if (request === revision) el('status').textContent = error.message;
    }
  }
  el('mode').onchange = () => { codes = []; el('date').value = ''; load(); };
  el('account').onchange = () => {
    basis = el('account').value ? {account:el('account').value} : {};
    codes = [];
    load();
  };
  for (const id of ['date','more','compare','stack']) el(id).onchange = render;
  for (const id of ['period','range']) {
    el(id).onclick = event => {
      const button = event.target.closest('button');
      if (!button || button.value === choice(id)) return;
      for (const item of el(id).children) item.setAttribute('aria-pressed', String(item === button));
      if (id === 'period') load();
      else range();
    };
  }
  el('refresh').onclick = load;
  document.addEventListener('portfolio:company-basis', event => { basis = event.detail; codes = []; load(); });
  document.addEventListener('portfolio:company-tab', load);
  for (const event of ['portfolio:amount-privacy','portfolio:ledger-changed','portfolio:performance-changed']) {
    document.addEventListener(event,load);
  }
})();
