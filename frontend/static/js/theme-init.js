(function () {
  var s = localStorage.getItem('sempkm_theme');
  var t = 'light';
  if (s === 'dark') {
    t = 'dark';
  } else if (s === 'system' || !s) {
    t = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.setAttribute('data-theme', t);
  document.documentElement.classList.add('no-transition');
})();
