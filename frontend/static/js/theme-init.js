(function () {
  var s = localStorage.getItem('sempkm_theme');
  var t = 'light';
  if (s === 'dark') {
    t = 'dark';
  } else if (s === 'system' || !s) {
    t = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', t);

  var a = localStorage.getItem('sempkm_aesthetic') || 'studio';
  if (a !== 'studio' && a !== 'ide' && a !== 'editorial') {
    a = 'studio';
  }
  document.documentElement.setAttribute('data-aesthetic', a);
  document.documentElement.classList.add('no-transition');
})();
