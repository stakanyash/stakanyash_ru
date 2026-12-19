/* Loads the public SPA entry. All route data is fetched by app.js. */
(() => {
  const current = document.currentScript;
  const base = current && current.src ? current.src : `${location.origin}/scripts/bootstrap.js`;
  const appUrl = new URL('app.js?v=20261219-releases1', base).href;
  if (document.body.dataset.page === 'project' && !document.body.dataset.project) {
    document.body.dataset.project = new URLSearchParams(location.search).get('id') || '';
  }
  const script = document.createElement('script');
  script.src = appUrl;
  document.body.appendChild(script);
})();
