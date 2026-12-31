/* Dismiss modal dialogs through their existing cancel and close handlers. */
(() => {
  let pressedDialog = null;

  function backdropAt(event) {
    const dialog = event.target;
    if (!(dialog instanceof HTMLDialogElement) || !dialog.matches(':modal')) return null;
    const { left, right, top, bottom } = dialog.getBoundingClientRect();
    return event.clientX < left || event.clientX >= right ||
      event.clientY < top || event.clientY >= bottom ? dialog : null;
  }

  document.addEventListener('pointerdown', event => {
    if (event.isPrimary) pressedDialog = event.button === 0 ? backdropAt(event) : null;
  }, true);
  document.addEventListener('pointerup', event => {
    if (event.isPrimary && pressedDialog !== backdropAt(event)) pressedDialog = null;
  }, true);
  document.addEventListener('pointercancel', event => {
    if (event.isPrimary) pressedDialog = null;
  }, true);
  document.addEventListener('click', event => {
    const dialog = pressedDialog;
    pressedDialog = null;
    if (!dialog || dialog !== backdropAt(event)) return;
    if (typeof dialog.requestClose === 'function') dialog.requestClose();
    else if (dialog.dispatchEvent(new Event('cancel', { cancelable:true }))) dialog.close();
  }, true);
})();
