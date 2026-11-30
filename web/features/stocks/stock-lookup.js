/* Name/code lookup uses only local stock data. */
(() => {
  'use strict';
  const form = document.getElementById('stock-lookup');
  const input = document.getElementById('code');
  const button = form.querySelector('button[type="submit"]');
  const status = document.getElementById('stock-lookup-status');
  const candidates = document.getElementById('stock-lookup-candidates');
  let activeRequest;

  function showStatus(message) {
    status.textContent = message;
    status.hidden = !message;
  }

  function clearCandidates() {
    candidates.replaceChildren();
    candidates.hidden = true;
  }

  input.addEventListener('input', () => {
    activeRequest?.abort();
    activeRequest = null;
    button.disabled = false;
    showStatus('');
    clearCandidates();
  });

  async function lookup(query, trigger) {
    if (activeRequest) return;
    const original = input.value;
    const request = new AbortController();
    activeRequest = request;
    button.disabled = true;
    clearCandidates();
    showStatus('正在查询本地数据…');
    try {
      const response = await fetch('/api/stock-collection?' + new URLSearchParams({code:query, lookup:'1'}),
        {cache:'no-store', signal:request.signal});
      const result = await response.json();
      if (activeRequest !== request || input.value !== original) return;
      if (!response.ok) throw new Error(result.error || '读取状态失败');
      if (Array.isArray(result.candidates)) {
        for (const stock of result.candidates) {
          const choice = document.createElement('button');
          choice.type = 'button';
          choice.textContent = `${stock.name} · ${stock.code} · ${stock.exchange === 'hk' ? '港股' : 'A 股'}`;
          choice.addEventListener('click', () => {
            input.value = stock.code;
            lookup(stock.code, button);
          });
          candidates.append(choice);
        }
        candidates.hidden = !result.candidates.length;
        showStatus(!result.candidates.length ? '本地没有匹配的股票，请输入股票代码。'
          : result.more ? '匹配较多，显示前 20 只，请选择或输入更完整的名称。' : '请选择要查看的股票。');
        return;
      }
      if (!/^[0-9]{5,6}$/.test(result.code) || typeof result.has_stock_data !== 'boolean') {
        throw new Error('查询结果无效');
      }
      if (result.has_stock_data) {
        window.location.assign('/?' + new URLSearchParams({code:result.code}));
      } else if (result.exchange === 'hk') {
        if (window.confirm('打开港股个股分析并首次采集 ' + result.code + '？')) {
          window.location.assign('/?' + new URLSearchParams({code:result.code}));
        }
      } else {
        window.openIndustryCompanyPreview(result.code, [{code:result.code}], 'ttm', trigger);
      }
      showStatus('');
    } catch (error) {
      if (activeRequest === request) showStatus('查询失败：' + error.message);
    } finally {
      if (activeRequest === request) {
        activeRequest = null;
        button.disabled = false;
      }
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    lookup(input.value.trim(), button);
  });
})();
