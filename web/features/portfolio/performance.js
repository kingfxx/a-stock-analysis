(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const formatter = new Intl.NumberFormat('zh-CN', {
    signDisplay: 'exceptZero', minimumFractionDigits: 2, maximumFractionDigits: 2
  });
  const wholeYuanFormatter = new Intl.NumberFormat('zh-CN', {
    signDisplay: 'exceptZero', maximumFractionDigits: 0
  });
  const amount = (value, format) => window.PortfolioPrivacy.amount(value, format);
  const amountsHidden = () => window.PortfolioPrivacy.amountsHidden();
  const wholeYuan = (value) => amount(value, (entry) => `${wholeYuanFormatter.format(entry)} 元`);
  const money = (value) => amount(value, (entry) => entry == null ? '—' : `${formatter.format(Number(entry))} 元`);
  const balance = (value) => money(value).replace(/^\+/, '');
  const rate = (value) => `${formatter.format(Number(value) * 100)}%`;
  const dietzLabel = '单利（修正迪茨）';
  let data;
  let payload;
  const securityInputs = () => [...$('performance-security-scope').querySelectorAll('input')];
  let preferredTypes = new Set(['stocks', 'etfs', 'hong_kong']);
  const selectionKey = 'portfolio:last-performance-selection';
  let lastAccount = 'combined';
  try {
    const selection = JSON.parse(sessionStorage.getItem(selectionKey));
    if (typeof selection?.account === 'string' && selection.account && Array.isArray(selection.types)) {
      lastAccount = selection.account;
      const availableTypes = preferredTypes;
      preferredTypes = new Set(selection.types.filter((type) => availableTypes.has(type)));
    }
  } catch {
    // The page works when session storage is unavailable.
  }
  let byDate;
  let calendarMonths;
  let calendarYears;
  let previousMetrics;
  let displayedBounds;
  let selectedMonth;
  let pickerYearIndex;
  let activeSelection;
  let pendingSelection;
  let loadRevision = 0;
  let plotlyPromise;
  let chartRequest = 0;
  let benchmarkOverlay = true;
  const benchmarkSelector = $('performance-benchmark');
  const benchmarkComparison = $('performance-benchmark-comparison');
  const drawdownCard = $('performance-drawdown-card');
  const drawdownHighlight = () => drawdownCard.matches(':hover, :focus-visible') ? 1 : 0;

  function element(tag, text = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  const benchmarkButtons = [...benchmarkSelector.options].map(({ value, text }) => {
    const item = element('li');
    const button = element('button');
    button.type = 'button';
    button.value = value;
    button.setAttribute('aria-controls', 'performance-chart');
    item.append(button);
    benchmarkComparison.append(item);
    return { button, name: text };
  });

  function carriedCloses(record) {
    return (record.estimated_closes || []).map(({code, date, price_date}) =>
      `${code} 在 ${date} 沿用 ${price_date} 收盘价`).join('、');
  }

  function showDay(record) {
    const detail = $('calendar-day-detail');
    if (record.pnl == null) {
      detail.textContent = `${record.date} · 缺少数据 · ${record.issues.join('、')}`;
      return;
    }
    const daily = calendarRate(record.date, record.date);
    const dailyRate = daily == null ? ' · 账户收益率待核对' : ` · 当日账户收益率 ${rate(daily)}`;
    const estimated = Number(record.estimated_dividend) ? ` · 其中 ETF 公告估算 ${money(record.estimated_dividend)}` : '';
    const carried = carriedCloses(record);
    const marketMarks = (record.carried_markets || []).map(({market, valuation_date}) =>
      `${market}市值沿用 ${valuation_date}`).join('、');
    const remarks = [carried, marketMarks].filter(Boolean);
    detail.textContent = `${record.date} · 估算盈亏 ${money(record.pnl)}${dailyRate} · 买卖 ${record.trades} 笔 · 股息及补税 ${money(record.dividend_net)}${estimated}${remarks.length ? ` · ${remarks.join(' · ')}` : ''}`;
  }

  function summarize(rows) {
    let amount = 0;
    let covered = 0;
    const points = rows.map((row) => {
      if (row.pnl != null) {
        amount += Number(row.pnl);
        covered++;
      }
      return { date: row.date, amount: row.pnl == null ? null : amount };
    });
    return { amount: covered ? amount : null, points, covered };
  }

  const compoundReturn = () => $('performance-return-mode').value === 'compound';
  const returnLabel = () => compoundReturn() ? '复利（XIRR 年化）' : dietzLabel;
  const returnReport = () => payload.returns;
  const accountRates = (start, endpoints, compound, annualize = true) => {
    const source = returnReport();
    return source ? window.PortfolioReturns.periodReturns(source, start, endpoints, compound, annualize) : new Map();
  };
  const calendarRate = (start, end) => accountRates(start, [end], false).get(end);

  function calendarPeriodRate(records) {
    if (!records.length) return null;
    const end = records.at(-1).date;
    return calendarRate(records[0].date, end);
  }

  function calendarMetric() {
    return $('calendar-metric').querySelector('[aria-pressed="true"]').value;
  }

  function selectCalendarOption(group, value) {
    for (const button of $(group).querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.value === value));
    }
    if (data) renderCalendar();
  }

  function calendarText(value) {
    if (value == null) return '缺数据';
    return calendarMetric() === 'rate' ? rate(value) : amount(value, (entry) => formatter.format(entry));
  }

  function calendarClass(value) {
    return value > 0 ? 'calendar-gain' : value < 0 ? 'calendar-loss' : 'calendar-flat';
  }

  function calendarCell(month, day) {
    const date = `${month}-${String(day).padStart(2, '0')}`;
    const record = byDate.get(date);
    const cell = element('td');
    const number = element('span', String(day));
    number.className = 'calendar-day-number';
    if (!record) {
      const status = date < data.start || date > data.as_of ? '未覆盖' : '休市';
      cell.className = 'calendar-no-result';
      cell.append(number, element('small', status));
      return cell;
    }
    const button = element('button');
    button.type = 'button';
    const useRate = calendarMetric() === 'rate';
    const value = useRate ? calendarRate(date, date) : record.pnl;
    const label = calendarText(value);
    const carried = value == null ? '' : carriedCloses(record);
    button.append(number, element('small', carried ? `≈ ${label}` : label));
    button.setAttribute('aria-label', `${date} ${label}${value == null || useRate ? '' : ' 元'}${carried ? '（含沿用收盘价）' : ''}`);
    button.title = value == null ? (record.issues.join('、') || '没有可计算的收益率') : `${date} · ${label}${carried ? ` · ${carried}` : ''}`;
    cell.className = calendarClass(value);
    button.addEventListener('click', () => {
      $('calendar-body').querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
      button.setAttribute('aria-pressed', 'true');
      showDay(record);
    });
    button.setAttribute('aria-pressed', 'false');
    cell.append(button);
    return cell;
  }

  function renderCalendar() {
    const yearly = $('calendar-view').querySelector('[aria-pressed="true"]').value === 'year';
    $('calendar-year-control').hidden = !yearly;
    $('calendar-month-controls').hidden = $('calendar-month-grid').hidden = yearly;
    $('calendar-year-grid').hidden = !yearly;
    renderSecurityBreakdown();
    if (yearly) {
      renderYearCalendar();
      return;
    }
    const month = selectedMonth;
    const monthIndex = calendarMonths.indexOf(month);
    const [year, numericMonth] = month.split('-').map(Number);
    const monthRecords = data.records.filter((row) => row.date.startsWith(month));
    setCalendarSummary(monthRecords);
    const monthButton = $('calendar-month');
    monthButton.textContent = month;
    monthButton.setAttribute('aria-label', `选择月份，当前 ${year} 年 ${numericMonth} 月`);
    $('calendar-prev').disabled = monthIndex === 0;
    $('calendar-next').disabled = monthIndex === calendarMonths.length - 1;
    $('calendar-day-detail').textContent = '选择日期查看盈亏明细。';
    const length = new Date(Date.UTC(year, numericMonth, 0)).getUTCDate();
    const offset = new Date(Date.UTC(year, numericMonth - 1, 1)).getUTCDay();
    const rows = [];
    for (let week = 0; week < Math.ceil((offset + length) / 7); week++) {
      const row = element('tr');
      for (let weekday = 0; weekday < 7; weekday++) {
        const day = week * 7 + weekday + 1 - offset;
        row.append(day >= 1 && day <= length ? calendarCell(month, day) : element('td'));
      }
      rows.push(row);
    }
    $('calendar-body').replaceChildren(...rows);
  }

  function renderMonthPicker() {
    const year = calendarYears[pickerYearIndex];
    $('calendar-picker-year').textContent = `${year} 年`;
    $('calendar-picker-prev').disabled = pickerYearIndex === 0;
    $('calendar-picker-next').disabled = pickerYearIndex === calendarYears.length - 1;
    const buttons = [];
    for (let month = 1; month <= 12; month++) {
      const key = `${year}-${String(month).padStart(2, '0')}`;
      const button = element('button', `${month} 月`);
      button.type = 'button';
      button.disabled = !calendarMonths.includes(key);
      button.setAttribute('aria-pressed', String(key === selectedMonth));
      button.addEventListener('click', () => {
        selectedMonth = key;
        renderCalendar();
        $('calendar-month-picker').close();
      });
      buttons.push(button);
    }
    $('calendar-picker-months').replaceChildren(...buttons);
  }

  function setCalendarSummary(records) {
    showMetric('calendar-total-pnl', summarize(records).amount, money);
    showMetric('calendar-total-rate', calendarPeriodRate(records), rate);
  }

  const securitySort = new Map();
  const securityHeaders = {cost: '净投入', ratio: '盈亏率', amount: '盈亏金额'};

  function securityCostTitle(security, cost) {
    if (amountsHidden()) return '';
    const flows = data.security_cash_cents?.[security];
    if (flows?.net == null) return '缺少完整成本记录';
    return [
      ['累计买入', flows.purchases],
      ...(flows.ipo != null ? [['其中新股申购缴款', flows.ipo]] : []),
      ['累计卖出', flows.sales], ['累计分红（税后）', flows.dividends],
      ['当前净投入', flows.net], ['历史最高投入本金', data.security_peak_cost_cents?.[security]],
      ['扣除分红后成本（盈亏率分母）', cost]
    ].map(([label, cents]) => label + '：' + (cents == null ? '—' : balance(cents / 100))).join('\n');
  }

  function renderSecurityBreakdown() {
    if (!$('calendar-securities').open || !data) return;
    const all = $('calendar-security-all').getAttribute('aria-pressed') === 'true';
    const yearly = $('calendar-view').querySelector('[aria-pressed="true"]').value === 'year';
    const period = yearly ? $('calendar-year').value : selectedMonth;
    const totals = new Map();
    for (const [month, amounts] of Object.entries(data.monthly_security_pnl || {})) {
      if (!all && (yearly ? !month.startsWith(`${period}-`) : month !== period)) continue;
      for (const [security, cents] of Object.entries(amounts)) {
        totals.set(security, (totals.get(security) || 0) + cents);
      }
    }
    const records = all ? data.records : data.records.filter(({date}) => date.startsWith(period));
    const covered = records.filter(({pnl}) => pnl != null).length;
    const range = all ? (records.length ? `开户至今 · ${records[0].date} 至 ${records.at(-1).date}` : '开户至今')
      : `${period}${yearly ? ' 年' : ''}`;
    $('calendar-security-period').textContent = `${range} · ${covered}/${records.length} 个交易日`;
    $('calendar-security-cost-note').hidden = !all;
    const asOf = records.at(-1)?.date;
    const active = data.monthly_active_securities?.[asOf?.slice(0, 7)];
    for (const [id, sign, cssClass] of [['calendar-gainers', 1, 'gain'], ['calendar-losers', -1, 'loss']]) {
      const key = id + (all ? '-all' : '-period');
      const {field, direction} = securitySort.get(key) || {field: 'amount', direction: -sign};
      const header = $(id).previousElementSibling;
      for (const button of header.querySelectorAll('button')) {
        const column = button.dataset.securitySort;
        const selected = field === column;
        button.hidden = column !== 'amount' && !all;
        button.textContent = securityHeaders[column]
          + (selected ? (direction > 0 ? ' ↑' : ' ↓') : ' ↕');
        button.setAttribute('aria-pressed', String(selected));
        button.onclick = () => {
          securitySort.set(key, {field: column, direction: selected ? -direction : (column === 'cost' ? -1 : -sign)});
          renderSecurityBreakdown();
        };
      }
      const securities = [...totals].filter(([, cents]) => cents * sign > 0).map(([security, cents]) => {
        const cost = data.security_adjusted_cost_cents?.[security];
        return {security, amount: cents, cost, ratio: cost > 0 ? cents / cost : null};
      });
      securities.sort((a, b) => Number(a[field] == null) - Number(b[field] == null)
        || direction * (a[field] - b[field]) || a.security.localeCompare(b.security));
      const items = securities.map(({security, amount: cents, cost, ratio}) => {
        const code = security.split(':')[1];
        const name = payload.security_names?.[security];
        const label = element('span', name ? `${code} ${name}` : code);
        label.className = 'calendar-security-name';
        const amount = element('strong', money(cents / 100));
        amount.className = `calendar-security-amount ${cssClass}`;
        const item = element('li');
        const identity = element('div', '');
        identity.className = 'calendar-security-identity';
        const closed = active && data.security_cash_cents?.[security] && !active.includes(security);
        const status = element('span', closed ? '清仓' : '');
        status.className = 'calendar-position-status';
        if (closed) status.title = '截至 ' + asOf + ' 已清仓';
        identity.append(label, status);
        item.append(identity);
        if (all) {
          const peak = element('span', cost == null ? '—' : balance(cost / 100));
          peak.className = 'calendar-security-cost';
          peak.title = securityCostTitle(security, cost);
          const recovered = cost != null && cost <= 0;
          const percent = element('span', recovered ? '已回本' : ratio != null ? rate(ratio) : '—');
          percent.className = 'calendar-security-rate ' + cssClass;
          percent.title = cost == null ? '缺少完整成本记录'
            : recovered ? '累计税后分红已覆盖历史最高投入本金' : '扣除分红后成本 ' + peak.textContent;
          item.append(peak, percent);
        }
        item.append(amount);
        return item;
      });
      $(id).replaceChildren(...(items.length ? items : [element('li', covered ? '暂无记录' : '暂无可复算数据')]));
    }
  }

  function renderYearCalendar() {
    const select = $('calendar-year');
    const year = select.value;
    $('calendar-year-prev').disabled = select.selectedIndex === 0;
    $('calendar-year-next').disabled = select.selectedIndex === select.options.length - 1;
    const yearRecords = data.records.filter((row) => row.date.startsWith(`${year}-`));
    setCalendarSummary(yearRecords);
    $('calendar-day-detail').textContent = '选择月份查看交易日明细。';
    const cards = [];
    for (let month = 1; month <= 12; month++) {
      const key = `${year}-${String(month).padStart(2, '0')}`;
      const records = yearRecords.filter((row) => row.date.startsWith(key));
      const summary = summarize(records);
      const value = calendarMetric() === 'rate' ? calendarPeriodRate(records) : summary.amount;
      const card = element('button');
      card.type = 'button';
      card.className = calendarClass(value);
      card.disabled = !records.length;
      card.append(element('span', `${month} 月`), element('strong', records.length ? calendarText(value) : '未覆盖'));
      card.title = records.length ? `已覆盖 ${summary.covered}/${records.length} 个交易日` : '未覆盖';
      card.addEventListener('click', () => {
        selectedMonth = key;
        selectCalendarOption('calendar-view', 'month');
        $('calendar-view').querySelector('[aria-pressed="true"]').focus();
      });
      cards.push(card);
    }
    $('calendar-year-grid').replaceChildren(...cards);
  }

  function loadPlotly() {
    if (window.Plotly) return Promise.resolve(window.Plotly);
    plotlyPromise ??= new Promise((resolve, reject) => {
      const script = element('script');
      script.src = document.head.dataset.plotly;
      script.onload = () => resolve(window.Plotly);
      script.onerror = () => {
        plotlyPromise = null;
        reject(new Error('暂时无法加载累计盈亏曲线'));
      };
      document.head.append(script);
    });
    return plotlyPromise;
  }

  window.loadPortfolioPlotly = loadPlotly;

  function chartLayout(key, percent = false) {
    const gridColor = '#304049';
    return {
      uirevision: key, font: { color: '#9aadb3', size: 12 },
      paper_bgcolor: 'transparent', plot_bgcolor: 'transparent',
      showlegend: false,
      margin: { l: 70, r: 18, t: 18, b: 38 }, hovermode: 'x unified',
      hoverlabel: { bgcolor: '#23343d', bordercolor: '#607984', align: 'left',
        font: { color: '#f4f8fa', size: 14, family: 'Microsoft YaHei UI, Arial, sans-serif' } },
      xaxis: { type: 'date', tickformat: '%Y-%m', hoverformat: '%Y-%m-%d', gridcolor: gridColor },
      yaxis: { tickformat: percent ? '.1f' : ',.0f', ticksuffix: percent ? '%' : ' 元',
        gridcolor: gridColor, zerolinecolor: '#607985' }
    };
  }

  function splitAtZero(dates, values) {
    const x = [], y = [];
    for (let index = 0; index < values.length; index++) {
      const left = values[index - 1], right = values[index];
      if (left != null && right != null && left * right < 0) {
        const start = Date.parse(dates[index - 1]), end = Date.parse(dates[index]);
        const crossing = start + (end - start) * Math.abs(left) / (Math.abs(left) + Math.abs(right));
        x.push(new Date(crossing).toISOString());
        y.push(0);
      }
      x.push(dates[index]);
      y.push(right);
    }
    return { x, y };
  }

  async function drawCharts(rows, summary, bounds, rates, benchmark, flows, drawdown) {
    const request = ++chartRequest;
    const useRate = $('performance-chart-metric').value === 'rate';
    const Plotly = await loadPlotly();
    if (request !== chartRequest) return;
    const metric = useRate ? $('performance-return-mode').value : 'amount';
    const label = useRate ? (metric === 'compound' ? '账户累计复利收益率' : dietzLabel)
      : summary.covered < rows.length ? '已覆盖累计盈亏' : '累计盈亏';
    const suffix = useRate ? '%' : ' 元';
    const x = summary.points.map((point) => point.date);
    const y = summary.points.map((point) => {
      const value = useRate ? rates.get(point.date) : point.amount;
      return value == null ? null : value * (useRate ? 100 : 1);
    });
    const segments = splitAtZero(x, y);
    const traces = [
      { sign: 1, color: '#ff949b', fill: 'rgba(255,148,155,.16)' },
      { sign: -1, color: '#78d7ad', fill: 'rgba(120,215,173,.16)' }
    ].map(({ sign, color, fill }) => ({
      type: 'scatter', mode: 'lines', x: segments.x,
      y: segments.y.map((value) => value != null && value * sign >= 0 ? value : null),
      line: { color, width: 2.4 }, fill: 'tozeroy', fillcolor: fill, connectgaps: false, hoverinfo: 'skip'
    }));
    traces.push({
      type: 'scatter', mode: 'markers', x, y, marker: { opacity: .001, size: 6 }, name: label,
      hovertemplate: `${label}：%{y:,.2f}${suffix}<extra></extra>`
    });
    if (useRate && benchmarkOverlay) {
      const name = `${benchmark.name}基准`;
      const benchmarkDates = [...benchmark.rates.keys()];
      const benchmarkValues = [...benchmark.rates.values()].map((value) => value == null ? null : value * 100);
      const valid = benchmarkValues.filter((value) => value != null).length;
      if (valid) traces.push({
        type: 'scatter', mode: valid === 1 ? 'markers' : 'lines', name, x: benchmarkDates, y: benchmarkValues,
        line: { color: '#e9c36d', width: 2 }, marker: { color: '#e9c36d' },
        connectgaps: false, hovertemplate: `${name}：%{y:,.2f}%<extra></extra>`
      });
    }
    const config = { responsive: true, displayModeBar: false };
    const key = bounds.join('/');
    const layout = chartLayout(`${key}/${metric}`, useRate);
    if (metric === 'compound') {
      layout.yaxis.title = { text: '累计收益率', standoff: 8 };
      layout.yaxis.automargin = true;
    }
    if (drawdown?.amount < 0) {
      layout.shapes = [{
        type: 'rect', xref: 'x', yref: 'paper', x0: drawdown.peakDate, x1: drawdown.troughDate,
        y0: 0, y1: 1, layer: 'below', fillcolor: 'rgba(128,220,227,.20)', line: { width: 0 },
        opacity: drawdownHighlight()
      }];
    }
    const chart = $('performance-chart');
    chart.setAttribute('aria-label', useRate ? '账户和基准收益率曲线' : '累计盈亏曲线');
    await (globalThis.ResearchTheme?.plot ?? Plotly.react)(chart, traces, layout, config);
    if (request !== chartRequest || amountsHidden()) return;
    const assetCount = rows.filter((row) => row.total_assets != null).length;
    const assetLabel = assetCount ? '总资产估算' : '证券市值（现金待核对）';
    const amounts = rows.map((row) => {
      const amount = assetCount ? row.total_assets : row.market_value;
      return amount == null ? null : Number(amount);
    });
    const assetValues = new Map(rows.map((row, index) => [row.date, amounts[index]]));
    const assetHover = assetCount
      ? '总资产估算：%{y:,.2f} 元<br>证券市值：%{customdata[0]:,.2f} 元<br>账户现金：%{customdata[1]:,.2f} 元'
      : '证券市值：%{y:,.2f} 元';
    const assetsTraces = [{
      type: 'scatter', mode: 'lines', name: assetLabel, x: rows.map((row) => row.date), y: amounts,
      customdata: rows.map((row) => [row.market_value == null ? null : Number(row.market_value),
        row.cash_balance == null ? null : Number(row.cash_balance)]),
      line: { color: '#e5aa75', width: 2.4 }, connectgaps: false,
      hovertemplate: assetHover + '<extra></extra>'
    }];
    for (const [direction, title, color] of [['in', '转入', '#ff949b'], ['out', '转出', '#80dce3']]) {
      const visible = flows.filter((flow) => Number(flow[direction]) > 0 && assetValues.get(flow.date) != null);
      if (visible.length) {
        assetsTraces.push({
          type: 'scatter', mode: 'markers', x: visible.map((flow) => flow.date),
          y: visible.map((flow) => assetValues.get(flow.date)), customdata: visible.map((flow) => Number(flow[direction])),
          name: title, marker: { size: 8, color, symbol: direction === 'in' ? 'triangle-up' : 'triangle-down' },
          hovertemplate: `${title}：%{customdata:,.2f} 元<extra></extra>`
        });
      }
    }
    const negativeCash = rows.filter((row) => row.cash_balance != null && Number(row.cash_balance) < 0).length;
    $('asset-cash-summary').textContent = [
      `总资产估算覆盖 ${assetCount}/${rows.length} 个交易日`,
      negativeCash ? `${negativeCash} 天现金倒推为负，待对账` : '',
      !assetCount && rows.length ? '曲线显示已知证券市值' : ''
    ].filter(Boolean).join(' · ');
    await (globalThis.ResearchTheme?.plot ?? Plotly.react)($('performance-assets'), assetsTraces, chartLayout(key), config);
  }

  function showMetric(id, value, format) {
    const text = value == null ? '—' : format(value);
    $(id).textContent = text;
    $(id).classList.toggle('gain', text !== '****' && value > 0);
    $(id).classList.toggle('loss', text !== '****' && value < 0);
  }

  function renderBenchmarks(start, dates, last, accountRate, compound) {
    const source = returnReport();
    const opening = source && window.PortfolioReturns.periodOpening(source, start).openingDate;
    const marketDays = payload.benchmark_closes?.['000300'] ?? {};
    const closingDates = last ? [last] : [];
    const { benchmarkReturns } = window.PortfolioReturns;
    let selected;
    for (const { button, name } of benchmarkButtons) {
      const code = button.value;
      const closes = payload.benchmark_closes?.[code] ?? {};
      const picked = code === benchmarkSelector.value;
      const closingRate = benchmarkReturns(closes, opening, closingDates, compound).get(last);
      if (picked) {
        // Leave A-share market holidays out of the benchmark trace, including Hong Kong-only sessions.
        const endpoints = dates.filter((date) => date in marketDays || date in closes);
        selected = { name, rates: benchmarkReturns(closes, opening, endpoints, false), closingRate };
      }
      button.setAttribute('aria-pressed', String(picked && benchmarkOverlay));
      const label = element('span', name);
      const gap = closingRate == null || accountRate == null ? null : accountRate - closingRate;
      const difference = element('strong', gap != null ? rate(gap)
        : closingRate == null ? '缺指数数据' : '缺账户收益率');
      button.replaceChildren(label, difference);
      if (gap != null) {
        const color = difference.textContent.startsWith('+') ? 'gain'
          : difference.textContent.startsWith('-') ? 'loss' : '';
        const direction = element('span', color === 'gain' ? '跑赢' : color === 'loss' ? '跑输' : '持平');
        direction.className = difference.className = color;
        button.prepend(direction);
      }
    }
    $('performance-benchmark-label').textContent = compound ? `${selected.name}（年化）` : selected.name;
    $('performance-benchmark-basis').hidden = !compound;
    benchmarkComparison.setAttribute('aria-label', compound ? '各指数年化超额收益' : '各指数超额收益');
    showMetric('performance-benchmark-return', selected.closingRate, rate);
    return selected;
  }

  async function renderRange({ refreshPrivacy = false } = {}) {
    if (!data) return;
    const useRate = $('performance-chart-metric').value === 'rate';
    $('performance-benchmark-row').hidden = !useRate;
    const kind = $('performance-range').value;
    let end = data.as_of;
    let start = `${end.slice(0, 4)}-01-01`;
    $('performance-dates').hidden = kind !== 'custom';
    $('performance-year-control').hidden = kind !== 'by-year';
    if (kind === 'month') start = `${data.as_of.slice(0, 7)}-01`;
    if (kind === 'all') start = data.start;
    if (kind === 'by-year') {
      const year = $('performance-year').value;
      start = `${year}-01-01`;
      end = `${year}-12-31` < data.as_of ? `${year}-12-31` : data.as_of;
    }
    if (start < data.start) start = data.start;
    let invalid = false;
    if (kind === 'custom') {
      start = $('performance-start').value;
      end = $('performance-end').value;
      invalid = !start || !end || start > end || start < data.start || end > data.as_of;
      if (invalid) {
        $('performance-period').textContent = `请选择 ${data.start} 至 ${data.as_of} 内的有效日期，图表保留上次选择。`;
        if (!refreshPrivacy) return;
        [start, end] = displayedBounds ?? [data.start, data.as_of];
        if (start < data.start || end > data.as_of) [start, end] = [data.start, data.as_of];
      }
    }
    const rows = data.records.filter((record) => record.date >= start && record.date <= end);
    if (!invalid) $('performance-period').textContent = `${start} 至 ${end}`;
    displayedBounds = [start, end];
    const summary = summarize(rows);
    const closing = rows.at(-1);
    const last = closing?.date;
    const closingDates = last ? [last] : [];
    const endpoints = useRate ? rows.map((row) => row.date) : closingDates;
    const compound = compoundReturn();
    const rates = accountRates(start, endpoints, compound, !useRate);
    const closingRate = useRate && compound ? accountRates(start, closingDates, true).get(last) : rates.get(last);
    $('performance-total-label').textContent = rows.length && summary.covered === rows.length ? '累计盈亏估算' : '已覆盖日期盈亏';
    $('performance-return-label').textContent = returnLabel();
    showMetric('performance-total', summary.amount, data.fixed_fx ? money : wholeYuan);
    showMetric('performance-return', closingRate, rate);
    const benchmark = renderBenchmarks(start, useRate ? endpoints : [], last, closingRate, compound);
    $('performance-positive').textContent = `${rows.filter((row) => row.pnl > 0).length}／${rows.filter((row) => row.pnl < 0).length}`;
    $('performance-covered').textContent = `${summary.covered}／${rows.length} 个交易日`;
    const flows = (returnReport()?.transfers || []).filter(({date}) => date >= start && date <= end);
    const deposits = flows.reduce((total, flow) => total + Number(flow.in), 0);
    const withdrawals = flows.reduce((total, flow) => total + Number(flow.out), 0);
    $('performance-net-investment').textContent = wholeYuan(deposits - withdrawals).replace(/^\+/, '');
    const dividend = rows.length && rows.every((row) => row.dividend_net != null)
      ? rows.reduce((total, row) => total + Math.round(Number(row.dividend_net) * 100), 0) / 100 : null;
    $('performance-dividend-income').textContent = dividend == null ? '—' : wholeYuan(dividend).replace(/^\+/, '');
    const accountMarketValue = Number(returnReport()?.records.findLast((row) => row.date === last)?.market_value);
    $('performance-dividend-yield').textContent = dividend != null && accountMarketValue > 0
      ? rate(dividend / accountMarketValue).replace(/^\+/, '') : '—';
    const drawdown = window.PortfolioReturns.maxDrawdown(rows);
    $('performance-drawdown-label').textContent = summary.covered < rows.length ? '已覆盖最大回撤' : '最大回撤';
    showMetric('performance-drawdown-amount', drawdown?.amount, wholeYuan);
    showMetric('performance-drawdown-rate', drawdown?.rate, (value) => `${wholeYuanFormatter.format(value * 100)}%`);
    const dates = $('performance-drawdown-dates');
    const hasDrawdown = drawdown?.amount < 0;
    dates.textContent = hasDrawdown ? `高点 ${drawdown.peakDate} → 低点 ${drawdown.troughDate}` : '';
    dates.hidden = !hasDrawdown;
    drawdownCard.tabIndex = hasDrawdown ? 0 : -1;
    $('asset-flow-summary').textContent = `已导入银证转账参考 · 转入 ${balance(deposits)} · 转出 ${balance(withdrawals)}`;
    $('asset-card-date').textContent = last ? `卡片金额取 ${last} 收盘估算。` : '所选区间无交易日。';
    for (const [id, value] of [
      ['asset-total', closing?.total_assets],
      ['asset-market-value', closing?.market_value],
      ['asset-cash', closing?.cash_balance]
    ]) {
      $(id).textContent = value == null ? '—' : balance(value);
    }
    await drawCharts(rows, summary, [start, end], rates, benchmark, flows, drawdown);
  }

  function setScopeDates(scope, records, preserve) {
    for (const [id, day] of [['performance-start', scope.start], ['performance-end', scope.as_of]]) {
      const current = $(id).value;
      $(id).min = scope.start;
      $(id).max = scope.as_of;
      $(id).value = preserve && current >= scope.start && current <= scope.as_of ? current : day;
    }
    calendarMonths = [...new Set(records.map((row) => row.date.slice(0, 7)))];
    if (!calendarMonths.length) calendarMonths.push(scope.as_of.slice(0, 7));
    calendarYears = [...new Set(calendarMonths.map((month) => month.slice(0, 4)))];
    const yearSelect = $('performance-year');
    const previousYear = yearSelect.value;
    yearSelect.replaceChildren(...calendarYears.toReversed().map((year) => new Option(year, year)));
    yearSelect.value = calendarYears.includes(previousYear) ? previousYear : calendarYears.at(-1);
    if (!preserve || !calendarMonths.includes(selectedMonth)) selectedMonth = calendarMonths.at(-1);
    const calendarYear = $('calendar-year').value;
    $('calendar-year').replaceChildren(...calendarYears.map((year) => new Option(year, year)));
    $('calendar-year').value = preserve && calendarYears.includes(calendarYear) ? calendarYear : calendarYears.at(-1);
  }

  async function renderScope(resetDates) {
    const { report, scope: choice, scope_data: scopeData } = payload;
    const picked = securityInputs().filter((input) => input.checked && !input.disabled);
    const scopeLabel = picked.map((input) => input.closest('label').textContent.trim()).join('、');
    const status = $('performance-status');
    $('performance-data').toggleAttribute('data-no-scope', !scopeData?.records.length);
    if (!scopeData?.records.length) {
      data = null;
      chartRequest++;
      status.hidden = false;
      const blocked = scopeData?.blocked_dates || [];
      status.textContent = !choice ? '请选择至少一种证券类型。'
        : blocked.length ? `这些日期的成交或持仓需要核对：${blocked.join('、')}`
          : '所选证券范围暂无共同覆盖的盈亏数据。';
      return;
    }
    const hasFixedFx = Boolean(scopeData.fixed_fx);
    const rebuildCalendar = resetDates || data?.choice !== choice;
    data = { ...report, ...scopeData, scopeLabel, choice };
    if (hasFixedFx && payload.returns) {
      const cashByDate = new Map(payload.returns.records.map((row) => [row.date, row.cash_balance]));
      data.records = scopeData.records.map((row) => {
        const cash = cashByDate.get(row.date) ?? null;
        return { ...row, cash_balance: cash, total_assets: cash != null && row.market_value != null
          ? Number(cash) + Number(row.market_value) : null };
      });
    }
    byDate = new Map(data.records.map((row) => [row.date, row]));
    if (rebuildCalendar) setScopeDates(data, data.records, !resetDates);
    const blocked = data.blocked_dates.length > 0;
    status.hidden = !blocked;
    if (blocked) {
      status.textContent = `这些日期的成交或持仓需要核对：${data.blocked_dates.join('、')}`;
    }
    $('performance-scope').textContent = `${data.broker} · ${scopeLabel} · 截至 ${data.as_of}`;
    $('performance-assets-scope').textContent = `${data.broker} · ${scopeLabel}收盘市值＋账户人民币现金估算`;
    const marketCoverage = data.domestic_from
      ? `${data.domestic_label}从 ${data.domestic_from} 开始复算，港股从 ${data.hong_kong_from} 开始复算，计算至双方共同覆盖的日期。按每日已有复算结果合计盈亏，另一市场缺当日记录时沿用上次市值。 ` : '';
    $('performance-basis').textContent = hasFixedFx
      ? `${marketCoverage}01919 按 ${data.fx_basis_date} 快照固定汇率 ${data.fixed_fx} CNY/HKD 估算历史市值。港股股息按券商人民币净额和入账日计入。港股买入按导出人民币金额估算，实际扣款及费用待核对。`
      : ($('performance-account').value === 'combined' ? '合并账户汇总各券商的总资产及银证净流量。' : '') +
      '累计证券盈亏为逐日盈亏金额之和。' +
      (data.fee_gap_count ? `${data.fee_gap_count} 笔买卖缺费用或净交收金额，估算未计这部分费用。` : '') +
      (choice !== 'etfs' ? '股票股息和补税按券商流水。' : '') +
      (choice !== 'stocks' ? 'ETF 分红计入除息日，优先使用实际到账金额。' : '');
    $('performance-return-basis').textContent = (hasFixedFx
      ? '含港股账户收益率为估算值，按全账户的 A 股、ETF、港股收盘市值和人民币现金计算。港股买入扣款与净股息作为账户内部现金变动。'
      : '账户收益率使用 A 股及 ETF 收盘市值和人民币现金。') +
      '证券筛选影响盈亏金额和资产曲线。外部流水采用已入库的银证转账，同日转入转出按净额计算。所选区间采用此前最近一次收盘估值作为期初，缺少有效估值、流水或唯一可识别的收益率时留空。';
    $('asset-cash-basis').textContent = '现金以券商确认的收盘余额为锚点，按已识别人民币流水计算。' +
      (hasFixedFx ? '含已核对的港股买入和人民币净股息。' : '此证券范围的现金复算沿用境内证券流水。') +
      (data.local_close_from ? '券商快照之后，按已录流水推算持仓与现金，并用本地收盘行情复算。' : '');
    $('performance-opening-note').textContent = returnReport()?.opening_assumed_zero
      ? '开户至今的起点按首笔已录净入金前资产为零估算。' : '';
    renderCalendar();
    await renderRange();
  }

  async function renderSelection(selected, resetDates) {
    const { report, accounts, available, selected: types } = payload;
    const combined = selected === 'combined';
    const account = accounts.find(({broker}) => broker === selected);
    const coverage = $('performance-account-coverage');
    if (account) {
      const dates = account.trade_count ? `（${account.first_trade} 至 ${account.last_trade}）` : '';
      coverage.textContent = `已导入买卖 ${account.trade_count} 笔${dates} · 有效银证转账 ${account.transfer_count} 笔 · ` +
        (account.snapshot_date ? `最近收盘快照 ${account.snapshot_date}` : '缺少收盘快照');
    } else {
      const brokers = accounts.filter(({snapshot_date}) => snapshot_date).map(({broker}) => broker).join('、');
      const range = report.start ? `历史范围 ${report.start} 至 ${report.as_of}` : '';
      const missing = report.missing_accounts?.length ? `缺收盘快照：${report.missing_accounts.join('、')}` : '';
      coverage.textContent = [brokers, range, missing].filter(Boolean).join(' · ');
    }
    const status = $('performance-status');
    $('performance-scope').textContent = report.broker;
    const inputs = securityInputs();
    for (const input of inputs) {
      input.disabled = !available.includes(input.value);
      input.checked = types.includes(input.value);
    }
    if (!available.length) {
      data = null;
      $('performance-data').hidden = true;
      status.hidden = false;
      const blocked = report.blocked_dates ?? [];
      const reason = report.error || (blocked.length ? `这些日期的成交或持仓需要核对：${blocked.join('、')}` : '暂无可复算的交易日');
      status.textContent = [reason, coverage.textContent].filter(Boolean).join(' · ');
      return;
    }
    $('performance-data').hidden = false;
    await renderScope(resetDates);
  }

  async function requestSelection(account = $('performance-account').value || 'combined', revalidate = false) {
    const scope = [...preferredTypes].join(',');
    const known = revalidate && payload?.account === account && payload.scopeKey === scope ? payload.revision : null;
    pendingSelection = { account, scope, known, revision: ++loadRevision };
    const status = $('performance-status');
    if (!known) {
      // drawCharts awaits the same promise and reports loading failures.
      loadPlotly().catch(() => {});
      chartRequest++;
      status.hidden = false;
      status.textContent = '正在读取本地成交与行情。';
      $('performance-data').setAttribute('data-no-scope', '');
    }
    if (activeSelection) return;
    try {
      // Coalesce rapid changes without running several expensive requests at once.
      while (pendingSelection) {
        activeSelection = pendingSelection;
        const { account, scope, known, revision } = activeSelection;
        pendingSelection = null;
        try {
          const query = new URLSearchParams({ account, scope });
          if (known) query.set('known', known);
          const response = await fetch(`/api/portfolio/performance?${query}`);
          const result = await response.json();
          if (revision !== loadRevision) continue;
          if (response.status === 404 && !payload && account !== 'combined') {
            requestSelection('combined');
            continue;
          }
          if (!response.ok) throw new Error(result.error || '无法读取盈亏数据');
          if (result.unchanged) continue;
          const resetDates = !payload || payload.account !== account;
          if (!payload) {
            $('performance-account').replaceChildren(new Option('合并盈亏', 'combined', true, true),
              ...result.accounts.map(({broker}) => new Option(broker, broker)));
            $('performance-account').value = account;
          }
          $('performance-account-control').hidden = !result.accounts.length;
          payload = { ...result, account, scopeKey: scope };
          lastAccount = account;
          try {
            sessionStorage.setItem(selectionKey, JSON.stringify({ account, types: [...preferredTypes] }));
          } catch {
            // Preserve the in-page selection independently of session storage.
          }
          await renderSelection(account, resetDates);
        } catch (error) {
          if (revision === loadRevision) {
            status.textContent = error.message;
            status.hidden = false;
          }
        }
      }
    } finally {
      activeSelection = null;
    }
  }

  function loadPerformance() {
    if (!payload) {
      if (!pendingSelection && activeSelection?.revision !== loadRevision) requestSelection(lastAccount);
      return;
    }
    if (activeSelection) return;
    for (const id of ['performance-chart', 'performance-assets']) {
      if (!$('performance-data').hidden && $(id).data) window.Plotly.Plots.resize($(id));
    }
    requestSelection(payload.account, true);
  }

  function updateDrawdownHighlight() {
    const chart = $('performance-chart');
    if (chart.layout?.shapes?.length) {
      window.Plotly.relayout(chart, { 'shapes[0].opacity': drawdownHighlight() });
    }
  }

  for (const event of ['pointerenter', 'pointerleave', 'focus', 'blur']) {
    drawdownCard.addEventListener(event, updateDrawdownHighlight);
  }

  $('performance-account').addEventListener('change', () => requestSelection());
  $('calendar-year').addEventListener('change', renderCalendar);
  $('calendar-securities').addEventListener('toggle', renderSecurityBreakdown);
  $('calendar-security-all').addEventListener('click', ({currentTarget: button}) => {
    const all = button.getAttribute('aria-pressed') !== 'true';
    button.setAttribute('aria-pressed', String(all));
    button.textContent = all ? '返回所选时段' : '开户至今';
    renderSecurityBreakdown();
  });
  for (const id of ['calendar-view', 'calendar-metric']) {
    for (const button of $(id).querySelectorAll('button')) {
      button.addEventListener('click', () => {
        if (button.getAttribute('aria-pressed') === 'false') selectCalendarOption(id, button.value);
      });
    }
  }
  for (const [id, delta] of [['calendar-year-prev', -1], ['calendar-year-next', 1]]) {
    $(id).addEventListener('click', () => {
      $('calendar-year').selectedIndex += delta;
      renderCalendar();
      if ($(id).disabled) $('calendar-year').focus();
    });
  }
  $('calendar-month').addEventListener('click', () => {
    pickerYearIndex = calendarYears.indexOf(selectedMonth.slice(0, 4));
    renderMonthPicker();
    $('calendar-month-picker').showModal();
    $('calendar-picker-months').querySelector('[aria-pressed="true"]').focus();
  });
  for (const [id, delta] of [['calendar-picker-prev', -1], ['calendar-picker-next', 1]]) {
    $(id).addEventListener('click', () => {
      pickerYearIndex += delta;
      renderMonthPicker();
      if ($(id).disabled) $('calendar-picker-months').querySelector('button:enabled').focus();
    });
  }
  $('performance-security-scope').addEventListener('change', () => {
    for (const input of securityInputs().filter((item) => !item.disabled)) {
      if (input.checked) preferredTypes.add(input.value);
      else preferredTypes.delete(input.value);
    }
    requestSelection();
  });
  function updateRange(options) {
    renderRange(options).catch((error) => {
      $('performance-status').hidden = false;
      $('performance-status').textContent = error.message;
    });
  }
  document.addEventListener('portfolio:amount-privacy', () => {
    const chartMetric = $('performance-chart-metric');
    const amountOption = chartMetric.querySelector('option[value="amount"]');
    const amountButton = $('calendar-metric').querySelector('button[value="amount"]');
    const hidden = amountsHidden();
    amountOption.disabled = amountButton.disabled = hidden;
    if (hidden) {
      previousMetrics = [chartMetric.value, calendarMetric()];
      chartMetric.value = 'rate';
      chartRequest++;
      for (const id of ['performance-chart', 'performance-assets']) {
        if ($(id).data) window.Plotly.purge($(id));
      }
      selectCalendarOption('calendar-metric', 'rate');
    } else if (previousMetrics) {
      const [chart, calendar] = previousMetrics;
      chartMetric.value = chart;
      selectCalendarOption('calendar-metric', calendar);
      previousMetrics = null;
    }
    updateRange({ refreshPrivacy: true });
  });
  for (const id of ['performance-range', 'performance-year', 'performance-start', 'performance-end',
    'performance-return-mode', 'performance-chart-metric']) {
    $(id).addEventListener('change', updateRange);
  }
  benchmarkSelector.addEventListener('change', () => {
    benchmarkOverlay = true;
    updateRange();
  });
  for (const { button } of benchmarkButtons) {
    button.addEventListener('click', () => {
      benchmarkOverlay = button.value !== benchmarkSelector.value || !benchmarkOverlay;
      benchmarkSelector.value = button.value;
      updateRange();
    });
  }
  for (const [id, delta] of [['calendar-prev', -1], ['calendar-next', 1]]) {
    $(id).addEventListener('click', () => {
      selectedMonth = calendarMonths[calendarMonths.indexOf(selectedMonth) + delta];
      renderCalendar();
    });
  }
  document.addEventListener('portfolio:performance', loadPerformance);
  function invalidatePerformance() {
    loadRevision++;
    pendingSelection = payload = data = null;
    chartRequest++;
    $('performance-data').hidden = true;
    $('performance-account-control').hidden = true;
    $('performance-account-coverage').hidden = true;
    if (!$('performance').hidden) requestSelection(lastAccount);
  }
  document.addEventListener('portfolio:ledger-changed', invalidatePerformance);
  document.addEventListener('portfolio:performance-changed', invalidatePerformance);
})();
