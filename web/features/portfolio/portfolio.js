(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const labels = { stock: 'A 股', etf: 'ETF', hong_kong: '港股', unknown: '待确认' };
  const moneyFormatter = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const decimalFormatter = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 6 });
  const costFormatters = {
    stock: moneyFormatter,
    hong_kong: moneyFormatter,
    etf: new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 3, maximumFractionDigits: 3 })
  };
  const rateFormatter = new Intl.NumberFormat('zh-CN', {
    minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero'
  });
  const display = (value, fmt = decimalFormatter) => value == null ? '—' : fmt.format(Number(value));
  const money = (value) => display(value, moneyFormatter);
  const sessionLabel = (session) => session === 'close' ? '收盘' : '盘中';
  let token;
  let companyBasis = null;
  let companyReady = false;
  const scripts = new Map();

  function loadScript(name) {
    if (!scripts.has(name)) {
      scripts.set(name, new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = document.head.dataset[name];
        script.onload = resolve;
        script.onerror = () => {
          scripts.delete(name);
          reject(new Error('模块加载失败，请重试。'));
        };
        document.head.append(script);
      }));
    }
    return scripts.get(name);
  }

  function updateCompanyBasis() {
    if (companyReady && companyBasis) {
      document.dispatchEvent(new CustomEvent('portfolio:company-basis', { detail: companyBasis }));
    }
  }
  let importPreview;
  let snapshotRequest = 0;
  const activity = {
    history: { offset: 0, request: 0, loaded: false, sort: 'date', direction: 'desc' },
    transfers: { offset: 0, request: 0, loaded: false, sort: 'date', direction: 'desc' }
  };
  let snapshotScope = 'account';
  let snapshotSelection;
  let snapshotData;
  let positionRows = [];
  let positionSort = { key: 'market_value', direction: -1 };
  const privacyKey = 'portfolio.hideAmounts';
  const privateFields = new Set(['quantity', 'price', 'amount', 'net_cash']);
  const privacyToggle = $('portfolio-privacy-toggle');
  const amountsHidden = () => document.documentElement.hasAttribute('data-hide-amounts');
  const amount = (value, format = money) => amountsHidden() && value != null ? '****' : format(value);
  const signedMoney = (value) => amount(value, (entry) => entry > 0 ? `+${money(entry)}` : money(entry));
  window.PortfolioPrivacy = { amountsHidden, amount };

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  }

  async function request(url, body) {
    const response = await fetch(url, body ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Local-Session': token },
      body: JSON.stringify(body)
    } : {});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '请求失败，请重试');
    return data;
  }

  function notice(text) {
    $('notice').textContent = text;
    $('notice').hidden = !text;
  }

  function setPnl(element, value) {
    element.textContent = signedMoney(value);
    element.classList.toggle('gain', !amountsHidden() && value > 0);
    element.classList.toggle('loss', !amountsHidden() && value < 0);
  }

  function setRate(element, rate) {
    element.textContent = rate == null ? '' : `${display(rate, rateFormatter)}%`;
    element.classList.toggle('gain', rate > 0);
    element.classList.toggle('loss', rate < 0);
  }

  function paired(main, secondary) {
    const cell = node('td', main);
    if (secondary != null) cell.append(node('small', secondary, 'subline'));
    return cell;
  }

  function pnlPair(amount, rate, basis) {
    const cell = node('td');
    const main = node('span');
    setPnl(main, amount);
    cell.append(main);
    if (rate != null) {
      const line = node('small', null, 'subline');
      setRate(line, rate);
      cell.append(line);
    }
    if (basis === 'local_close_estimate') {
      cell.title = '相邻交易日未复权收盘价差 × 持仓数量';
    } else if (basis === 'fixed_fx_estimate') {
      cell.title = '相邻港股交易日未复权收盘价差 × 持仓数量 × 快照固定汇率';
    }
    return cell;
  }

  function renderFunds(summary, reconciliation, container) {
    const fields = [
      ['券商余额', summary.broker_balance], ['券商可用', summary.broker_available],
      ['券商可取', summary.broker_withdrawable], ['券商参考市值', summary.broker_market_value],
      ['券商资产', summary.broker_assets], ['明细市值与汇总差额', reconciliation.market_difference],
      ['资产减市值和可用', reconciliation.assets_less_market_and_available],
      ['资产减市值和余额', reconciliation.assets_less_market_and_balance]
    ];
    container.replaceChildren(...fields.map(([label, value]) => {
      const item = node('div');
      item.append(node('dt', label), node('dd', amount(value)));
      return item;
    }));
  }

  function renderPosition(position) {
    const row = node('tr');
    const name = node('td');
    const hk = position.asset_type === 'hong_kong';
    const quote = (value, formatter) => `${display(value, formatter)}${value != null && hk ? ' HKD' : ''}`;
    const costQuote = (value) => amount(value, (entry) => quote(entry, costFormatters[position.asset_type]));
    if (position.asset_type === 'stock' && ['sh', 'sz'].includes(position.exchange)) {
      const link = node('a', position.name);
      link.href = `/?${new URLSearchParams({ code: position.code, tab: 'notes' })}`;
      link.title = '打开个股投资笔记';
      name.append(link);
    } else if (hk) {
      const link = node('a', position.name);
      link.href = `/?${new URLSearchParams({ code: position.code, tab: 'trend' })}`;
      name.append(link);
    } else {
      name.append(node('span', position.name));
    }
    name.append(node('small', [position.code, labels[position.asset_type], position.reference?.industry?.sector]
      .filter(Boolean).join(' · '), 'subline'));
    if (position.accounts?.length) {
      const accounts = node('details', null, 'subline account-breakdown');
      accounts.append(node('summary', position.accounts.length > 1 ? '查看分户持仓' : position.accounts[0].broker));
      for (const part of position.accounts) {
        const cost = part.cost_price == null ? '成本待核对' : `成本 ${costQuote(part.cost_price)}`;
        const daily = part.daily_pnl == null ? '今日盈亏待核对'
          : `今日 ${signedMoney(part.daily_pnl)}${part.daily_pnl_basis ? '（估算）' : ''}`;
        accounts.append(node('div', `${part.broker}　${amount(part.quantity, display)} 股／份　${cost}　市值 ${amount(part.market_value)}　持仓盈亏 ${amount(part.holding_pnl)}　${daily}`));
      }
      name.append(accounts);
    }
    const weight = node('td', position.weight == null ? '—' : `${position.weight}%`);
    if (position.weight != null && Number(position.weight) >= 0 && Number(position.weight) <= 100) {
      const meter = node('meter');
      meter.max = 100;
      meter.value = position.weight;
      meter.setAttribute('aria-label', `${position.name}仓位`);
      weight.append(meter);
    }
    const reference = node('td');
    const valuation = position.reference?.valuation;
    const trackingIndex = position.reference?.tracking_index;
    if (valuation) {
      const names = { pe: 'PE（TTM）', pb: 'PB', dividend_yield: '股息率' };
      const metrics = node('dl', null, 'position-valuation');
      for (const [key, name] of Object.entries(names)) {
        const metric = valuation[key];
        if (metric?.value == null) continue;
        const value = `${money(metric.value)}${key === 'dividend_yield' ? '%' : '倍'}`;
        const title = metric.years ? `${name}/近${metric.years}年历史分位` : name;
        const rank = metric.position ? `/${money(metric.percentile)}%` : '';
        const number = node('dd');
        number.append(node('span', value + rank, 'position-valuation-value'));
        if (metric.position) {
          number.append(node('span', `${metric.position.marker} ${metric.position.label}`, 'position-valuation-position'));
        }
        if (metric.source && metric.date) {
          const index = trackingIndex ? `跟踪指数 ${trackingIndex.name} · ` : '';
          const samples = metric.percentile == null ? '' : ` · ${metric.sample_count} 个有效样本`;
          number.title = `${index}${metric.source} · ${metric.date}${samples}`;
        }
        metrics.append(node('dt', title), number);
      }
      if (metrics.childElementCount) reference.append(metrics);
    }
    if (hk && position.exchange_rate != null) {
      reference.append(node('span', `快照汇率 ${display(position.exchange_rate)} CNY/HKD`, 'subline'));
    }
    if (!reference.childElementCount) {
      reference.textContent = '暂无本地估值';
    }
    row.append(name, node('td', amount(position.market_value), 'market-column'), node('td', amount(position.quantity, display)),
      paired(quote(position.price), costQuote(position.cost_price)),
      pnlPair(position.holding_pnl, position.holding_pnl_rate),
      pnlPair(position.daily_pnl, position.daily_pnl_rate, position.daily_pnl_basis),
      weight, reference);
    return row;
  }

  function renderSortedPositions() {
    const { key, direction } = positionSort;
    const sorted = [...positionRows].sort((a, b) => {
      if (a[key] == null && b[key] != null) return 1;
      if (b[key] == null && a[key] != null) return -1;
      return direction * (Number(a[key]) - Number(b[key])) || a.code.localeCompare(b.code);
    });
    $('positions-body').replaceChildren(...sorted.map(renderPosition));
    for (const button of document.querySelectorAll('[data-sort]')) {
      const selected = button.dataset.sort === key;
      if (selected) button.parentElement.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
      else button.parentElement.removeAttribute('aria-sort');
      button.querySelector('span').textContent = selected ? (direction === 1 ? '↑' : '↓') : '↕';
    }
  }

  async function loadSnapshot(options = {}) {
    const current = ++snapshotRequest;
    const isLatest = !options.snapshot && !options.day && !options.estimate;
    const query = `?${new URLSearchParams(isLatest ? { ...options, current: '1' } : options)}`;
    let data = await request('/api/portfolio/snapshots' + query);
    if (current !== snapshotRequest) return;
    const latest = data.revaluations?.[0];
    if (latest && isLatest && !data.live &&
        (latest.quote_date > data.snapshot.snapshot_date ||
         (latest.quote_date === data.snapshot.snapshot_date && data.snapshot.session !== 'close'))) {
      const params = new URLSearchParams({ estimate: latest.id });
      if (options.account) params.set('account', options.account);
      const estimate = await request(`/api/portfolio/snapshots?${params}`);
      if (current !== snapshotRequest) return;
      if (!estimate.positions.some((row) => row.asset_type === 'hong_kong' && row.exclusion_reason)) data = estimate;
    }
    snapshotData = data;
    companyBasis = { ...options, ...(data.estimate_id ? { estimate: data.estimate_id } : {}) };
    updateCompanyBasis();
    token = data.session_token;
    snapshotScope = data.scope;
    const snapshot = data.snapshot;
    snapshotSelection = !snapshot ? null : data.scope === 'combined'
      ? { current: '1' } : { current: '1', account: String(snapshot.account_id) };
    $('open-revaluation').hidden = !snapshot;
    $('snapshot-picker').open = false;
    const combined = data.scope === 'combined';
    const accounts = Object.entries(data.accounts);
    $('account-control').hidden = accounts.length < 2;
    $('account-select').replaceChildren(new Option('合并持仓', '', false, combined), ...accounts.map(([id, broker]) =>
      new Option(broker, id, false, !combined && String(snapshot?.account_id) === id)));
    $('snapshot-control').hidden = !snapshot;
    $('holdings-data').hidden = !snapshot;
    $('holdings-empty').hidden = Boolean(snapshot);
    if (!snapshot) {
      $('holdings-empty').textContent = combined ? '暂无可合并的收盘快照，请切换分户查看。' : '导入招商证券持仓表后查看仓位与估值。';
      return;
    }
    $('coverage').textContent = combined ? accounts.map(([, broker]) => broker).join(' · ') : `当前查看 ${snapshot.broker}`;
    $('current-portfolio-name').textContent = snapshot.broker;
    $('current-portfolio-account').textContent = snapshot.snapshot_date;
    const missing = data.missing_accounts?.length ? ` · ${data.missing_accounts.join('、')}缺同日快照` : '';
    const basis = data.position_date
      ? `仓位截至 ${data.position_date} · 按券商收盘快照及后续流水推算`
      : data.estimate_id ? ` · 本地估算，仓位与现金沿用 ${data.basis_date} 快照` : '';
    const hk = data.positions.some((row) => row.included && row.asset_type === 'hong_kong');
    const scope = hk ? 'A 股、境内 ETF 及港股' : 'A 股及境内 ETF';
    const fx = hk && (data.estimate_id || data.live) ? ' · 港股按快照固定汇率' : '';
    const quote = data.quote_date ? `${data.quote_date} 收盘行情` : '暂无可用收盘行情';
    const projection = data.position_date ? `${basis} · ${quote} · ${scope}${missing}${fx}`
      : `${snapshot.snapshot_date} · ${sessionLabel(snapshot.session)} · ${scope}${missing}${basis}${fx}`;
    const hkDate = data.positions.find(row => row.included && row.asset_type === 'hong_kong' && row.price != null)?.price_date;
    const holiday = hkDate && hkDate < (data.quote_date || snapshot.snapshot_date)
      ? [`港股休市，按 ${hkDate} 未复权收盘价估值`] : [];
    $('snapshot-context').textContent = [projection, ...holiday, ...(data.projection_issues ?? [])].join(' · ');
    const versions = combined
      ? data.days.map((day) => ({ day, value: day, label: `${day} 收盘` }))
      : data.directory.filter((entry) => entry.account_id === snapshot.account_id).map((entry) => ({
        day: entry.snapshot_date, value: String(entry.id),
        label: `${entry.snapshot_date} ${sessionLabel(entry.session)}${entry.supersedes_id ? ` · 修订 #${entry.id}` : ''}`
      }));
    for (const { id, quote_date, inherited } of data.revaluations ?? []) {
      const source = inherited ? '合并版' : '本地估算';
      versions.push({ day: quote_date, value: `estimate:${id}`, label: `${quote_date} 收盘 · ${source} #${id}`, removable: !inherited });
    }
    const selected = data.live ? 'current' : data.estimate_id ? `estimate:${data.estimate_id}`
      : (combined ? snapshot.snapshot_date : String(snapshot.id));
    versions.sort((a, b) => b.day.localeCompare(a.day));
    versions.unshift({ value: 'current', label: '当前持仓' });
    $('snapshot-current').textContent = versions.find(({ value }) => value === selected)?.label ?? '';
    $('snapshot-versions').replaceChildren(...versions.map(({ label, value, removable }) => {
      const row = node('li');
      const choose = node('button', label);
      choose.type = 'button';
      choose.dataset.version = value;
      if (value === selected) choose.setAttribute('aria-current', 'true');
      row.append(choose);
      if (removable) {
        const remove = node('button', '删除');
        remove.type = 'button';
        remove.dataset.delete = value;
        remove.setAttribute('aria-label', `删除 ${label}`);
        row.append(remove);
      }
      return row;
    }));
    renderSnapshotAmounts(data);
  }

  function renderSnapshotAmounts(data) {
    const { snapshot } = data;
    $('market-value').textContent = amount(data.totals.market_value);
    $('cash-value').textContent = data.totals.cash == null ? '待核对' : amount(data.totals.cash);
    $('cash-label').textContent = data.position_date ? '推算现金' : '确认现金';
    $('asset-value').textContent = amount(data.totals.assets ?? snapshot.broker_assets);
    $('asset-source').textContent = data.totals.assets == null && snapshot.broker_assets != null ? '券商原表资产' : '';
    const cashWeight = data.totals.cash_weight;
    $('cash-weight').hidden = $('market-weight').hidden = cashWeight == null;
    $('cash-weight').textContent = cashWeight == null ? '' : `${cashWeight}%`;
    $('market-weight').textContent = cashWeight == null ? '' : `${(100 - Number(cashWeight)).toFixed(2)}%`;
    setPnl($('holding-pnl'), data.totals.holding_pnl);
    setPnl($('daily-pnl'), data.totals.daily_pnl);
    const dailyRate = $('daily-pnl-rate');
    setRate(dailyRate, data.totals.daily_pnl_rate);
    if (data.totals.daily_rate_basis === 'estimated_opening_assets') {
      dailyRate.title = '今日盈亏 ÷（收盘总资产 − 今日盈亏），未调整当日出入金';
    } else {
      dailyRate.removeAttribute('title');
    }
    document.querySelector('[data-sort="weight"]').title = data.totals.weight_basis === 'assets'
      ? '占纳入总资产比例' : data.totals.weight_basis === 'securities' ? '占纳入证券市值比例' : '';
    positionRows = data.positions.filter((row) => row.included);
    renderSortedPositions();
    const excluded = data.positions.filter((row) => !row.included);
    $('excluded').hidden = excluded.length === 0;
    $('excluded-title').textContent = `排除明细（${excluded.length} 条）`;
    $('excluded-list').replaceChildren(...excluded.map((row) => node('li',
      [row.code, row.name, labels[row.asset_type], row.exclusion_reason].filter(Boolean).join(' · '))));
    $('funds-title').textContent = data.estimate_id || data.live ? '原券商快照资金与市值核对' : '券商资金与市值核对';
    const funds = data.funds ?? [{ snapshot, reconciliation: data.reconciliation }];
    $('funds-details').replaceChildren(...funds.map((entry) => {
      const panel = node('section');
      const fields = node('dl');
      renderFunds(entry.snapshot, entry.reconciliation, fields);
      panel.append(node('h3', entry.snapshot.broker), node('p', entry.snapshot.confirmed_cash == null
        ? '期初现金待核对' : `已确认现金 ${amount(entry.snapshot.confirmed_cash)} 元`), fields);
      return panel;
    }));
  }

  async function saveRevaluation() {
    if (!snapshotSelection) return;
    const current = snapshotRequest;
    $('open-revaluation').disabled = true;
    notice('正在读取本地收盘行情并计算持仓。');
    try {
      const result = await request('/api/portfolio/revaluation', snapshotSelection);
      if (result.saved_id) document.dispatchEvent(new Event('portfolio:performance-changed'));
      if (current !== snapshotRequest) return;
      if (result.saved_id) {
        await loadSnapshot(snapshotOptions(`estimate:${result.saved_id}`));
        if (snapshotRequest === current + 1) {
          const fallback = result.quote_date === result.today ? '' : '已使用上一交易日行情，';
          notice(`${fallback}已保存 ${result.quote_date} 收盘快照。`);
        }
      } else if (result.missing_accounts.length) {
        notice(`缺少同日券商快照：${result.missing_accounts.join('、')}。未生成收盘版本。`);
      } else if (!result.positions.length) {
        notice('当前快照没有可重估的持仓。');
      } else if (!result.quote_date) {
        notice('没有可用于当前快照的收盘行情，未生成版本。');
      } else {
        const missing = result.positions.filter((position) => position.market_value == null).map((position) => position.code);
        notice(`缺少 ${result.quote_date} 收盘价：${missing.join('、')}。未生成收盘版本。`);
      }
    } catch (error) {
      notice(error.message);
    } finally {
      $('open-revaluation').disabled = false;
    }
  }

  function snapshotOptions(value) {
    const account = $('account-select').value;
    if (value === 'current') {
      return account ? { account } : {};
    }
    if (value.startsWith('estimate:')) {
      const estimate = value.slice('estimate:'.length);
      return account ? { estimate, account } : { estimate };
    }
    return { [snapshotScope === 'combined' ? 'day' : 'snapshot']: value };
  }

  async function deleteRevaluation(button) {
    const save = $('open-revaluation');
    const version = button.dataset.delete;
    const label = button.previousElementSibling.textContent;
    if (save.disabled || !window.confirm(`删除「${label}」？`)) return;
    const selected = $('snapshot-versions').querySelector('[aria-current]').dataset.version;
    const account = $('account-select').value;
    const current = snapshotRequest;
    save.disabled = button.disabled = true;
    try {
      await request('/api/portfolio/revaluation/delete', { estimate: Number(snapshotOptions(version).estimate) });
      document.dispatchEvent(new Event('portfolio:performance-changed'));
      if (current === snapshotRequest) {
        const next = version === selected ? (account ? { account } : {}) : snapshotOptions(selected);
        $('snapshot-picker').querySelector('summary').focus();
        await loadSnapshot(next);
        if (snapshotRequest === current + 1) notice(`已删除「${label}」。`);
      }
    } catch (error) {
      notice(error.message);
    } finally {
      save.disabled = button.disabled = false;
    }
  }

  function historyRow(entry, preview = false) {
    const row = node('tr');
    const date = [entry.event_date, entry.event_time].filter(Boolean).join(' ');
    const label = [entry.source_label, entry.asset_type === 'hong_kong' ? '港股' : '',
      preview && entry.overlap ? '疑似重复' : ''].filter(Boolean).join(' · ');
    row.append(node('td', date));
    if (!preview) row.append(node('td', entry.broker));
    for (const value of [label, `${entry.code} ${entry.name}`.trim(),
      amount(entry.quantity, display), amount(entry.price, display), amount(entry.gross_amount)]) row.append(node('td', value));
    return row;
  }

  function transferRow(entry, preview = false) {
    const row = node('tr');
    const date = [entry.event_date, entry.event_time].filter(Boolean).join(' ');
    const label = entry.source_label + (preview && entry.overlap ? ' · 疑似重复' : '');
    const cash = signedMoney(entry.net_cash);
    row.append(node('td', date));
    if (!preview) row.append(node('td', entry.broker));
    row.append(...[label, amount(entry.gross_amount), cash].map((value) => node('td', value)));
    return row;
  }

  async function loadActivity(kind, offset = 0) {
    const state = activity[kind];
    const current = ++state.request;
    const form = $(`${kind}-filter`);
    const params = new URLSearchParams({ offset, sort: state.sort, direction: state.direction });
    for (const [name, value] of new FormData(form)) {
      if (value && (!['start', 'end'].includes(name) || form.elements.range.value === 'custom')) {
        params.set(name, value.trim());
      }
    }
    const data = await request(`/api/portfolio/${kind}?${params}`);
    if (current !== state.request) return;
    state.loaded = true;
    state.offset = data.offset;
    state.entries = data.entries;
    const transfers = kind === 'transfers';
    $(`${kind}-count`).textContent = `${params.get('broker') || '全部券商'} · ${data.total_count} 条` +
      (transfers && !params.has('business') ? ' · 含作废记录' : '');
    for (const key of ['broker', 'business']) {
      const filter = form.elements.namedItem(key);
      const selected = params.get(key) || '';
      filter.replaceChildren(new Option('全部', ''), ...data.facets[key].map((value) => new Option(value, value)));
      filter.value = selected;
    }
    if (params.get('range') !== 'custom') {
      form.elements.start.value = data.period.start || '';
      form.elements.end.value = data.period.end;
    }
    renderActivityRows(kind);
    $(`${kind}-empty`).hidden = Boolean(data.entries.length);
    $(`${kind}-pages`).hidden = data.total_count <= 100;
    $(`${kind}-prev`).disabled = state.offset === 0;
    $(`${kind}-next`).disabled = state.offset + 100 >= data.total_count;
    const panel = $(kind);
    panel.querySelector('.activity-scroll').scrollTop = 0;
    for (const button of panel.querySelectorAll('[data-activity-sort]')) {
      const header = button.closest('th');
      const active = button.dataset.activitySort === state.sort;
      if (active) header.setAttribute('aria-sort', state.direction === 'asc' ? 'ascending' : 'descending');
      else header.removeAttribute('aria-sort');
      button.querySelector('span').textContent = active ? (state.direction === 'asc' ? '↑' : '↓') : '↕';
    }
  }

  function renderActivityRows(kind) {
    const renderRow = kind === 'transfers' ? transferRow : historyRow;
    $(`${kind}-body`).replaceChildren(...activity[kind].entries.map((entry) => renderRow(entry)));
  }

  function setAmountPrivacy(hidden) {
    document.documentElement.toggleAttribute('data-hide-amounts', hidden);
    privacyToggle.textContent = hidden ? '显示金额' : '隐藏金额';
    privacyToggle.setAttribute('aria-pressed', String(hidden));
    if (hidden) {
      for (const id of ['manual-dialog', 'import-dialog']) {
        if ($(id).open) $(id).close();
      }
      notice('');
    }
    if (snapshotData?.snapshot) renderSnapshotAmounts(snapshotData);
    if (importPreview) renderPreview(importPreview.data);
    for (const [kind, state] of Object.entries(activity)) {
      const filters = [...$(kind).querySelectorAll('input[data-activity-filter]')]
        .filter((input) => privateFields.has(input.name));
      const hasFilter = filters.some((input) => input.value.trim());
      for (const input of filters) input.disabled = hidden;
      if (state.entries) renderActivityRows(kind);
      if (hasFilter && (state.loaded || state.request)) {
        loadActivity(kind).catch((error) => notice(error.message));
      }
    }
    document.dispatchEvent(new Event('portfolio:amount-privacy'));
  }

  function readAmountPrivacy() {
    try { return localStorage.getItem(privacyKey) === '1'; }
    catch { return amountsHidden(); }
  }

  const tabs = Array.from(document.querySelectorAll('.portfolio-nav [role="tab"]'));

  function selectTab(id, { updateUrl = false, focus = false } = {}) {
    for (const tab of tabs) {
      const active = tab.getAttribute('aria-controls') === id;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      $(tab.getAttribute('aria-controls')).hidden = !active;
      if (active && focus) tab.focus();
    }
    if (updateUrl && location.hash !== `#${id}`) window.history.pushState(null, '', `#${id}`);
    if (Object.hasOwn(activity, id) && !activity[id].loaded) {
      loadActivity(id).catch((error) => notice(error.message));
    }
    if (id === 'performance') document.dispatchEvent(new Event('portfolio:performance'));
    if (id === 'companies' && !companyReady) {
      loadScript('company').then(() => {
        if (companyReady) return;
        companyReady = true;
        updateCompanyBasis();
      }).catch(error => notice(error.message));
    } else if (companyReady && companyBasis) {
      document.dispatchEvent(new CustomEvent('portfolio:company-tab', { detail: id === 'companies' }));
    }
  }

  function selectTabFromLocation() {
    const id = location.hash.slice(1);
    selectTab(['companies', 'performance'].includes(id) || Object.hasOwn(activity, id) ? id : 'holdings');
  }

  for (const [index, tab] of tabs.entries()) {
    tab.addEventListener('click', () => selectTab(tab.getAttribute('aria-controls'), { updateUrl: true }));
    tab.addEventListener('keydown', (event) => {
      const keys = { ArrowRight: (index + 1) % tabs.length, ArrowLeft: (index + tabs.length - 1) % tabs.length,
        Home: 0, End: tabs.length - 1 };
      if (!Object.hasOwn(keys, event.key)) return;
      event.preventDefault();
      selectTab(tabs[keys[event.key]].getAttribute('aria-controls'), { updateUrl: true, focus: true });
    });
  }
  window.addEventListener('hashchange', selectTabFromLocation);

  function previewTable(headers, rows) {
    const wrapper = node('div', null, 'table-scroll');
    const table = node('table');
    const head = table.createTHead().insertRow();
    head.append(...headers.map((label) => node('th', label)));
    table.createTBody().append(...rows);
    wrapper.append(table);
    return wrapper;
  }

  function renderPreview(data) {
    if (data.kind === 'snapshot') {
      const count = data.positions.filter((position) => position.included).length;
      const caption = node('p', `读取 ${data.positions.length} 条持仓，纳入 ${count} 条。`, 'muted');
      const funds = node('dl');
      renderFunds(data.summary, data.reconciliation, funds);
      const positions = data.positions.map((position) => {
        const row = node('tr');
        row.append(...[`${position.code} ${position.name}`, labels[position.asset_type], amount(position.quantity, display),
          amount(position.market_value)].map((value) => node('td', value)));
        return row;
      });
      const reconciliation = node('div', null, 'reconciliation');
      reconciliation.append(funds);
      $('preview-content').replaceChildren(caption, reconciliation,
        previewTable(['证券', '归类', '数量', '券商市值'], positions));
    } else {
      const caption = node('p', `${data.start} 至 ${data.end} · 共 ${data.entry_count} 条` +
        (data.overlap_count ? ` · ${data.overlap_count} 条疑似重复` : '') +
        (data.ignored_count ? ` · 跳过 ${data.ignored_count} 条银行余额查询` : '') +
        (data.entry_count > 100 ? ' · 预览前 100 条' : ''), 'muted');
      const transfers = data.kind === 'transfers';
      const headers = transfers ? ['日期', '方向与状态', '原表金额', '资金变动'] :
        ['日期', '业务', '证券', '数量', '成交价', '原表金额'];
      const renderRow = transfers ? transferRow : historyRow;
      $('preview-content').replaceChildren(caption, previewTable(headers, data.entries.map((entry) => renderRow(entry, true))));
    }
  }

  function importMetadata() {
    return {
      day: $('import-date').value || null,
      session: $('import-session').value || null,
      cash: $('import-cash').value.trim() || null
    };
  }

  function enableConfirm() {
    const data = importPreview?.data;
    const metadata = importMetadata();
    $('confirm-import').disabled = !data || data.already_imported ||
      (data.kind === 'snapshot' && (!metadata.day || !metadata.session ||
        (data.requires_revision && !$('revision-check').checked))) ||
      Boolean(data.overlap_count && !$('overlap-choice').value);
  }

  function encodeFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = () => reject(new Error('读取文件失败，请重新选择'));
      reader.readAsDataURL(file);
    });
  }

  async function previewFile() {
    const file = $('import-file').files[0];
    if (!file) throw new Error('请先选择招商证券 XLS 文件');
    if (file.size > 4 * 1024 * 1024) throw new Error('文件超过 4 MiB，请拆分后再导入');
    if (!token) throw new Error('请刷新页面后重试');
    importPreview = null;
    enableConfirm();
    const metadata = importMetadata();
    const body = { name: file.name, file: await encodeFile(file), ...metadata };
    const data = await request('/api/portfolio/import/preview', body);
    if (file !== $('import-file').files[0]) return;
    importPreview = { data, body, metadata };
    $('snapshot-fields').hidden = data.kind !== 'snapshot';
    $('revision-field').hidden = !data.requires_revision;
    $('revision-check').checked = false;
    $('overlap-field').hidden = !data.overlap_count;
    $('overlap-choice').value = '';
    $('import-message').textContent = data.already_imported ? '这份记录已导入。' :
      data.kind === 'snapshot' ? '请按实际导出时间确认快照日期和时点。' : '核对明细后确认导入。';
    renderPreview(data);
    enableConfirm();
  }

  async function confirmFile() {
    const { data, metadata } = importPreview;
    const revisedMetadata = importMetadata();
    if (data.kind === 'snapshot' && JSON.stringify(metadata) !== JSON.stringify(revisedMetadata)) {
      await previewFile();
      if (importPreview?.data.requires_revision || importPreview?.data.already_imported || !importPreview) return;
    }
    const current = importPreview;
    const result = await request('/api/portfolio/import/confirm', {
      ...current.body, preview: current.data.preview,
      revise: $('revision-check').checked, overlap: $('overlap-choice').value || null
    });
    importPreview = null;
    $('import-file').value = '';
    $('import-file').dispatchEvent(new Event('change'));
    $('import-dialog').close();
    if (!result.already_imported) document.dispatchEvent(new Event('portfolio:performance-changed'));
    notice(result.already_imported ? '这份记录已导入。' :
      `已保存 ${result.saved_count} 条${{ snapshot: '持仓', history: '历史成交', transfers: '银证转账' }[result.kind]}。 ` +
      (result.duplicate_count ? `其中 ${result.duplicate_count} 条已标记重复。` : ''));
    if (Object.hasOwn(activity, result.kind)) {
      activity[result.kind].loaded = false;
      selectTab(result.kind, { updateUrl: true, focus: true });
    } else {
      selectTab('holdings', { updateUrl: true, focus: true });
      await loadSnapshot(result.snapshot_id ? { snapshot: result.snapshot_id } : {});
    }
  }

  async function runImport(action) {
    $('preview-import').disabled = true;
    $('confirm-import').disabled = true;
    $('import-file').disabled = true;
    try {
      await action();
    } catch (error) {
      if ($('import-dialog').open) $('import-message').textContent = error.message;
      else notice(error.message);
    } finally {
      $('preview-import').disabled = false;
      $('import-file').disabled = false;
      enableConfirm();
    }
  }

  $('open-import').addEventListener('click', () => $('import-dialog').showModal());
  $('open-revaluation').addEventListener('click', saveRevaluation);
  $('import-file').addEventListener('change', () => {
    importPreview = null;
    $('preview-content').replaceChildren();
    $('snapshot-fields').hidden = $('revision-field').hidden = $('overlap-field').hidden = true;
    $('import-message').textContent = '';
    enableConfirm();
  });
  for (const id of ['import-date', 'import-session', 'import-cash', 'revision-check', 'overlap-choice']) {
    $(id).addEventListener('input', enableConfirm);
  }
  $('preview-import').addEventListener('click', () => runImport(previewFile));
  $('confirm-import').addEventListener('click', () => runImport(confirmFile));
  $('account-select').addEventListener('change', (event) => {
    const account = event.target.value;
    notice('');
    loadSnapshot(account ? { account } : {}).catch((error) => notice(error.message));
  });
  for (const button of document.querySelectorAll('[data-sort]')) {
    button.addEventListener('click', () => {
      const key = button.dataset.sort;
      positionSort = { key, direction: positionSort.key === key ? -positionSort.direction : -1 };
      renderSortedPositions();
    });
  }
  const snapshotPicker = $('snapshot-picker');
  $('snapshot-versions').addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.dataset.delete) {
      deleteRevaluation(button);
      return;
    }
    snapshotPicker.open = false;
    snapshotPicker.querySelector('summary').focus();
    if (button.hasAttribute('aria-current')) return;
    notice('');
    loadSnapshot(snapshotOptions(button.dataset.version)).catch((error) => notice(error.message));
  });
  snapshotPicker.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && snapshotPicker.open) {
      event.preventDefault();
      snapshotPicker.open = false;
      snapshotPicker.querySelector('summary').focus();
    }
  });
  document.addEventListener('pointerdown', (event) => {
    if (snapshotPicker.open && !snapshotPicker.contains(event.target)) snapshotPicker.open = false;
  });
  for (const [kind, state] of Object.entries(activity)) {
    const form = $(`${kind}-filter`);
    const reload = () => loadActivity(kind).catch((error) => notice(error.message));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      reload();
    });
    form.elements.range.addEventListener('change', () => {
      if (form.elements.range.value !== 'custom') reload();
    });
    for (const name of ['start', 'end']) {
      form.elements.namedItem(name).addEventListener('input', () => { form.elements.range.value = 'custom'; });
    }
    form.addEventListener('reset', (event) => {
      event.preventDefault();
      for (const key of ['broker', 'business', 'security', 'quantity', 'price', 'amount', 'net_cash', 'start', 'end']) {
        const control = form.elements.namedItem(key);
        if (control) control.value = '';
      }
      form.elements.range.value = 'all';
      state.sort = 'date';
      state.direction = 'desc';
      reload();
    });
    for (const filter of $(kind).querySelectorAll('[data-activity-filter]')) {
      filter.addEventListener('change', reload);
    }
    for (const button of $(kind).querySelectorAll('[data-activity-sort]')) {
      button.addEventListener('click', () => {
        const sort = button.dataset.activitySort;
        state.direction = state.sort === sort ? (state.direction === 'asc' ? 'desc' : 'asc')
          : (['date', 'quantity', 'price', 'amount', 'net_cash'].includes(sort) ? 'desc' : 'asc');
        state.sort = sort;
        reload();
      });
    }
    $(`${kind}-prev`).addEventListener('click', () => loadActivity(kind, state.offset - 100).catch((error) => notice(error.message)));
    $(`${kind}-next`).addEventListener('click', () => loadActivity(kind, state.offset + 100).catch((error) => notice(error.message)));
  }
  setAmountPrivacy(readAmountPrivacy());
  privacyToggle.hidden = false;
  privacyToggle.addEventListener('click', () => {
    const hidden = !amountsHidden();
    setAmountPrivacy(hidden);
    try { localStorage.setItem(privacyKey, hidden ? '1' : '0'); }
    catch { /* The current page can still hide amounts. */ }
  });
  window.addEventListener('storage', (event) => {
    if ((event.key === privacyKey || event.key === null) && readAmountPrivacy() !== amountsHidden()) {
      setAmountPrivacy(readAmountPrivacy());
    }
  });
  window.addEventListener('pageshow', (event) => {
    if (event.persisted && readAmountPrivacy() !== amountsHidden()) setAmountPrivacy(readAmountPrivacy());
  });
  selectTabFromLocation();
  const manualOptions = {
    request,
    onSaved(kind, result) {
      document.dispatchEvent(new Event('portfolio:ledger-changed'));
      notice(result.already_saved ? `${result.event_date} 的这笔记录已保存。` : `已保存 ${result.event_date} 的记录。`);
      activity[kind].loaded = false;
      loadActivity(kind).catch((error) => notice(`记录已保存。列表刷新失败：${error.message}`));
      const account = $('account-select').value;
      loadSnapshot(account ? { account } : {}).catch((error) => notice(`记录已保存。持仓刷新失败：${error.message}`));
    }
  };
  let openManual;
  for (const button of document.querySelectorAll('[data-manual-entry]')) {
    button.addEventListener('click', async () => {
      try {
        await loadScript('manual');
        openManual ??= window.initPortfolioManual(manualOptions);
        await openManual(button.dataset.manualEntry);
      } catch (error) {
        notice(error.message);
      }
    });
  }
  loadSnapshot().catch((error) => notice(error.message));
})();
