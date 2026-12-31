(() => {
  const { userAgent, userAgentData } = navigator;
  const app = /\bInvestmentResearchAndroid\/1\b/.test(userAgent);
  const phone = userAgentData?.mobile ?? /\biPhone\b|\bAndroid\b.*\bMobile\b/.test(userAgent);
  if ((!app && !phone) || new URLSearchParams(location.search).get('mobile') === '0') return;

  window.investmentMobileLayoutRequested = true;
  function loadLayout() {
    const style = document.createElement('link');
    style.rel = 'stylesheet';
    style.href = '/mobile.css';
    style.dataset.mobileStyles = '';
    style.onload = () => {
      const script = document.createElement('script');
      script.src = '/mobile.js';
      script.onerror = () => style.remove();
      document.head.append(script);
    };
    style.onerror = () => style.remove();
    document.head.append(style);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', loadLayout, { once:true });
  else loadLayout();
})();
