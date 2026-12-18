// Photo focus picker: click or drag on the photo (or use the sliders) to choose which part stays visible when cropped.
(function () {
  document.querySelectorAll('[data-focus-picker]').forEach(function (root) {
    var form = root.closest('form');
    var fx = root.querySelector('input[name$="focus_x"]'), fy = root.querySelector('input[name$="focus_y"]');
    var stage = root.querySelector('.fp-stage'), big = stage.querySelector('img'), dot = stage.querySelector('.fp-dot');
    var previews = root.querySelectorAll('.fp-preview img');
    var file = form.querySelector('input[type=file]');

    function apply() {
      var pos = fx.value + '% ' + fy.value + '%';
      previews.forEach(function (p) { p.style.objectPosition = pos; });
      dot.style.left = fx.value + '%'; dot.style.top = fy.value + '%';
    }
    function setFromEvent(e) {
      var r = big.getBoundingClientRect();
      if (!r.width || !r.height) { return; }
      fx.value = Math.round(Math.min(100, Math.max(0, (e.clientX - r.left) / r.width * 100)));
      fy.value = Math.round(Math.min(100, Math.max(0, (e.clientY - r.top) / r.height * 100)));
      apply();
    }
    var dragging = false;
    stage.addEventListener('pointerdown', function (e) { if (stage.classList.contains('empty')) { return; } dragging = true; stage.setPointerCapture(e.pointerId); setFromEvent(e); e.preventDefault(); });
    stage.addEventListener('pointermove', function (e) { if (dragging) { setFromEvent(e); } });
    stage.addEventListener('pointerup', function () { dragging = false; });
    stage.addEventListener('pointercancel', function () { dragging = false; });
    [fx, fy].forEach(function (i) { i.addEventListener('input', apply); });

    function show(src) {
      big.src = src; previews.forEach(function (p) { p.src = src; });
      stage.classList.toggle('empty', !src); apply();
    }
    if (file) {
      file.addEventListener('change', function () {
        var f = file.files && file.files[0];
        if (f && f.type.indexOf('image/') === 0) { show(URL.createObjectURL(f)); }
      });
    }
    if (big.getAttribute('src')) { stage.classList.remove('empty'); }
    apply();
  });
})();
