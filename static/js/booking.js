(function () {
  // Show/hide home-service fields
  var home = document.getElementById('home-fields');
  if (home) {
    document.querySelectorAll('input[name="location"]').forEach(function (r) {
      r.addEventListener('change', function () { home.hidden = (document.querySelector('input[name="location"]:checked').value !== 'HOME'); });
    });
    var btn = document.getElementById('use-location'), status = document.getElementById('pin-status');
    if (btn) btn.addEventListener('click', function () {
      if (!navigator.geolocation) { status.textContent = 'Your browser cannot share location. You can paste a Google Maps link instead.'; return; }
      status.textContent = 'Finding your location...';
      navigator.geolocation.getCurrentPosition(function (p) {
        document.getElementById('id_home_lat').value = p.coords.latitude.toFixed(6);
        document.getElementById('id_home_lng').value = p.coords.longitude.toFixed(6);
        status.textContent = 'Location pin saved.';
      }, function () { status.textContent = 'Could not get your location. You can paste a Google Maps link instead.'; }, { timeout: 10000 });
    });
  }
  // Prevent double submits (the server also guards against them)
  document.querySelectorAll('[data-once], [data-once-text]').forEach(function (b) {
    b.form.addEventListener('submit', function () { b.disabled = true; b.textContent = b.dataset.onceText || 'Reserving your slot...'; });
  });
  // Hold countdown
  var box = document.querySelector('.hold-box'), out = document.getElementById('countdown');
  if (box && out) {
    var end = new Date(box.dataset.expires).getTime();
    (function tick() {
      var s = Math.max(0, Math.floor((end - Date.now()) / 1000));
      out.textContent = Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2);
      if (s > 0) setTimeout(tick, 1000); else location.reload();
    })();
  }
})();
