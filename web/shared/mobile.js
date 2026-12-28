(() => {
  const root = document.documentElement;
  const style = document.querySelector('[data-mobile-styles]');
  if (!style?.sheet || root.hasAttribute('data-mobile-layout')) return;

  const events = new AbortController();
  const { signal } = events;
  const nodes = [];
  const disclosures = [];
  const sidebar = document.querySelector('.stock-sidebar');
  const workspace = document.querySelector('.workspace-content, .portfolio-main, .portfolio-content');
  const picker = sidebar?.querySelector('#cached-picker');
  let drawer, curtain, more;
  let chartObserver, contentObserver;
  let hideNavigation;

  function button(label, className) {
    const item = document.createElement('button');
    item.type = 'button';
    item.textContent = label;
    item.className = className;
    return item;
  }

  function closePicker(restoreFocus) {
    if (!picker?.open) return false;
    picker.open = false;
    if (restoreFocus) picker.querySelector('summary').focus({ preventScroll: true });
    return true;
  }

  function closeOverlay() {
    const dialogs = [...document.querySelectorAll('dialog:modal')];
    const dialog = dialogs.at(-1);
    if (dialog) {
      if (typeof dialog.requestClose === 'function') dialog.requestClose();
      else if (dialog.dispatchEvent(new Event('cancel', { cancelable: true }))) dialog.close();
      return true;
    }
    return closePicker(true) || Boolean(hideNavigation?.());
  }

  function setupStockSearch() {
    const menu = picker.querySelector('.cached-menu');
    const search = menu.querySelector('#cached-search');
    const trigger = picker.querySelector('summary');
    trigger.setAttribute('aria-label', '搜股 / 切换');
    signal.addEventListener('abort', () => trigger.removeAttribute('aria-label'));
    const heading = document.createElement('div');
    heading.className = 'mobile-picker-head';
    const title = document.createElement('strong');
    title.textContent = '我的股票';
    const dismiss = button('关闭', 'mobile-picker-close');
    dismiss.onclick = () => closePicker(true);
    heading.append(title, dismiss);
    menu.prepend(heading);
    nodes.push(heading);
    // The desktop toggle handler focuses the search box even for list browsing.
    picker.addEventListener('toggle', () => {
      if (!picker.open) return;
      search.inert = true;
      requestAnimationFrame(() => {
        search.inert = false;
        const groups = menu.querySelector('#stock-groups');
        const active = groups.querySelector('[aria-pressed="true"]');
        if (active) {
          const item = active.getBoundingClientRect(), box = groups.getBoundingClientRect();
          if (item.right > box.right || item.left < box.left) groups.scrollLeft += item.left - box.left - 12;
          if (item.bottom > box.bottom || item.top < box.top) groups.scrollTop += item.top - box.top;
        }
      });
    }, { capture: true, signal });
    const form = document.getElementById('stock-lookup');
    const lookup = form?.closest('.lookup');
    const refresh = form?.querySelector('#refresh');
    const updated = document.getElementById('updated')?.parentElement;
    if (!lookup || !refresh || !updated) return;
    const data = document.createElement('details');
    data.className = 'mobile-data';
    const summary = document.createElement('summary');
    summary.textContent = '数据与刷新';
    updated.before(data);
    data.append(summary, updated, refresh);
    nodes.push(data);
    const home = lookup.parentElement;
    home.classList.add('mobile-lookup-home');
    const toggle = button('查其他股票', 'mobile-lookup-toggle');
    heading.insertBefore(toggle, dismiss);
    heading.after(lookup);
    const mode = active => {
      menu.classList.toggle('mobile-query', active);
      title.textContent = active ? '按名称或代码查询' : '我的股票';
      toggle.textContent = active ? '返回列表' : '查其他股票';
      toggle.setAttribute('aria-expanded', String(active));
      if (active) {
        const input = form.querySelector('#code');
        input.value = search.value.trim();
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
      }
    };
    toggle.onclick = () => mode(!menu.classList.contains('mobile-query'));
    picker.addEventListener('toggle', () => { if (!picker.open) mode(false); }, { signal });
    signal.addEventListener('abort', () => {
      mode(false);
      home.classList.remove('mobile-lookup-home');
      home.append(lookup);
      form.querySelector('#full-audit').before(refresh);
      data.before(updated);
    });
  }

  function setupNavigation() {
    const views = sidebar.querySelector('.research-tabs');
    if (!views) throw new Error('缺少研究导航');
    const routes = [
      ['个股', views.querySelector('#trend-tab, [data-view="trend"]')],
      ['持仓', views.querySelector('a[href="/portfolio"]')],
      ['指数', views.querySelector('a[href="/indices"]')],
    ].filter(([, action]) => action && !action.hidden);
    const bar = document.createElement('nav');
    bar.className = 'mobile-nav';
    bar.id = 'mobile-navigation';
    const handle = button('导航', 'mobile-nav-handle');
    handle.setAttribute('aria-controls', bar.id);
    const showNavigation = open => {
      bar.hidden = !open;
      handle.hidden = open;
      handle.setAttribute('aria-expanded', String(open));
    };
    hideNavigation = () => {
      if (bar.hidden) return false;
      showNavigation(false);
      return true;
    };
    showNavigation(false);
    handle.onclick = () => showNavigation(true);
    document.addEventListener('pointerdown', event => {
      if (!bar.contains(event.target)) hideNavigation();
    }, { signal, passive: true });
    bar.addEventListener('click', hideNavigation, { signal });
    window.addEventListener('scroll', hideNavigation, { signal, passive: true });
    nodes.push(handle);
    document.body.append(handle);
    bar.setAttribute('aria-label', '主要页面');
    const current = location.pathname;
    for (const [label, action] of routes) {
      const item = action.matches('a') ? document.createElement('a') : button(label, '');
      item.textContent = label;
      if (item.matches('a')) item.href = action.href;
      else item.addEventListener('click', () => {
        closePicker(false);
        action.click();
        window.scrollTo(0, 0);
      }, { signal });
      if ((label === '个股' && current === '/') || action.getAttribute('aria-current') === 'page') {
        item.setAttribute('aria-current', 'page');
      }
      bar.append(item);
    }

    const landscape = matchMedia('(orientation: landscape)');
    const expand = button('筛选', 'mobile-expand');
    const collapse = () => expand.setAttribute('aria-expanded', 'false');
    collapse();
    expand.addEventListener('click', () => {
      expand.setAttribute('aria-expanded', String(expand.getAttribute('aria-expanded') !== 'true'));
    }, { signal });
    landscape.addEventListener('change', () => {
      collapse();
      if (document.querySelector('dialog[open]') || picker?.open ||
          document.activeElement?.matches('input, textarea, [contenteditable=true]')) return;
      const plot = [...document.querySelectorAll('.workspace-content .js-plotly-plot')].find(chart => {
        const rect = chart.getBoundingClientRect();
        return rect.width && rect.bottom > 60 && rect.top < Math.max(innerHeight, innerWidth) * .72;
      });
      if (plot) requestAnimationFrame(() => {
        const heading = plot.closest('.comparison-panel')?.querySelector('.panel-head');
        const top = (heading || plot).getBoundingClientRect().top;
        window.scrollBy(0, top);
      });
    }, { signal });
    sidebar.querySelector('.stock-sidebar-summary').after(expand);
    nodes.push(expand);

    if (/\bRotationControl\/1\b/.test(navigator.userAgent)) {
      const orientation = button('方向', 'mobile-orientation');
      orientation.setAttribute('aria-haspopup', 'dialog');
      const sheet = document.createElement('dialog');
      sheet.className = 'mobile-drawer mobile-directions';
      sheet.setAttribute('aria-label', '屏幕方向');
      const heading = document.createElement('header');
      const title = document.createElement('h2');
      title.textContent = '屏幕方向';
      const cancel = button('关闭', '');
      cancel.onclick = () => sheet.close();
      heading.append(title, cancel);
      sheet.append(heading);
      for (const [key, label] of [['system', '跟随系统'], ['portrait', '竖屏'], ['landscape', '横屏']]) {
        const option = button(label, '');
        option.dataset.mode = key;
        option.onclick = () => {
          sheet.close();
          location.href = 'investment-orientation:' + key;
        };
        sheet.append(option);
      }
      orientation.onclick = () => {
        for (const option of sheet.querySelectorAll('[data-mode]')) {
          option.setAttribute('aria-pressed', String(option.dataset.mode === (root.dataset.direction || 'system')));
        }
        sheet.showModal();
      };
      bar.append(orientation);
      document.body.append(sheet);
      nodes.push(sheet);
    }
    more = button('更多', 'mobile-more');
    more.setAttribute('aria-haspopup', 'dialog');
    more.setAttribute('aria-expanded', 'false');
    bar.append(more);
    drawer = document.createElement('dialog');
    drawer.className = 'mobile-drawer';
    drawer.setAttribute('aria-labelledby', 'mobile-drawer-title');
    const header = document.createElement('header');
    const title = document.createElement('h2');
    title.id = 'mobile-drawer-title';
    title.textContent = '研究导航';
    const close = button('关闭', '');
    close.addEventListener('click', () => drawer.close(), { signal });
    header.append(title, close);
    const menu = document.createElement('nav');
    menu.className = 'mobile-drawer-links';
    menu.setAttribute('aria-label', '研究视图和会话');
    drawer.append(header, menu);

    more.addEventListener('click', () => {
      closePicker(false);
      const available = document.querySelectorAll('.stock-sidebar .research-tabs > :is(button,a), .stock-sidebar a[href="/nas/account"], #notes-floating button');
      menu.replaceChildren(...[...available].filter(action => !action.closest('[hidden]')).map(action => {
        const item = action.matches('a') ? document.createElement('a') : button(action.textContent, '');
        item.textContent = action.textContent;
        if (item.matches('a')) item.href = action.href;
        if (action.matches('[aria-selected="true"], [aria-current="page"]')) {
          item.setAttribute('aria-current', item.matches('a') ? 'page' : 'true');
        }
        item.addEventListener('click', () => {
          drawer.close();
          if (item.matches('button') && action.isConnected && !action.closest('[hidden]')) {
            action.click();
            if (views.contains(action)) window.scrollTo(0, 0);
          }
        });
        return item;
      }));
      drawer.showModal();
      more.setAttribute('aria-expanded', 'true');
    }, { signal });
    drawer.addEventListener('close', () => more.setAttribute('aria-expanded', 'false'), { signal });
    drawer.addEventListener('click', event => {
      if (event.target !== drawer) return;
      const bounds = drawer.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) drawer.close();
    }, { signal });
    nodes.push(bar, drawer);
    document.body.append(bar, drawer);

    if (picker) {
      setupStockSearch();
      curtain = button('关闭股票选择', 'mobile-picker-curtain');
      curtain.hidden = true;
      picker.before(curtain);
      nodes.push(curtain);
      curtain.addEventListener('click', () => closePicker(true), { signal });
      const syncPicker = () => {
        curtain.hidden = !picker.open;
        if (workspace) workspace.inert = picker.open;
      };
      picker.addEventListener('toggle', syncPicker, { signal });
      syncPicker();
    }

  }

  function fitPlot(chart) {
    if (!chart.isConnected || !chart.clientWidth || !chart._fullLayout || !chart.layout) return;
    const layout = chart.layout;
    const trend = chart.classList.contains('trend-chart');
    const changes = {};
    const set = (path, value) => {
      const current = path.split('.').reduce((obj, key) => obj?.[key], layout);
      if (current !== value) changes[path] = value;
    };
    set('dragmode', false);
    if (chart.matches('#financing-chart, #valuation-chart') && chart._fullLayout.xaxis?.type === 'date') {
      const [first, last] = chart._fullLayout.xaxis.range.map(Date.parse);
      const months = Math.round((last - first) / (30.44 * 86400000));
      const slots = Math.max(2, Math.floor((chart.clientWidth - 100) / 55) - 1);
      if (months > 0) {
        const step = [2, 3, 4, 6, 12, 18, 24, 36, 48, 60].find(n => months <= slots * n);
        set('xaxis.dtick', 'M' + (step || 60));
        set('xaxis.tickangle', 0);
        set('xaxis.ticklabelstandoff', 5);
        set('xaxis.tickfont.size', 11);
      }
    }
    for (const key of Object.keys(chart._fullLayout)) {
      if (/^[xy]axis\d*$/.test(key) && !chart._fullLayout[key].fixedrange) {
        set(key + '.fixedrange', true);
      }
    }
    if (trend || chart.matches('#chart, #valuation-chart, .chip-chart, #sw-chart')) {
      const axes = Object.keys(layout).filter(key => /^yaxis\d*$/.test(key));
      set('margin.l', 42);
      set('margin.r', axes.length > 1 ? 46 + 52 * (axes.length - 2) : 14);
      for (const axis of axes) {
        set(axis + '.tickfont.size', 11);
        if (typeof layout[axis].title === 'string') {
          set(axis + '.title', { text: layout[axis].title, font: { size: 11 }, standoff: 3 });
          continue;
        }
        set(axis + '.title.font.size', 11);
        set(axis + '.title.standoff', 3);
      }
      if (trend) {
        if (layout.yaxis3) set('yaxis3.shift', 52);
        set('margin.t', 40);
        set('margin.b', 30);
        set('legend.y', 1.03);
        set('legend.yanchor', 'bottom');
        set('legend.font.size', 11);
        set('xaxis.tickfont.size', 11);
      }
    }
    if (Object.keys(changes).length) window.Plotly.relayout(chart, changes);
  }

  function fold(element, label, explanation, ...others) {
    const panel = document.createElement('details');
    panel.className = explanation ? 'mobile-explanation' : 'mobile-chart-controls';
    const summary = document.createElement('summary');
    summary.textContent = label;
    panel.append(summary);
    element.before(panel);
    panel.append(element, ...others);
    disclosures.push([panel, element, ...others]);
  }

  // The statement renderer replaces the grid on each report/period change.
  // Keep each existing metric and its corresponding source section together.
  function splitMetrics(grid) {
    for (const pair of grid.querySelectorAll('.fs-metric-pair')) {
      const extra = pair.querySelector('.fs-metric-extra');
      const details = pair.querySelector('.fs-card-source');
      const sources = details?.querySelectorAll(':scope > .fs-source-item');
      if (!extra || sources?.length !== 2) continue;
      const single = document.createElement('div');
      single.className = 'fs-metric mobile-split-metric';
      const info = details.cloneNode(false);
      info.append(details.querySelector('summary').cloneNode(true), sources[1]);
      extra.className = 'fs-metric-main';
      single.append(extra, info);
      pair.classList.remove('fs-metric-pair');
      pair.after(single);
    }
  }

  function setupResearchContent() {
    const price = document.getElementById('valuation-price-overlay');
    const overlay = price?.closest('.valuation-overlay-actions') || price;
    const filters = overlay?.previousElementSibling;
    if (filters?.matches('.valuation-filters')) {
      filters.append(overlay);
      signal.addEventListener('abort', () => (filters.closest('.mobile-chart-controls') || filters)
        .after(price.closest('.valuation-overlay-actions') || price));
    }
    for (const note of document.querySelectorAll('.chip-panel > .chip-table-wrap + p.note')) {
      const source = note.nextElementSibling;
      fold(note, '说明', true, ...(source?.matches('p.note') ? [source] : []));
    }
    const metrics = document.getElementById('fs-metrics');
    if (metrics) splitMetrics(metrics);
    signal.addEventListener('abort', () => {
      for (const card of document.querySelectorAll('.mobile-split-metric')) {
        const pair = card.previousElementSibling;
        const extra = card.firstElementChild;
        extra.className = 'fs-metric-extra';
        pair.classList.add('fs-metric-pair');
        pair.lastElementChild.before(extra);
        pair.lastElementChild.append(card.querySelector('.fs-source-item'));
        card.remove();
      }
    });
    const tabs = document.getElementById('metric-tabs');
    const metricGroup = tabs?.closest('.valuation-controls');
    if (metricGroup) {
      metricGroup.before(tabs);
      signal.addEventListener('abort', () => metricGroup.prepend(tabs));
    }
    for (const filters of document.querySelectorAll('.industry-filter-details[open]')) {
      filters.open = false;
      signal.addEventListener('abort', () => { filters.open = true; });
    }
    for (const [selector, label] of [
      ['#trend-controls-mount', '图表指标与区间'],
      ['#trend-panel .valuation-filters', '估值口径、区间与叠加'],
      ['#ix-overview .valuation-controls', '估值口径与区间'],
      ['.congestion-panel > .panel-head > .controls', '叠加指数与区间'],
      ['.chip-controls', '图表指标与区间'],
      ['.performance-controls', '证券范围与收益口径'],
      ['.sw-trend-toggles', '趋势指标'],
      ['#fs-history .fs-controls, #fs-cash-detail .fs-controls', '历史区间与口径'],
      ['.trend-filters', '图表指标与区间'],
    ]) {
      document.querySelectorAll(selector).forEach(element => fold(element, label, false));
    }
    for (const [selector, label] of [
      ['.valuation-summary', '分位解读与比较'],
      ['#trend-history-footer', '历史数据说明'],
      ['#valuation-note, #fs-history-note, #fs-chart-note, #sw-chart-note', '查看图表说明'],
      ['#chart-subtitle, .valuation-panel > .panel-head > p', '指标说明'],
    ]) {
      document.querySelectorAll(selector).forEach(element => fold(element, label, true));
    }

    const charts = new Set();
    const scrollRegions = new Set();
    const sizes = new WeakMap();
    const listeners = new Map();
    function detach(chart) {
      if (!listeners.has(chart)) return;
      chart.removeListener?.('plotly_afterplot', listeners.get(chart));
      listeners.delete(chart);
    }
    signal.addEventListener('abort', () => listeners.forEach((_, chart) => detach(chart)));
    const selector = '.js-plotly-plot, .fs-table-scroll, .bs-table-scroll';
    let lastChart = null;
    let touchStart = null;
    chartObserver = new ResizeObserver(entries => {
      for (const { target, contentRect } of entries) {
        const width = contentRect.width;
        if (target.matches('.js-plotly-plot')) {
          if (target.on && !listeners.has(target)) {
            const fitted = () => requestAnimationFrame(() => {
              if (!signal.aborted) fitPlot(target);
            });
            target.on('plotly_afterplot', fitted);
            listeners.set(target, fitted);
          }
          const size = width + ':' + contentRect.height;
          if (width && target._fullLayout && sizes.get(target) !== size) {
            sizes.set(target, size);
            window.Plotly?.Plots.resize(target).then(() => fitPlot(target)).catch(() => {});
          }
        } else {
          let hint = target.previousElementSibling;
          if (!hint?.matches('.mobile-scroll-hint')) {
            hint = document.createElement('p');
            hint.className = 'mobile-scroll-hint';
            hint.textContent = '左右滑动查看完整报表';
            target.before(hint);
            nodes.push(hint);
          }
          hint.hidden = !width || target.scrollWidth <= width + 1;
        }
      }
    });

    const register = element => {
      const group = element.matches('.js-plotly-plot') ? charts : scrollRegions;
      if (group.has(element)) return;
      group.add(element);
      chartObserver.observe(element);
    };
    const scan = node => {
      if (!(node instanceof Element)) return;
      if (node.closest('.plot-container')) return;
      if (node.matches(selector)) register(node);
      node.querySelectorAll(selector).forEach(register);
    };
    scan(document.body);
    contentObserver = new MutationObserver(records => {
      for (const group of [charts, scrollRegions]) {
        for (const element of group) {
          if (!element.isConnected) {
            detach(element);
            chartObserver.unobserve(element);
            group.delete(element);
          }
        }
      }
      for (const record of records) {
        if (record.target.id === 'fs-metrics' && record.target.querySelector('.fs-metric-pair')) {
          splitMetrics(record.target);
        }
        record.addedNodes.forEach(scan);
        if (record.addedNodes.length && record.target.matches?.('.fs-table-scroll, .bs-table-scroll')) {
          chartObserver.unobserve(record.target);
          chartObserver.observe(record.target);
        }
        if (record.target.matches?.('.js-plotly-plot')) register(record.target);
      }
    });
    contentObserver.observe(document.body, { childList: true, subtree: true });

    // Plotly installs a non-passive touch handler on its drag layer. Let the
    // browser scroll normally and handle stationary taps separately below.
    document.addEventListener('touchstart', event => {
      if (event.target.closest('.js-plotly-plot .drag')) event.stopPropagation();
    }, { signal, capture: true, passive: true });
    document.addEventListener('pointerdown', event => {
      if (event.pointerType !== 'touch') return;
      const target = event.target.closest('.drag');
      // Avoid sending a synthetic mouse hover into the newly opened history dialog.
      if (target?.closest('#fs-chart') && event.cancelable) event.preventDefault();
      touchStart = target ? { target, x: event.clientX, y: event.clientY, pointer: event.pointerId } : null;
      if (!target && lastChart) {
        window.Plotly?.Fx.unhover(lastChart);
        lastChart = null;
      }
    }, { signal, passive: false });
    document.addEventListener('pointercancel', () => { touchStart = null; }, { signal, passive: true });
    document.addEventListener('pointerup', event => {
      const start = touchStart;
      touchStart = null;
      if (!start || start.pointer !== event.pointerId ||
          Math.hypot(event.clientX - start.x, event.clientY - start.y) > 8) return;
      const chart = start.target.closest('.js-plotly-plot');
      if (!chart) return;
      if (chart.id === 'fs-chart' && chart.emit) {
        const bars = chart.querySelectorAll('.barlayer .point path, .waterfalllayer .point path');
        for (const [index, bar] of bars.entries()) {
          const rect = bar.getBoundingClientRect();
          if (event.clientX < rect.left || event.clientX > rect.right ||
              event.clientY < rect.top - 3 || event.clientY > rect.bottom + 3) continue;
          const pointNumber = bar.parentElement.__data__?.i ?? index;
          chart.emit('plotly_click', { points: [{ pointNumber, curveNumber: 0 }], event });
          return;
        }
      }
      if (lastChart && lastChart !== chart) window.Plotly?.Fx.unhover(lastChart);
      lastChart = chart;
      start.target.dispatchEvent(new MouseEvent('mousemove', {
        bubbles: true, clientX: event.clientX, clientY: event.clientY,
      }));
    }, { signal, passive: true });
  }

  function release() {
    root.removeAttribute('data-mobile-layout');
    if (!sidebar) root.removeAttribute('data-research-theme');
    root.style.removeProperty('--mobile-height');
    root.style.removeProperty('--mobile-top');
    root.style.removeProperty('--mobile-keyboard');
    delete window.closeInvestmentMobileOverlay;
    events.abort();
    chartObserver?.disconnect();
    contentObserver?.disconnect();
    closePicker(false);
    if (workspace) workspace.inert = false;
    disclosures.forEach(([panel, ...controls]) => panel.replaceWith(...controls));
    nodes.forEach(node => node.remove());
  }

  try {
    if (sidebar) setupNavigation();
    else {
      let theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
      try { theme = localStorage.getItem('research-theme') ?? theme; } catch {}
      root.dataset.researchTheme = theme === 'light' ? 'light' : 'dark';
    }
    root.dataset.mobileLayout = /\bInvestmentResearchAndroid\/1\b/.test(navigator.userAgent) ? 'app' : 'browser';
    window.closeInvestmentMobileOverlay = closeOverlay;
    const viewport = window.visualViewport;
    const syncViewport = () => {
      if (!viewport || viewport.scale !== 1) return;
      const keyboard = Math.max(0, innerHeight - viewport.height - viewport.offsetTop);
      root.style.setProperty('--mobile-height', `${viewport.height}px`);
      root.style.setProperty('--mobile-top', `${viewport.offsetTop}px`);
      root.style.setProperty('--mobile-keyboard', `${keyboard}px`);
    };
    viewport?.addEventListener('resize', syncViewport, { signal });
    viewport?.addEventListener('scroll', syncViewport, { signal });
    syncViewport();
    setupResearchContent();
    window.addEventListener('pagehide', event => { if (!event.persisted) release(); }, { signal });
  } catch (error) {
    release();
    console.error('无法启用手机布局', error);
  }
})();
