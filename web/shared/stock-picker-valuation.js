// View state for the on-demand local valuation table.
window.createStockPickerValuation = function (container, stockButton) {
  const metrics = [
    { key: 'pe', name: 'PE（TTM）', unit: ' 倍' },
    { key: 'pb', name: 'PB', unit: ' 倍' },
    { key: 'dividend_yield', name: '股息率', unit: '%' }
  ];
  let request = null, sort = null, direction = 1;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function clear() {
    request?.controller?.abort();
    request = null;
    container.replaceChildren();
  }

  function metricCell(value, metric) {
    const cell = element('td');
    if (value?.value == null) {
      cell.append(element('span', '—', 'stock-valuation-muted'));
      return cell;
    }
    const number = element('span', value.value.toFixed(2) + metric.unit, 'stock-valuation-value');
    const details = [value.source, value.date, value.years && value.sample_count != null
      ? value.sample_count + ' 个有效样本' : null].filter(Boolean);
    if (details.length) {
      number.title = details.join(' · ');
      number.setAttribute('aria-label', number.textContent + ' · ' + number.title);
    }
    const rank = element('span', value.percentile == null ? '分位 —'
      : '近 ' + value.years + ' 年 ' + value.percentile.toFixed(2) + '%', 'stock-valuation-muted');
    if (value.position) {
      rank.append(element('span', value.position.marker + ' ' + value.position.label, 'stock-valuation-position'));
    }
    cell.append(number, rank);
    return cell;
  }

  function status(text) {
    const note = element('p', text);
    note.setAttribute('role', 'status');
    container.replaceChildren(note);
  }

  function render() {
    const current = request;
    if (!current) return;
    if (current.error) {
      status(current.error);
      const retry = element('button', '重试');
      retry.type = 'button';
      retry.addEventListener('click', () => load(current));
      container.append(retry);
      return;
    }
    if (!current.values) {
      status('正在读取本地估值…');
      return;
    }
    if (!current.stocks.length) {
      status(current.members.length ? '没有匹配的股票' : '本组暂无股票');
      return;
    }
    const rows = current.stocks.map(stock => ({
      stock, valuation: current.values.get(stock.exchange + ':' + stock.code)
    }));
    if (sort) {
      rows.sort((a, b) => {
        const first = a.valuation?.[sort]?.percentile, second = b.valuation?.[sort]?.percentile;
        if (first == null) return second == null ? 0 : 1;
        if (second == null) return -1;
        return direction * (first - second);
      });
    }
    const table = element('table', '', 'stock-valuation-table');
    table.setAttribute('aria-label', '组内股票本地估值');
    const head = table.createTHead().insertRow();
    const stockHead = element('th', '股票');
    stockHead.scope = 'col';
    head.append(stockHead);
    for (const metric of metrics) {
      const cell = element('th');
      cell.scope = 'col';
      const active = sort === metric.key;
      if (active) cell.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
      const button = element('button', metric.name + (active ? (direction === 1 ? ' ↑' : ' ↓') : ' ↕'));
      button.type = 'button';
      button.dataset.sort = metric.key;
      button.append(element('span', '历史分位', 'stock-valuation-muted'));
      button.addEventListener('click', () => {
        direction = sort === metric.key ? -direction : 1;
        sort = metric.key;
        render();
        container.querySelector('[data-sort="' + sort + '"]').focus();
      });
      cell.append(button);
      head.append(cell);
    }
    const body = table.createTBody();
    for (const {stock, valuation} of rows) {
      const row = body.insertRow();
      const identity = element('th');
      identity.scope = 'row';
      identity.append(stockButton(stock));
      row.append(identity, ...metrics.map(metric => metricCell(valuation?.[metric.key], metric)));
    }
    const scrollLeft = container.scrollLeft, scrollTop = container.scrollTop;
    container.replaceChildren(table);
    container.scrollLeft = scrollLeft;
    container.scrollTop = scrollTop;
  }

  async function load(current) {
    const controller = new AbortController();
    current.controller = controller;
    current.error = '';
    render();
    try {
      const response = await fetch('/api/stock-group-valuation?group=' + encodeURIComponent(current.group),
                                   {signal: controller.signal, cache: 'no-store'});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '分组估值读取失败');
      current.values = new Map(data.rows.map(row => [row.exchange + ':' + row.code, row.valuation]));
    } catch (error) {
      if (controller.signal.aborted) return;
      current.error = error.message || '分组估值读取失败';
    }
    if (request === current) render();
  }

  return {
    clear,
    reset() {
      clear();
      sort = null;
      direction = 1;
    },
    show(group, members, stocks, pending) {
      const key = JSON.stringify([group, members.map(stock => [stock.exchange, stock.code])]);
      if (request?.key !== key) {
        clear();
        request = {key, group, members};
      }
      request.stocks = stocks;
      if (!pending && !request.controller) load(request);
      else render();
    }
  };
};
