(() => {
  const root = document.documentElement;
  const preference = 'research-theme';
  let mode = 'dark';
  try {
    if (localStorage.getItem(preference) === 'light') mode = 'light';
  } catch {}
  root.dataset.researchTheme = mode;

  const charts = new Map();
  const colorPattern = /^(#[0-9a-f]{3,8}|rgba?\([\d., %]+\)|white|black)$/i;
  const colorKey = /color$/i;
  const tooltipMarkup = /(style="color:)(#[0-9a-f]{6})(?=")/gi;
  const layoutText = /^(?:title|text|hovertemplate)$/;

  function palette() {
    const css = getComputedStyle(root);
    return role => css.getPropertyValue('--light-' + role).trim();
  }

  function lightColor(value, path, read, yellowLine = false) {
    if (typeof value !== 'string' || !colorPattern.test(value)) return value;
    const hex = value.toLowerCase().replace(/^white$/, '#ffffff').replace(/^black$/, '#000000');
    let alpha = '1';
    let rgb;
    if (hex.startsWith('#')) {
      const digits = hex.slice(1);
      const expanded = digits.length <= 4 ? [...digits].map(digit => digit.repeat(2)).join('') : digits;
      if (![6, 8].includes(expanded.length)) return value;
      rgb = [0, 2, 4].map(offset => parseInt(expanded.slice(offset, offset + 2), 16));
      if (expanded.length === 8) alpha = String(parseInt(expanded.slice(6), 16) / 255);
    } else {
      if (hex.includes('%')) return value;
      const channels = hex.match(/[\d.]+/g);
      rgb = channels.slice(0, 3).map(Number);
      alpha = channels[3] ?? '1';
    }
    if (Number(alpha) === 0) return value;
    const [r, g, b] = rgb;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    const saturation = max - min;
    const grid = /(?:gridcolor|zerolinecolor)$/.test(path);
    const surface = /(?:bgcolor|fillcolor)$/.test(path);
    let role = 'accent';
    if (yellowLine && hex === '#f4d35e') role = 'yellow-line';
    else if (hex === '#8ecb49') role = 'down';
    else if (grid) role = 'line';
    else if (surface && (max < 105 || saturation < 24)) role = /bgcolor$/.test(path) ? 'panel' : 'control';
    else if (/bordercolor$/.test(path) && max < 145) role = 'border';
    else if (!surface && saturation < 40) role = max > 195 ? 'ink' : 'muted';
    else if (r > b + 27 && g > b + 65 && r - g < 55) role = 'warm';
    else if (r > b + 20 && r > g + 26) role = b > g + 4 ? 'red' : 'up';
    else if (g > r + 24 && g > b + 12) role = 'down';
    else if (b > g + 15 && b - g > (g - r) / 2) role = r > g + 6 ? 'purple' : 'blue';
    const light = read(role);
    if (alpha === '1' || !light.startsWith('#')) return light;
    return 'rgba(' + [1, 3, 5].map(offset => parseInt(light.slice(offset, offset + 2), 16)).join(',') + ',' + alpha + ')';
  }

  function chartStyle(source, trace, read, lightSeriesColors) {
    // Keep the original style for the dark view and record only color changes.
    // Plotly data and interaction state stay with the chart.
    const dark = {};
    const light = {};
    function record(path, value, transformed) {
      if (transformed === value) return;
      dark[path] = value;
      light[path] = transformed;
    }
    function recolorMarkup(value) {
      return typeof value === 'string'
        ? value.replace(tooltipMarkup, (_, start, color) => start + lightColor(color, 'font.color', read))
        : value;
    }
    function visit(object, prefix = '') {
      for (const [key, value] of Object.entries(object)) {
        const path = prefix ? prefix + '.' + key : key;
        if (colorKey.test(key)) {
          const yellowLine = trace && source.type === 'scatter' && (path === 'line.color' || path === 'marker.color' && source.mode?.includes('lines'));
          const seriesColor = trace
            ? ['line.color', 'marker.color', 'marker.line.color'].includes(path)
            : /^yaxis\d*\.(?:title\.font|tickfont)\.color$/.test(path);
          const mapColor = color => (seriesColor ? lightSeriesColors?.get(color) : undefined)
            ?? lightColor(color, path, read, yellowLine);
          const mapped = Array.isArray(value)
            ? value.map(mapColor)
            : mapColor(value);
          if (!Array.isArray(value) || mapped.some((item, i) => item !== value[i])) record(path, value, mapped);
        } else if (key === 'customdata' && trace && Array.isArray(value)) {
          const mapped = value.map(row => Array.isArray(row) ? row.map(recolorMarkup) : recolorMarkup(row));
          if (mapped.some((row, i) => Array.isArray(row) ? row.some((cell, j) => cell !== value[i][j]) : row !== value[i])) {
            record(path, value, mapped);
          }
        } else if (layoutText.test(key) && typeof value === 'string') {
          record(path, value, recolorMarkup(value));
        } else if (!trace && ['shapes', 'annotations'].includes(key) && Array.isArray(value)) {
          value.forEach((entry, i) => { if (entry) visit(entry, path + '[' + i + ']'); });
        } else if (value && typeof value === 'object' && !Array.isArray(value)) {
          visit(value, path);
        }
      }
    }
    visit(source);
    return {dark, light};
  }

  const stylePath = path => path.replace(/\[(\d+)\]/g, '.$1').split('.');

  function copyStyles(source, patch) {
    const result = {...source};
    for (const [path, value] of Object.entries(patch)) {
      const keys = stylePath(path);
      let current = result;
      for (const key of keys.slice(0, -1)) {
        current[key] = Array.isArray(current[key]) ? [...current[key]] : {...current[key]};
        current = current[key];
      }
      current[keys.at(-1)] = value;
    }
    return result;
  }

  function plot(target, traces, layout, config, lightSeriesColors) {
    const node = typeof target === 'string' ? document.getElementById(target) : target;
    for (const chart of charts.keys()) if (!chart.isConnected) charts.delete(chart);
    const read = palette();
    const layoutStyle = chartStyle(layout, false, read, lightSeriesColors);
    const traceStyles = traces.map(trace => chartStyle(trace, true, read, lightSeriesColors));
    if (!layout.hoverlabel?.bgcolor) {
      layoutStyle.dark['hoverlabel.bgcolor'] = null;
      layoutStyle.light['hoverlabel.bgcolor'] = read('panel');
    }
    if (!layout.hoverlabel?.font?.color) {
      layoutStyle.dark['hoverlabel.font.color'] = null;
      layoutStyle.light['hoverlabel.font.color'] = read('ink');
    }
    const record = {layoutStyle, traceStyles, mode};
    charts.set(node, record);
    const rendered = window.Plotly.react(target, mode === 'light'
      ? traces.map((trace, i) => copyStyles(trace, traceStyles[i].light)) : traces,
      mode === 'light' ? copyStyles(layout, layoutStyle.light) : layout, config);
    record.ready = Promise.resolve(rendered);
    return rendered;
  }

  function relayout(chart, layout) {
    const record = charts.get(chart);
    if (!record) return window.Plotly.relayout(chart, layout);
    // Some callers reuse existing Plotly shapes when adding a guide or note.
    const restored = {};
    if (mode === 'light') {
      for (const [path, value] of Object.entries(record.layoutStyle.light)) {
        if (!path.startsWith('shapes[') && !path.startsWith('annotations[')) continue;
        const current = stylePath(path).reduce((entry, key) => entry?.[key], layout);
        if (current === value) restored[path] = record.layoutStyle.dark[path];
      }
    }
    const base = copyStyles(layout, restored);
    const styles = chartStyle(base, false, palette());
    for (const key of ['shapes', 'annotations']) {
      if (!(key in layout)) continue;
      for (const theme of ['dark', 'light']) {
        for (const path of Object.keys(record.layoutStyle[theme])) {
          if (path.startsWith(key + '[')) delete record.layoutStyle[theme][path];
        }
      }
    }
    Object.assign(record.layoutStyle.dark, styles.dark);
    Object.assign(record.layoutStyle.light, styles.light);
    return window.Plotly.relayout(chart, mode === 'light' ? copyStyles(base, styles.light) : base);
  }

  let updating = Promise.resolve();
  function recolorCharts() {
    updating = updating.catch(console.error).then(async () => {
      for (const [chart, record] of charts) {
        if (!chart.isConnected) {
          charts.delete(chart);
          continue;
        }
        await record.ready;
        if (!chart.data) {
          charts.delete(chart);
          continue;
        }
        if (charts.get(chart) !== record || record.mode === mode) continue;
        const target = mode;
        for (const [index, styles] of record.traceStyles.entries()) {
          if (charts.get(chart) !== record) break;
          const changes = styles[target];
          if (chart.data[index] && Object.keys(changes).length) {
            const patch = Object.fromEntries(Object.entries(changes).map(([path, value]) => [path, [value]]));
            await window.Plotly.restyle(chart, patch, [index]);
          }
        }
        if (charts.get(chart) !== record) continue;
        await window.Plotly.relayout(chart, record.layoutStyle[target]);
        record.mode = target;
      }
    });
  }

  function setTheme(next, persist = false) {
    if (next === mode) return;
    mode = next;
    root.dataset.researchTheme = next;
    if (persist) {
      try { localStorage.setItem(preference, next); } catch {}
    }
    for (const control of document.querySelectorAll('research-theme-switch')) control.reflectTheme();
    recolorCharts();
  }

  customElements.define('research-theme-switch', class extends HTMLElement {
    connectedCallback() {
      if (!this.firstElementChild) {
        const button = document.createElement('button');
        button.type = 'button';
        button.setAttribute('aria-label', '深色主题');
        button.innerHTML = `
          <svg class="theme-sun" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <circle cx="12" cy="12" r="4"></circle>
            <path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4m0-14.2-1.4 1.4M6.3 17.7l-1.4 1.4"></path>
          </svg>
          <svg class="theme-moon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M20.9 13.3A9 9 0 0 1 10.7 3.1a9 9 0 1 0 10.2 10.2Z"></path>
          </svg>`;
        button.addEventListener('click', () => setTheme(mode === 'dark' ? 'light' : 'dark', true));
        this.append(button);
      }
      this.reflectTheme();
    }
    reflectTheme() {
      const button = this.firstElementChild;
      const dark = mode === 'dark';
      button.setAttribute('aria-pressed', String(dark));
      button.title = dark ? '切换到浅色主题' : '切换到深色主题';
    }
  });
  window.addEventListener('storage', event => {
    if (event.key === preference) setTheme(event.newValue === 'light' ? 'light' : 'dark');
  });
  window.ResearchTheme = {plot, relayout};
})();
