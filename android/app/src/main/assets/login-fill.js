// The native side sends the password only through a document-bound private port.
((expected, ticket) => {
  const target = () => {
    if (window !== top || location.href !== expected || !isSecureContext ||
        document.visibilityState !== 'visible' || document.forms.length !== 1) return null;
    const form = document.forms[0];
    const input = form.querySelector('input#password[type=password][name=password]');
    if (form.action !== expected || form.method !== 'post' || form.target ||
        !input || input.form !== form || input.disabled || input.readOnly ||
        !input.getClientRects().length || document.querySelector('[formaction]')) return null;
    return input;
  };
  const input = target();
  if (!input) return false;
  const receive = event => {
    if (event.data !== ticket || event.ports.length !== 1) return;
    window.removeEventListener('message', receive);
    const port = event.ports[0];
    if (target() !== input) return port.close();
    port.onmessage = ({data}) => {
      if (target() !== input || typeof data !== 'string' || !data || data.length > 512) {
        port.close();
        return;
      }
      input.value = data;
      const clear = () => {
        input.value = '';
        detach();
      };
      const detach = () => {
        window.removeEventListener('pagehide', clear);
        document.removeEventListener('visibilitychange', clear);
        input.removeEventListener('investment-clear-fill', clear);
        input.removeEventListener('input', detach);
      };
      window.addEventListener('pagehide', clear);
      document.addEventListener('visibilitychange', clear);
      input.addEventListener('investment-clear-fill', clear);
      input.addEventListener('input', detach);
      port.postMessage('filled');
      port.close();
    };
    port.postMessage('ready');
  };
  window.addEventListener('message', receive);
  setTimeout(() => window.removeEventListener('message', receive), 5000);
  return true;
})
