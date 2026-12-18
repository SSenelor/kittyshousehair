// Confirmation prompts without inline handlers (keeps the Content-Security-Policy strict).
document.addEventListener('submit', function (e) {
  var msg = e.target.getAttribute && e.target.getAttribute('data-confirm');
  if (msg && !window.confirm(msg)) { e.preventDefault(); }
}, true);
document.addEventListener('click', function (e) {
  var el = e.target.closest ? e.target.closest('button[data-confirm], a[data-confirm]') : null;
  if (el && el.tagName === 'BUTTON' && !window.confirm(el.getAttribute('data-confirm'))) { e.preventDefault(); }
}, true);
