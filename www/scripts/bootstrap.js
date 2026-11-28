/* Loads database-backed project data when CMS is available; keeps static data as an offline fallback. */
(async () => {
  const current = document.currentScript;
  const appUrl = new URL('app.js?v=20261129-stages256-2', current.src).href;
  try {
    const response = await fetch('/api/projects', { cache: 'no-store' });
    if (response.ok) {
      const projects = await response.json();
      if (Array.isArray(projects)) window.WORKS = projects;
    }
  } catch (error) {
    console.info('CMS API unavailable; using bundled project catalogue.', error);
  }
  if (document.body.dataset.page === 'project' && !document.body.dataset.project) {
    document.body.dataset.project = new URLSearchParams(location.search).get('id') || '';
  }
  const script = document.createElement('script');
  script.src = appUrl;
  document.body.appendChild(script);
})();
