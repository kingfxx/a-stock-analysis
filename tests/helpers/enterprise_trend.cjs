const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = ['trend-view.js', 'enterprise-trend.js'].map(name =>
  fs.readFileSync(path.resolve(__dirname, '../../web/features/financials', name), 'utf8'));

function renderEnterpriseTrend(rows, keys, period, range = 'all', kinds = ['bar', 'bar', 'line']) {
  const ids = ['bar-metric', 'bar-metric-2', 'line-metric'];
  const elements = new Map();
  const makeElement = () => ({
    children: [],
    classList: {toggle() {}},
    textContent: '',
    addEventListener() {},
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; }
  });
  const getElementById = id => {
    if (!elements.has(id)) elements.set(id, makeElement());
    return elements.get(id);
  };
  for (const [i, id] of ids.entries()) {
    const control = getElementById(id);
    control.options = [{value: keys[i]}];
    const buttons = ['bar', 'line'].map(seriesMode => ({
      dataset: {seriesMode},
      getAttribute(name) { return this[name]; },
      setAttribute(name, value) { this[name] = value; }
    }));
    control.parentElement = {querySelectorAll: () => buttons};
  }
  const result = {elements, note: getElementById('chart-note')};
  const context = vm.createContext({
    document: {getElementById, createElement: makeElement, querySelectorAll: () => []},
    Plotly: {react(chart, traces, layout) { Object.assign(result, {traces, layout}); }}
  });
  context.window = context;
  for (const script of source) vm.runInContext(script, context);
  const trend = context.initEnterpriseTrend({
    state: {views: {[period]: rows}},
    savedSelections: {
      period,
      comparisonRange: range,
      metrics: Object.fromEntries(ids.map((id, i) => [id, keys[i]])),
      display: Object.fromEntries(ids.map((id, i) => [id, keys[i] ? kinds[i] : null]))
    },
    saveSelections() {}
  });
  result.render = trend.render;
  result.render();
  return result;
}

module.exports = {renderEnterpriseTrend};
