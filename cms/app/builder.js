/* Visual site builder for the stakanyash CMS.
 *
 * The editor works on the real public page in an iframe. The public page's
 * runtime discovers stable data-visual-id anchors and applies a validated
 * overlay document. This module only edits that document and talks to the
 * existing CMS API; it never executes user HTML/JS.
 */
(() => {
  'use strict';

  const PAGE_FALLBACK = [
    {key: 'home', label: 'Главная', paths: {ru: '/', en: '/en'}, needs_project: false},
    {key: 'catalog', label: 'Каталог проектов', paths: {ru: '/projects', en: '/en/projects'}, needs_project: false},
    {key: 'publications', label: 'Публикации', paths: {ru: '/publications', en: '/en/publications'}, needs_project: false},
    {key: 'links', label: 'Ссылки', paths: {ru: '/links', en: '/en/links'}, needs_project: false},
    {key: 'project', label: 'Страница проекта', paths: {ru: '/project', en: '/en/project'}, needs_project: true},
  ];
  const LANGS = ['ru', 'en'];
  const MODES = ['desktop', 'tablet', 'mobile'];
  const TYPE_LABELS = {
    section: 'Секция', container: 'Контейнер', row: 'Flex-контейнер',
    grid: 'Grid-контейнер', heading: 'Заголовок', text: 'Текст',
    eyebrow: 'Надзаголовок',
    button: 'Кнопка', image: 'Изображение', spacer: 'Отступ',
    divider: 'Разделитель', 'project-grid': 'Каталог проектов',
    'social-links': 'Соцсети', clone: 'Копия элемента',
  };
  const ADD_TYPES = ['section', 'container', 'row', 'grid', 'heading', 'text',
    'eyebrow', 'button', 'image', 'spacer', 'divider', 'project-grid', 'social-links'];
  const FONT_OPTIONS = [
    ['"DM Sans", system-ui, sans-serif', 'DM Sans'],
    ['"Manrope", system-ui, sans-serif', 'Manrope'],
    ['Inter, system-ui, sans-serif', 'Inter'],
    ['system-ui, sans-serif', 'System UI'],
    ['Georgia, serif', 'Georgia'],
    ['ui-monospace, monospace', 'Monospace'],
  ];
  const TEXT_ROLES = new Set(['text', 'heading', 'link', 'button']);
  const CONTAINER_TYPES = new Set(['section', 'container', 'row', 'grid']);

  const state = {
    open: false,
    pages: PAGE_FALLBACK,
    projects: [],
    page: 'home',
    lang: 'ru',
    projectId: '',
    mode: 'desktop',
    categories: [],
    doc: null,
    serverDoc: null,
    rendered: {},
    renderToken: 0,
    published: null,
    publishedVersion: 0,
    unpublished: false,
    savedStable: '',
    dirty: false,
    selectedId: null,
    tree: [],
    treeById: new Map(),
    frameReady: false,
    history: [],
    historyIndex: -1,
    lastEditKey: '',
    lastEditAt: 0,
    applyTimer: null,
    readyTimer: null,
    versions: [],
    loading: false,
  };

  const $ = selector => document.querySelector(selector);
  const $$ = selector => Array.from(document.querySelectorAll(selector));

  function he(value) {
    return String(value ?? '').replace(/[&<>"']/g, character => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[character]));
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function stable(value) {
    if (Array.isArray(value)) return `[${value.map(stable).join(',')}]`;
    if (value && typeof value === 'object') {
      return `{${Object.keys(value).sort().map(key =>
        `${JSON.stringify(key)}:${stable(value[key])}`).join(',')}}`;
    }
    return JSON.stringify(value);
  }

  function uid() {
    const bytes = new Uint8Array(10);
    if (window.crypto && typeof crypto.getRandomValues === 'function') {
      crypto.getRandomValues(bytes);
    } else {
      for (let index = 0; index < bytes.length; index += 1) {
        bytes[index] = Math.floor(Math.random() * 256);
      }
    }
    return 'custom-' + Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  }

  function emptyDoc(page = state.page, lang = state.lang) {
    return {schema: 1, page, lang, overrides: {}, custom: []};
  }

  function cleanDoc(doc) {
    const result = {
      schema: 1,
      page: state.page,
      lang: state.lang,
      overrides: {},
      custom: [],
    };
    const overrides = doc && doc.overrides && typeof doc.overrides === 'object'
      ? doc.overrides : {};
    for (const [id, override] of Object.entries(overrides)) {
      if (!override || typeof override !== 'object') continue;
      const clean = {};
      if (override.content && Object.keys(override.content).length) clean.content = override.content;
      if (override.styles && Object.keys(override.styles).length) clean.styles = override.styles;
      if (override.hidden) clean.hidden = true;
      if (override.deleted) clean.deleted = true;
      if (override.parent !== undefined && override.parent !== null && override.parent !== '') {
        clean.parent = override.parent;
      }
      if (override.order !== undefined && override.order !== null) clean.order = Number(override.order);
      if (Object.keys(clean).length) result.overrides[id] = clean;
    }
    const custom = doc && Array.isArray(doc.custom) ? doc.custom : [];
    result.custom = custom.filter(item => item && typeof item === 'object').map(item => {
      const copy = clone(item);
      if (!copy.content) copy.content = {};
      if (!copy.styles) copy.styles = {};
      copy.parent = copy.parent || 'page.main';
      copy.order = Number(copy.order) || 0;
      copy.hidden = Boolean(copy.hidden);
      return copy;
    });
    return result;
  }

  function status(message, kind = '') {
    const element = $('#vb-status');
    if (!element) return;
    element.textContent = message || '';
    element.dataset.kind = kind;
  }

  function errorMessage(error) {
    return error && error.message ? error.message : String(error || 'Неизвестная ошибка');
  }

  async function request(url, options = {}) {
    const headers = {...(options.headers || {}), Accept: 'application/json'};
    const token = typeof getCmsCsrf === 'function' ? getCmsCsrf() : (typeof csrf !== 'undefined' ? csrf : '');
    if (token) headers['X-CSRF-Token'] = token;
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    let response;
    try {
      response = await fetch(url, {
        ...options,
        headers,
        credentials: 'same-origin',
      });
    } catch (error) {
      throw new Error('Сетевая ошибка: не удалось связаться с сервером.');
    }
    let data = null;
    const type = (response.headers.get('content-type') || '').toLowerCase();
    if (type.includes('application/json')) {
      try { data = await response.json(); } catch (error) { data = null; }
    }
    if (!response.ok) {
      if (response.status === 401) {
        if (typeof show === 'function') show(false);
        if (state.open) {
          state.dirty = false;
          close();
        }
      }
      const detail = data && typeof data.detail === 'string' ? data.detail
        : data && Array.isArray(data.detail) ? data.detail.map(item => item.msg || item).join('; ')
          : `HTTP ${response.status}`;
      throw new Error(detail);
    }
    return data || {};
  }

  function pageInfo(key) {
    return state.pages.find(page => page.key === key) || PAGE_FALLBACK[0];
  }

  function pageLabel(key) {
    return pageInfo(key).label;
  }

  function iframeUrl() {
    const query = new URLSearchParams({page: state.page, lang: state.lang, edit: '1'});
    if (state.page === 'project' && state.projectId) query.set('id', state.projectId);
    return `/admin/visual-preview?${query.toString()}`;
  }

  function previewUrl() {
    const query = new URLSearchParams({page: state.page, lang: state.lang});
    if (state.page === 'project' && state.projectId) query.set('id', state.projectId);
    return `/admin/visual-preview?${query.toString()}`;
  }

  function ensureUi() {
    if ($('#vb-overlay')) return;
    const root = $('#vb-root');
    if (!root) return;
    root.innerHTML = `
<div class="vb-overlay" id="vb-overlay">
  <header class="vb-top">
    <div class="vb-brand"><span class="vb-mark">V</span><div><strong>Конструктор визуала</strong><span class="vb-sub">Редактирование реальных страниц</span></div></div>
    <div class="vb-controls">
      <label class="vb-compact">Страница<select id="vb-page"></select></label>
      <label class="vb-compact">Язык<select id="vb-lang"><option value="ru">RU</option><option value="en">EN</option></select></label>
      <label class="vb-compact hidden" id="vb-project-wrap">Проект<select id="vb-project"></select></label>
      <div class="vb-devices" role="group" aria-label="Размер экрана">
        <button type="button" data-vb-mode="desktop" class="is-active">Desktop</button>
        <button type="button" data-vb-mode="tablet">Tablet</button>
        <button type="button" data-vb-mode="mobile">Mobile</button>
      </div>
      <div class="vb-undo">
        <button type="button" id="vb-undo" title="Отменить (Ctrl+Z)" disabled>↶</button>
        <button type="button" id="vb-redo" title="Повторить (Ctrl+Shift+Z)" disabled>↷</button>
      </div>
    </div>
    <div class="vb-actions">
      <button type="button" class="secondary" id="vb-history">История</button>
      <button type="button" class="secondary" id="vb-preview">Предпросмотр</button>
      <button type="button" class="secondary" id="vb-save">Сохранить черновик</button>
      <button type="button" id="vb-publish">Опубликовать</button>
      <button type="button" class="secondary" id="vb-close">Закрыть</button>
    </div>
  </header>
  <div class="vb-status" id="vb-status" role="status" aria-live="polite"></div>
  <div class="vb-main">
    <aside class="vb-side vb-left">
      <div class="vb-side-title">Добавить элемент</div>
      <div class="vb-add-grid" id="vb-add">${ADD_TYPES.map(type =>
        `<button type="button" class="secondary" data-vb-add="${type}">${he(TYPE_LABELS[type])}</button>`).join('')}</div>
      <div class="vb-side-title">Структура страницы</div>
      <div class="vb-tree" id="vb-tree"></div>
      <div class="vb-side-title">Служебное</div>
      <div class="vb-add-grid"><button type="button" class="secondary" id="vb-discard">Сбросить черновик</button></div>
    </aside>
    <section class="vb-canvas">
      <div class="vb-stage" id="vb-stage">
        <div class="vb-frame-shell" id="vb-frame-shell"><iframe id="vb-frame" class="vb-frame is-desktop" title="Предпросмотр страницы"></iframe></div>
        <div class="vb-loading" id="vb-loading"><span class="vb-spinner"></span>Загружаю страницу…</div>
      </div>
    </section>
    <aside class="vb-side vb-right" id="vb-inspector"></aside>
  </div>
  <div class="vb-modal-backdrop hidden" id="vb-history-modal">
    <section class="vb-modal" role="dialog" aria-modal="true" aria-labelledby="vb-history-title">
      <header><h2 id="vb-history-title">История публикаций</h2><button type="button" class="secondary" id="vb-history-close">×</button></header>
      <div class="vb-history-list" id="vb-history-list"></div>
      <footer><button type="button" class="secondary" id="vb-history-cancel">Закрыть</button></footer>
    </section>
  </div>
</div>`;
    bindUi();
    renderPageOptions();
    renderProjectOptions();
  }

  function bindUi() {
    $('#vb-close').addEventListener('click', close);
    $('#vb-save').addEventListener('click', saveDraft);
    $('#vb-publish').addEventListener('click', publish);
    $('#vb-preview').addEventListener('click', preview);
    $('#vb-history').addEventListener('click', openHistory);
    $('#vb-history-close').addEventListener('click', closeHistory);
    $('#vb-history-cancel').addEventListener('click', closeHistory);
    $('#vb-history-modal').addEventListener('click', event => {
      if (event.target === $('#vb-history-modal')) closeHistory();
    });
    $('#vb-page').addEventListener('change', event => switchPage(event.target.value));
    $('#vb-lang').addEventListener('change', event => switchLang(event.target.value));
    $('#vb-project').addEventListener('change', event => {
      state.projectId = event.target.value;
      reloadFrame();
    });
    $$('#vb-overlay [data-vb-mode]').forEach(button => {
      button.addEventListener('click', () => setMode(button.dataset.vbMode));
    });
    $('#vb-undo').addEventListener('click', undo);
    $('#vb-redo').addEventListener('click', redo);
    $('#vb-discard').addEventListener('click', discardDraft);
    $('#vb-add').addEventListener('click', event => {
      const type = event.target.closest('[data-vb-add]')?.dataset.vbAdd;
      if (type) addNode(type);
    });
    $('#vb-tree').addEventListener('click', onTreeClick);
    $('#vb-inspector').addEventListener('click', onInspectorClick);
    $('#vb-inspector').addEventListener('input', onInspectorInput);
    $('#vb-inspector').addEventListener('change', onInspectorInput);
    $('#vb-history-list').addEventListener('click', onHistoryClick);
    window.addEventListener('message', onMessage);
    window.addEventListener('beforeunload', event => {
      if (!state.open || !state.dirty) return;
      event.preventDefault();
      event.returnValue = '';
    });
    document.addEventListener('keydown', event => {
      if (!state.open) return;
      if (event.key === 'Escape') {
        if (!$('#vb-history-modal').classList.contains('hidden')) closeHistory();
        return;
      }
      const command = event.ctrlKey || event.metaKey;
      if (!command) return;
      const key = event.key.toLowerCase();
      if (key === 's') {
        event.preventDefault();
        saveDraft();
      } else if (key === 'z' && !event.shiftKey) {
        if (event.target.closest('input,textarea,select')) return;
        event.preventDefault();
        undo();
      } else if ((key === 'z' && event.shiftKey) || key === 'y') {
        if (event.target.closest('input,textarea,select')) return;
        event.preventDefault();
        redo();
      }
    });
    window.addEventListener('resize', layoutFrame);
    if (window.ResizeObserver) {
      const observer = new ResizeObserver(() => layoutFrame());
      observer.observe($('#vb-stage'));
    }
  }

  function renderPageOptions() {
    const select = $('#vb-page');
    if (!select) return;
    select.innerHTML = state.pages.map(page =>
      `<option value="${he(page.key)}">${he(page.label)}</option>`).join('');
    select.value = state.page;
  }

  function renderProjectOptions() {
    const wrapper = $('#vb-project-wrap');
    const select = $('#vb-project');
    if (!wrapper || !select) return;
    const needs = pageInfo(state.page).needs_project;
    wrapper.classList.toggle('hidden', !needs);
    if (!needs) return;
    select.innerHTML = state.projects.length
      ? state.projects.map(project =>
        `<option value="${he(project.id)}">${he(project.title || project.id)}</option>`).join('')
      : '<option value="">Нет опубликованных проектов</option>';
    if (!state.projectId || !state.projects.some(project => project.id === state.projectId)) {
      state.projectId = state.projects[0]?.id || '';
    }
    select.value = state.projectId;
  }

  async function open() {
    if (state.open) return;
    if (typeof csrf === 'undefined' || !csrf) {
      if (typeof show === 'function') show(false);
      return;
    }
    ensureUi();
    state.open = true;
    document.body.classList.add('vb-open');
    $('#vb-overlay').classList.remove('hidden');
    layoutFrame();
    status('Загружаю конструктор…');
    try {
      await loadPages();
      if (!state.open) return;
      await loadProjects();
      if (!state.open) return;
      renderPageOptions();
      renderProjectOptions();
      await loadDocument();
    } catch (error) {
      status(errorMessage(error), 'error');
    }
  }

  async function loadPages() {
    try {
      const data = await request('/api/admin/visual/pages');
      if (Array.isArray(data.pages) && data.pages.length) state.pages = data.pages;
    } catch (error) {
      state.pages = PAGE_FALLBACK;
    }
    if (!state.pages.some(page => page.key === state.page)) state.page = state.pages[0].key;
  }

  async function loadProjects() {
    try {
      const response = await fetch('/api/projects', {cache: 'no-store'});
      if (response.ok) {
        const projects = await response.json();
        state.projects = Array.isArray(projects) ? projects : [];
      }
    } catch (error) {
      state.projects = [];
    }
    if (pageInfo(state.page).needs_project && !state.projects.length) {
      state.page = 'home';
      renderPageOptions();
    }
  }

  async function loadCategories() {
    try {
      const response = await fetch('/api/categories', {cache: 'no-store'});
      if (response.ok) {
        const categories = await response.json();
        state.categories = Array.isArray(categories) ? categories : [];
      }
    } catch (error) {
      state.categories = [];
    }
  }

  async function loadDocument(force = false) {
    if (state.dirty && !force && !window.confirm('Есть несохранённые изменения. Переключить страницу и потерять их?')) {
      return false;
    }
    status('Загружаю черновик…');
    const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}`);
    state.serverDoc = data.draft || emptyDoc(state.page, state.lang);
    state.published = data.published || null;
    state.rendered = data.rendered && typeof data.rendered === 'object' ? data.rendered : {};
    state.renderToken += 1;
    state.publishedVersion = Number(data.published_version) || 0;
    state.unpublished = Boolean(data.dirty);
    state.doc = clone(state.serverDoc);
    state.savedStable = stable(state.serverDoc);
    state.dirty = false;
    state.selectedId = null;
    state.history = [];
    state.historyIndex = -1;
    state.lastEditKey = '';
    state.lastEditAt = 0;
    updateUndoButtons();
    state.tree = [];
    state.treeById = new Map();
    state.frameReady = false;
    await loadCategories();
    updateDirty();
    reloadFrame();
    renderTree();
    renderInspector();
    return true;
  }

  function reloadFrame() {
    if (!state.frameReady && $('#vb-loading')) $('#vb-loading').classList.remove('hidden');
    state.frameReady = false;
    state.tree = [];
    state.treeById = new Map();
    clearTimeout(state.readyTimer);
    state.readyTimer = setTimeout(() => {
      if (!state.open || state.frameReady) return;
      $('#vb-loading')?.classList.add('hidden');
      status('Страница предпросмотра не сообщила о готовности (visual:ready). Попробуйте перезагрузить конструктор.', 'error');
    }, 15000);
    const frame = $('#vb-frame');
    if (!frame) return;
    frame.classList.remove('is-desktop', 'is-tablet', 'is-mobile');
    frame.classList.add(`is-${state.mode}`);
    layoutFrame();
    frame.src = iframeUrl();
    if ($('#vb-loading')) $('#vb-loading').classList.remove('hidden');
    status('Загружаю страницу…');
  }

  function onMessage(event) {
    if (!state.open || event.origin !== location.origin) return;
    const frame = $('#vb-frame');
    if (!frame || event.source !== frame.contentWindow) return;
    const message = event.data;
    if (!message || typeof message !== 'object') return;
    if (message.type === 'visual:ready') {
      clearTimeout(state.readyTimer);
      state.readyTimer = null;
      state.tree = Array.isArray(message.tree) ? message.tree : [];
      state.treeById = new Map(state.tree.map(node => [node.id, node]));
      state.frameReady = true;
      $('#vb-loading')?.classList.add('hidden');
      renderTree();
      renderInspector();
      if (state.doc && docHasMarkdown(cleanDoc(state.doc)) && state.dirty) refreshRendered();
      else sendApply();
      status(state.dirty ? 'Есть несохранённые изменения' : (
        state.unpublished ? 'Черновик отличается от опубликованной версии' : 'Черновик синхронизирован с публикацией'
      ));
    } else if (message.type === 'visual:select') {
      const id = message.id;
      const isCustom = id && (state.doc.custom || []).some(item => item.id === id);
      if (id && (state.treeById.has(id) || isCustom)) {
        state.selectedId = id;
        renderTree();
        renderInspector();
      }
    } else if (message.type === 'visual:move') {
      handleMove(message.id, message.parent, Number(message.order) || 0);
    }
  }

  function sendApply() {
    const frame = $('#vb-frame');
    if (!frame || !state.frameReady || !frame.contentWindow) return;
    const payload = cleanDoc(state.doc);
    if (state.rendered && Object.keys(state.rendered).length) {
      payload.rendered = state.rendered;
    }
    frame.contentWindow.postMessage({
      type: 'visual:apply',
      document: payload,
    }, location.origin);
    if (state.selectedId) {
      frame.contentWindow.postMessage({type: 'visual:select-id', id: state.selectedId}, location.origin);
    }
  }

  function scheduleApply() {
    clearTimeout(state.applyTimer);
    state.applyTimer = setTimeout(() => {
      if (state.doc && docHasMarkdown(cleanDoc(state.doc))) refreshRendered();
      else sendApply();
    }, 120);
  }

  function layoutFrame() {
    const stage = $('#vb-stage');
    const shell = $('#vb-frame-shell');
    const frame = $('#vb-frame');
    if (!stage || !shell || !frame) return;
    const dimensions = {
      desktop: [1280, 900],
      tablet: [820, 1000],
      mobile: [390, 844],
    }[state.mode] || [1280, 900];
    const availableWidth = Math.max(120, stage.clientWidth - 28);
    const availableHeight = Math.max(120, stage.clientHeight - 28);
    const scale = Math.max(0.3, Math.min(1,
      availableWidth / dimensions[0], availableHeight / dimensions[1]));
    shell.style.width = `${Math.round(dimensions[0] * scale)}px`;
    shell.style.height = `${Math.round(dimensions[1] * scale)}px`;
    frame.style.width = `${dimensions[0]}px`;
    frame.style.height = `${dimensions[1]}px`;
    frame.style.transform = `scale(${scale})`;
    frame.style.transformOrigin = 'top left';
  }

  function setMode(mode) {
    if (!MODES.includes(mode)) return;
    state.mode = mode;
    $$('#vb-overlay [data-vb-mode]').forEach(button => {
      button.classList.toggle('is-active', button.dataset.vbMode === mode);
    });
    const frame = $('#vb-frame');
    if (frame) {
      frame.classList.remove('is-desktop', 'is-tablet', 'is-mobile');
      frame.classList.add(`is-${mode}`);
    }
    layoutFrame();
    renderInspector();
  }

  function setBusy(button, busy, label) {
    if (!button) return;
    if (busy) {
      if (button.dataset.vbIdle === undefined) button.dataset.vbIdle = button.textContent;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      if (label) button.textContent = label;
    } else {
      button.disabled = false;
      button.removeAttribute('aria-busy');
      if (button.dataset.vbIdle !== undefined) {
        button.textContent = button.dataset.vbIdle;
        delete button.dataset.vbIdle;
      }
    }
  }

  function nodeFor(id) {
    if (!id) return null;
    const anchor = state.treeById.get(id);
    if (anchor) {
      const override = (state.doc.overrides && state.doc.overrides[id]) || {};
      return {
        kind: 'anchor', id, label: anchor.label, role: anchor.role,
        container: anchor.container, locked: anchor.locked,
        dynamic: anchor.dynamic, initial: anchor.initial || {},
        override, styles: override.styles || {}, content: override.content || {},
        hidden: Boolean(override.hidden), deleted: Boolean(override.deleted),
        parent: override.parent ?? anchor.parent, order: override.order ?? anchor.order,
      };
    }
    const custom = (state.doc.custom || []).find(item => item.id === id);
    if (custom) {
      return {
        kind: 'custom', id, label: customLabel(custom), role: custom.type,
        container: CONTAINER_TYPES.has(custom.type), locked: false,
        dynamic: ['project-grid', 'social-links', 'clone'].includes(custom.type),
        initial: {}, custom, styles: custom.styles || {}, content: custom.content || {},
        hidden: Boolean(custom.hidden), deleted: false,
        parent: custom.parent || 'page.main', order: Number(custom.order) || 0,
      };
    }
    return null;
  }

  function customLabel(custom) {
    if (!custom) return 'Элемент';
    if (custom.type === 'heading' || custom.type === 'text' ||
        custom.type === 'eyebrow' || custom.type === 'button') {
      return String(custom.content?.text || '').trim().slice(0, 48) || TYPE_LABELS[custom.type];
    }
    if (custom.type === 'image') return custom.content?.alt || TYPE_LABELS.image;
    return TYPE_LABELS[custom.type] || custom.type;
  }

  function ensureOverride(id) {
    if (!state.doc.overrides) state.doc.overrides = {};
    if (!state.doc.overrides[id]) state.doc.overrides[id] = {};
    return state.doc.overrides[id];
  }

  function effectiveParent(node) {
    if (!node) return 'page.main';
    let parent = node.kind === 'custom' ? node.parent : node.parent;
    if (parent === 'root' || !parent) parent = 'page.main';
    return parent;
  }

  function siblingsOf(parentId) {
    const normalized = parentId === 'root' ? 'page.main' : parentId;
    const result = [];
    for (const anchor of state.tree) {
      const node = nodeFor(anchor.id);
      if (node && effectiveParent(node) === normalized) result.push(node);
    }
    for (const custom of state.doc.custom || []) {
      const node = nodeFor(custom.id);
      if (node && effectiveParent(node) === normalized) result.push(node);
    }
    return result.sort((a, b) => (a.order - b.order) || String(a.id).localeCompare(String(b.id)));
  }

  function setOrderFor(id, order) {
    const node = nodeFor(id);
    if (!node) return;
    if (node.kind === 'custom') {
      node.custom.order = order;
    } else {
      ensureOverride(id).order = order;
    }
  }

  function setParentFor(id, parentId) {
    const node = nodeFor(id);
    if (!node) return;
    const target = parentId === 'root' || !parentId ? 'page.main' : parentId;
    if (node.kind === 'custom') {
      node.custom.parent = target;
    } else {
      ensureOverride(id).parent = target;
    }
  }

  function handleMove(id, parentId, order) {
    const node = nodeFor(id);
    if (!node) return;
    if (parentId === 'root') parentId = 'page.main';
    const parentNode = nodeFor(parentId);
    if (parentId !== 'page.main' && (!parentNode || !parentNode.container)) {
      status('Элемент можно вложить только в контейнер.', 'error');
      return;
    }
    if (parentId === id || isDescendant(parentId, id)) {
      status('Нельзя вложить элемент в самого себя.', 'error');
      return;
    }
    pushHistory();
    cleanupOrders(parentId);
    const oldParent = effectiveParent(node);
    if (oldParent !== parentId) cleanupOrders(oldParent);
    const siblings = siblingsOf(parentId).filter(item => item.id !== id);
    const index = Math.max(0, Math.min(order, siblings.length));
    siblings.splice(index, 0, node);
    setParentFor(id, parentId);
    siblings.forEach((item, position) => setOrderFor(item.id, position));
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
  }

  function isDescendant(candidate, ancestorId) {
    let current = candidate;
    const seen = new Set();
    while (current && current !== 'page.main' && current !== 'root' && !seen.has(current)) {
      const node = nodeFor(current);
      if (!node) return false;
      if (effectiveParent(node) === ancestorId) return true;
      seen.add(current);
      current = effectiveParent(node);
    }
    return false;
  }

  function cleanupOrders(parentId) {
    const siblings = siblingsOf(parentId);
    siblings.forEach((item, index) => {
      if (item.order !== index) setOrderFor(item.id, index);
    });
  }

  function recordEdit(key) {
    const now = Date.now();
    if (state.lastEditKey !== key || now - state.lastEditAt > 900) {
      pushHistory();
    }
    state.lastEditKey = key;
    state.lastEditAt = now;
  }

  function pushHistory() {
    if (!state.doc) return;
    const snapshot = stable(state.doc);
    if (state.historyIndex >= 0 && state.history[state.historyIndex] === snapshot) return;
    state.history = state.history.slice(0, state.historyIndex + 1);
    state.history.push(snapshot);
    if (state.history.length > 60) state.history.shift();
    state.historyIndex = state.history.length - 1;
    updateUndoButtons();
  }

  function commitHistory() {
    if (!state.doc) return;
    const snapshot = stable(state.doc);
    if (state.historyIndex >= 0 && state.history[state.historyIndex] === snapshot) return;
    state.history = state.history.slice(0, state.historyIndex + 1);
    state.history.push(snapshot);
    if (state.history.length > 60) state.history.shift();
    state.historyIndex = state.history.length - 1;
    updateUndoButtons();
  }

  function restoreHistory(index) {
    if (index < 0 || index >= state.history.length) return;
    state.doc = JSON.parse(state.history[index]);
    state.historyIndex = index;
    state.selectedId = state.selectedId && (state.treeById.has(state.selectedId) ||
      (state.doc.custom || []).some(item => item.id === state.selectedId))
      ? state.selectedId : null;
    updateDirty();
    renderTree();
    renderInspector();
    scheduleApply();
    updateUndoButtons();
  }

  function undo() {
    if (state.historyIndex > 0) restoreHistory(state.historyIndex - 1);
  }

  function redo() {
    if (state.historyIndex < state.history.length - 1) restoreHistory(state.historyIndex + 1);
  }

  function updateUndoButtons() {
    const undoButton = $('#vb-undo');
    const redoButton = $('#vb-redo');
    if (undoButton) undoButton.disabled = state.historyIndex <= 0;
    if (redoButton) redoButton.disabled = state.historyIndex >= state.history.length - 1;
  }

  function updateDirty() {
    state.dirty = Boolean(state.doc) && stable(state.doc) !== state.savedStable;
    const save = $('#vb-save');
    if (save) save.classList.toggle('is-dirty', state.dirty);
    if (state.open) {
      status(state.dirty ? 'Есть несохранённые изменения' : (
        state.unpublished ? 'Черновик отличается от опубликованной версии' : 'Изменений нет'
      ));
    }
  }

  function markDirty() {
    updateDirty();
  }

  function renderTree() {
    const host = $('#vb-tree');
    if (!host) return;
    const nodes = [];
    for (const anchor of state.tree) {
      const node = nodeFor(anchor.id);
      if (node) nodes.push(node);
    }
    for (const custom of state.doc?.custom || []) {
      const node = nodeFor(custom.id);
      if (node) nodes.push(node);
    }
    const byId = new Map(nodes.map(node => [node.id, node]));
    const children = new Map();
    const roots = [];
    for (const node of nodes) {
      let parent = effectiveParent(node);
      if (parent !== 'page.main' && !byId.has(parent)) parent = 'page.main';
      if (parent === 'page.main') {
        roots.push(node);
      } else {
        if (!children.has(parent)) children.set(parent, []);
        children.get(parent).push(node);
      }
    }
    const sortNodes = list => list.sort((a, b) => (a.order - b.order) || String(a.id).localeCompare(String(b.id)));
    const renderNode = (node, depth) => {
      if (depth > 12) return '';
      const kids = sortNodes(children.get(node.id) || []);
      const selected = node.id === state.selectedId ? ' is-selected' : '';
      const hidden = node.hidden ? ' is-hidden' : '';
      const locked = node.locked ? ' is-locked' : '';
      const actions = [
        !node.locked ? `<button type="button" data-vb-action="hide" title="${node.hidden ? 'Показать' : 'Скрыть'}">${node.hidden ? '◌' : '◉'}</button>` : '',
        !node.locked ? `<button type="button" data-vb-action="duplicate" title="Дублировать">⧉</button>` : '',
        !node.locked ? `<button type="button" data-vb-action="delete" title="Удалить">×</button>` : '',
      ].join('');
      return `<div class="vb-tree-block"><div class="vb-tree-row${selected}${hidden}${locked}" data-vb-id="${he(node.id)}">
<span class="vb-tree-label" title="${he(node.label)}">${he(node.label)}</span>
<span class="vb-tree-role">${he(node.kind === 'custom' ? TYPE_LABELS[node.role] || node.role : node.role)}</span>
<span class="vb-tree-actions">${actions}</span>
</div>${kids.length ? `<div class="vb-tree-children">${kids.map(child => renderNode(child, depth + 1)).join('')}</div>` : ''}</div>`;
    };
    const topLevel = sortNodes(roots.filter(node => node.id === 'site.header' || node.id === 'page.main' || node.id === 'site.footer'));
    const otherRoots = sortNodes(roots.filter(node => !topLevel.includes(node)));
    host.innerHTML = `${topLevel.map(node => renderNode(node, 0)).join('')}${otherRoots.length ? `<div class="vb-tree-extra">${otherRoots.map(node => renderNode(node, 0)).join('')}</div>` : ''}` || '<p class="vb-hint">Страница ещё не загрузилась.</p>';
    host.querySelectorAll('.vb-tree-row').forEach(row => {
      // Select on mousedown: blurring a text field can re-render the tree
      // between mousedown and click, so a click-only handler would lose the
      // new selection after editing a text element.
      row.addEventListener('mousedown', event => {
        if (event.button !== 0 || event.target.closest('[data-vb-action]')) return;
        if (row.dataset.vbId !== state.selectedId) selectNode(row.dataset.vbId);
      });
      row.addEventListener('click', event => {
        if (event.target.closest('[data-vb-action]')) return;
        if (row.dataset.vbId !== state.selectedId) selectNode(row.dataset.vbId);
      });
    });
    host.querySelectorAll('[data-vb-action]').forEach(button => {
      button.addEventListener('click', event => {
        event.stopPropagation();
        const row = button.closest('[data-vb-id]');
        const id = row?.dataset.vbId;
        if (!id) return;
        if (button.dataset.vbAction === 'hide') toggleHidden(id);
        else if (button.dataset.vbAction === 'duplicate') duplicateNode(id);
        else if (button.dataset.vbAction === 'delete') deleteNode(id);
      });
    });
  }

  function onTreeClick(event) {
    const row = event.target.closest('[data-vb-id]');
    if (row && !event.target.closest('[data-vb-action]')) selectNode(row.dataset.vbId);
  }

  function selectNode(id) {
    state.selectedId = id;
    renderTree();
    renderInspector();
    const frame = $('#vb-frame');
    if (frame && state.frameReady) {
      frame.contentWindow.postMessage({type: 'visual:select-id', id}, location.origin);
    }
  }

  function field(label, prop, value, options = {}) {
    const type = options.type || 'text';
    const placeholder = options.placeholder || '';
    if (type === 'select') {
      return `<label class="vb-field">${he(label)}<select data-vb-prop="${he(prop)}">${options.options.map(([val, text]) =>
        `<option value="${he(val)}"${String(value) === String(val) ? ' selected' : ''}>${he(text)}</option>`).join('')}</select></label>`;
    }
    return `<label class="vb-field">${he(label)}<input type="${he(type)}" data-vb-prop="${he(prop)}" value="${he(value)}" placeholder="${he(placeholder)}"${options.step ? ` step="${he(options.step)}"` : ''}></label>`;
  }

  function contentField(label, key, value, options = {}) {
    const type = options.type || 'text';
    if (type === 'textarea') {
      return `<label class="vb-field vb-wide">${he(label)}<textarea data-vb-content="${he(key)}" rows="4">${he(value)}</textarea></label>`;
    }
    return `<label class="vb-field${options.wide ? ' vb-wide' : ''}">${he(label)}<input type="${he(type)}" data-vb-content="${he(key)}" value="${he(value)}" placeholder="${he(options.placeholder || '')}"></label>`;
  }

  function textContentField(node, content) {
    const value = content.text ?? node.initial?.text ?? '';
    const markdown = Boolean(content.markdown);
    return `<div class="vb-field vb-wide vb-text-editor">
      <div class="vb-field-head"><span>${node.role === 'heading' ? 'Текст заголовка' : 'Текст'}</span>
        <label class="vb-check-inline"><input type="checkbox" data-vb-markdown${markdown ? ' checked' : ''}> Markdown</label>
        <button type="button" class="secondary vb-preview-toggle" data-vb-markdown-preview>Предпросмотр</button>
      </div>
      <textarea data-vb-content="text" rows="${markdown ? 10 : 4}" spellcheck="true" placeholder="${markdown ? '**Жирный**, *курсив*, # Заголовок, - список, [ссылка](https://example.com)' : ''}">${he(value)}</textarea>
      <div class="vb-markdown-preview hidden" data-vb-markdown-pane aria-live="polite"></div>
      ${markdown ? '<p class="vb-hint">Markdown сохраняется как исходный текст: HTML формируется и санитизируется при отображении на сайте.</p>' : ''}
    </div>`;
  }

  function docHasMarkdown(doc) {
    if (!doc || typeof doc !== 'object') return false;
    const isMarkdown = content => content && typeof content === 'object' &&
      content.markdown && typeof content.text === 'string';
    for (const item of Array.isArray(doc.custom) ? doc.custom : []) {
      if (item && (item.type === 'text' || item.type === 'heading') && isMarkdown(item.content)) return true;
    }
    for (const override of Object.values(doc.overrides && typeof doc.overrides === 'object' ? doc.overrides : {})) {
      if (override && isMarkdown(override.content)) return true;
    }
    return false;
  }

  async function refreshRendered() {
    const token = ++state.renderToken;
    const doc = cleanDoc(state.doc);
    if (!docHasMarkdown(doc)) {
      state.rendered = {};
      sendApply();
      return;
    }
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/render`, {
        method: 'POST',
        body: JSON.stringify({document: doc}),
      });
      if (token !== state.renderToken) return;
      state.rendered = data.rendered && typeof data.rendered === 'object' ? data.rendered : {};
      sendApply();
    } catch (error) {
      if (token !== state.renderToken) return;
      status(`Не удалось отрисовать Markdown: ${errorMessage(error)}`, 'error');
    }
  }

  async function toggleMarkdownPreview(button) {
    const root = button.closest('.vb-text-editor');
    if (!root) return;
    const pane = root.querySelector('[data-vb-markdown-pane]');
    if (!pane) return;
    if (!pane.classList.contains('hidden')) {
      pane.classList.add('hidden');
      button.textContent = 'Предпросмотр';
      return;
    }
    const textarea = root.querySelector('textarea[data-vb-content="text"]');
    pane.classList.remove('hidden');
    pane.innerHTML = '<p class="vb-hint">Загрузка предпросмотра…</p>';
    try {
      const data = await request('/api/admin/markdown-preview', {
        method: 'POST',
        body: JSON.stringify({markdown: textarea ? textarea.value : '', lang: state.lang, renderer: 'visual'}),
      });
      pane.innerHTML = typeof data.html === 'string' && data.html
        ? data.html
        : '<p class="vb-hint">Пока нечего показывать.</p>';
      button.textContent = 'Скрыть предпросмотр';
    } catch (error) {
      pane.textContent = `Не удалось построить предпросмотр: ${errorMessage(error)}`;
    }
  }

  function stylesFor(node) {
    return node.styles || {};
  }

  function styleValue(node, prop) {
    const styles = stylesFor(node);
    const current = styles[state.mode] || {};
    if (current[prop] !== undefined) return current[prop];
    if (state.mode !== 'desktop') return '';
    return styles.desktop?.[prop] ?? '';
  }

  function stylePlaceholder(node, prop) {
    if (state.mode === 'desktop') return '';
    const styles = stylesFor(node);
    if (state.mode === 'mobile') {
      return styles.tablet?.[prop] ?? styles.desktop?.[prop] ?? '';
    }
    return styles.desktop?.[prop] ?? '';
  }

  function styleField(node, label, prop, options = {}) {
    const value = styleValue(node, prop);
    const placeholder = stylePlaceholder(node, prop) || options.placeholder || '';
    return field(label, prop, value, {...options, placeholder});
  }

  function styleSelect(node, label, prop, options) {
    return field(label, prop, styleValue(node, prop), {type: 'select', options});
  }

  function renderInspector() {
    const host = $('#vb-inspector');
    if (!host) return;
    const node = nodeFor(state.selectedId);
    if (!node) {
      host.innerHTML = `<div class="vb-side-title">Настройки элемента</div><p class="vb-hint">Выбери элемент на странице или в дереве слева. Стили можно задать отдельно для Desktop, Tablet и Mobile.</p>`;
      return;
    }
    const content = node.content || {};
    const isAnchor = node.kind === 'anchor';
    const contentFields = [];
    if (!node.dynamic && (node.role === 'text' || node.role === 'heading')) {
      contentFields.push(textContentField(node, content));
    } else if (!node.dynamic && TEXT_ROLES.has(node.role)) {
      contentFields.push(contentField('Текст', 'text',
        content.text ?? node.initial?.text ?? '',
        {type: 'text', wide: true}));
    }
    if (node.kind === 'custom' && node.role === 'eyebrow') {
      contentFields.push(contentField('Текст надзаголовка', 'text',
        content.text ?? '', {type: 'text', wide: true, placeholder: 'НАДЗАГОЛОВОК'}));
    }
    if (!node.dynamic && (node.role === 'link' || node.role === 'button')) {
      contentFields.push(contentField('Ссылка (href)', 'href', content.href ?? node.initial?.href ?? '', {wide: true, placeholder: '/projects или https://…'}));
    }
    if (!node.dynamic && node.role === 'image') {
      contentFields.push(contentField('Изображение (src)', 'src', content.src ?? node.initial?.src ?? '', {wide: true, placeholder: '/api/media/…'}));
      contentFields.push(contentField('Альтернативный текст', 'alt', content.alt ?? node.initial?.alt ?? '', {wide: true}));
      contentFields.push(`<div class="vb-wide vb-inline-actions"><button type="button" class="secondary" data-vb-action="upload-image">Загрузить изображение</button><input id="vb-image-file" type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden></div>`);
    }
    const fieldDefs = node.kind === 'anchor' && node.initial && node.initial.fields
      ? node.initial.fields : {};
    const fieldValues = content.fields && typeof content.fields === 'object' ? content.fields : {};
    if (Object.keys(fieldDefs).length) {
      contentFields.push(`<div class="vb-wide vb-field-group">${Object.entries(fieldDefs).map(([key, meta]) =>
        `<label class="vb-field vb-wide">${he(meta.label || key)}<input type="text" data-vb-field="${he(key)}" value="${he(fieldValues[key] ?? meta.value ?? '')}"></label>`).join('')}</div>`);
      if (node.dynamic) {
        contentFields.push(`<p class="vb-hint">Это визуальное переопределение текста. Данные проекта/сайта и ссылки не изменяются.${state.page === 'project' ? ' На странице проекта текст применяется ко всем проектам.' : ''}</p>`);
      }
    }
    if (node.kind === 'custom' && node.role === 'project-grid') {
      const selectedCategory = String(content.category || '');
      contentFields.push(`<label class="vb-field vb-wide">Категория<select data-vb-grid="category"><option value="">Все категории</option>${state.categories.map(category =>
        `<option value="${he(category.tag)}"${selectedCategory === category.tag ? ' selected' : ''}>${he(category.name_ru || category.tag)}</option>`).join('')}</select></label>`);
      contentFields.push(`<label class="vb-field">Количество<input type="number" min="1" max="24" data-vb-grid="limit" value="${he(content.limit || 6)}"></label>`);
      contentFields.push(`<label class="vb-field vb-check"><input type="checkbox" data-vb-grid="featured"${content.featured ? ' checked' : ''}> Только избранные</label>`);
    }
    if (node.kind === 'custom' && node.role === 'clone') {
      contentFields.push('<p class="vb-hint">Это статическая копия исходного элемента. Меняйте её оформление; текст и ссылки редактируются у исходного элемента.</p>');
    }
    if (!contentFields.length) {
      contentFields.push(`<p class="vb-hint">${node.dynamic
        ? 'Содержимое этого блока управляется данными сайта. Здесь можно настроить только оформление и расположение.'
        : 'У этого контейнера нет собственного текста. Добавьте внутрь другие элементы.'}</p>`);
    }
    const resetDisabled = state.mode === 'desktop' || !Object.keys(stylesFor(node)[state.mode] || {}).length;
    host.innerHTML = `
<div class="vb-inspector-head">
  <div><span class="vb-eyebrow">${node.kind === 'custom' ? 'Созданный элемент' : 'Элемент страницы'}</span><h2>${he(node.label)}</h2></div>
  <span class="vb-role">${he(node.kind === 'custom' ? TYPE_LABELS[node.role] || node.role : node.role)}</span>
</div>
<div class="vb-inspector-actions">
  ${!node.locked ? `<button type="button" class="secondary" data-vb-action="hide">${node.hidden ? 'Показать' : 'Скрыть'}</button>` : ''}
  ${!node.locked ? '<button type="button" class="secondary" data-vb-action="duplicate">Дублировать</button>' : ''}
  ${!node.locked ? '<button type="button" class="danger" data-vb-action="delete">Удалить</button>' : ''}
  ${node.hidden && !node.locked ? '<button type="button" class="secondary" data-vb-action="restore">Восстановить</button>' : ''}
</div>
<div class="vb-section"><div class="vb-section-title">Содержание</div>${contentFields.join('')}</div>
<div class="vb-section">
  <div class="vb-section-title">Режим отображения</div>
  <div class="vb-mode-note">${state.mode === 'desktop' ? 'Desktop — базовые значения.' : `${state.mode === 'tablet' ? 'Tablet' : 'Mobile'}: пустые поля наследуют Desktop${state.mode === 'mobile' ? '/Tablet' : ''}.`}</div>
  <button type="button" class="secondary vb-reset-mode" id="vb-reset-mode"${resetDisabled ? ' disabled' : ''}>Сбросить стили режима</button>
</div>
<div class="vb-section">
  <div class="vb-section-title">Типографика</div>
  <div class="vb-grid2">
    ${styleField(node, 'Размер шрифта', 'font-size', {placeholder: '18px'})}
    ${styleField(node, 'Межстрочный интервал', 'line-height', {placeholder: '1.55'})}
    ${styleSelect(node, 'Семейство шрифта', 'font-family', [['', 'Как на сайте'], ...FONT_OPTIONS])}
    ${styleSelect(node, 'Начертание', 'font-weight', [['', 'Как на сайте'], ['400', '400'], ['500', '500'], ['600', '600'], ['700', '700'], ['800', '800'], ['900', '900'], ['normal', 'Normal'], ['bold', 'Bold']])}
    ${styleSelect(node, 'Стиль', 'font-style', [['', 'Как на сайте'], ['normal', 'Обычный'], ['italic', 'Курсив']])}
    ${styleSelect(node, 'Выравнивание', 'text-align', [['', 'Как на сайте'], ['left', 'Слева'], ['center', 'По центру'], ['right', 'Справа'], ['justify', 'По ширине']])}
    ${styleField(node, 'Межбуквенное расстояние', 'letter-spacing', {placeholder: '0px'})}
    ${styleSelect(node, 'Регистр', 'text-transform', [['', 'Как на сайте'], ['none', 'Без изменений'], ['uppercase', 'ВЕРХНИЙ'], ['lowercase', 'нижний'], ['capitalize', 'С Заглавной']])}
  </div>
</div>
<div class="vb-section">
  <div class="vb-section-title">Цвета, фон и эффекты</div>
  <div class="vb-grid2">
    ${styleField(node, 'Цвет текста', 'color', {placeholder: '#f2eee8'})}
    ${styleField(node, 'Цвет фона', 'background-color', {placeholder: 'transparent'})}
    ${styleField(node, 'Прозрачность', 'opacity', {placeholder: '1'})}
    ${styleField(node, 'Тень', 'box-shadow', {placeholder: '0 8px 30px rgba(0,0,0,.25)'})}
  </div>
</div>
<div class="vb-section">
  <div class="vb-section-title">Границы</div>
  <div class="vb-grid2">
    ${styleField(node, 'Толщина рамки', 'border-width', {placeholder: '1px'})}
    ${styleSelect(node, 'Стиль рамки', 'border-style', [['', 'Как на сайте'], ['none', 'Нет'], ['solid', 'Сплошная'], ['dashed', 'Пунктир'], ['dotted', 'Точки']])}
    ${styleField(node, 'Цвет рамки', 'border-color', {placeholder: '#343c40'})}
    ${styleField(node, 'Скругление', 'border-radius', {placeholder: '12px'})}
  </div>
</div>
<div class="vb-section">
  <div class="vb-section-title">Размеры и расположение</div>
  <div class="vb-grid2">
    ${styleField(node, 'Ширина', 'width', {placeholder: 'auto'})}
    ${styleField(node, 'Высота', 'height', {placeholder: 'auto'})}
    ${styleField(node, 'Мин. ширина', 'min-width', {placeholder: 'auto'})}
    ${styleField(node, 'Мин. высота', 'min-height', {placeholder: 'auto'})}
    ${styleField(node, 'Макс. ширина', 'max-width', {placeholder: 'none'})}
    ${styleField(node, 'Макс. высота', 'max-height', {placeholder: 'none'})}
    ${styleSelect(node, 'Display', 'display', [['', 'Как на сайте'], ['block', 'block'], ['inline-block', 'inline-block'], ['flex', 'flex'], ['inline-flex', 'inline-flex'], ['grid', 'grid'], ['inline-grid', 'inline-grid']])}
    ${styleSelect(node, 'Flex-направление', 'flex-direction', [['', 'Как на сайте'], ['row', 'row'], ['row-reverse', 'row-reverse'], ['column', 'column'], ['column-reverse', 'column-reverse']])}
    ${styleSelect(node, 'Перенос flex', 'flex-wrap', [['', 'Как на сайте'], ['nowrap', 'nowrap'], ['wrap', 'wrap'], ['wrap-reverse', 'wrap-reverse']])}
    ${styleSelect(node, 'Justify', 'justify-content', [['', 'Как на сайте'], ['flex-start', 'flex-start'], ['center', 'center'], ['flex-end', 'flex-end'], ['space-between', 'space-between'], ['space-around', 'space-around'], ['space-evenly', 'space-evenly']])}
    ${styleSelect(node, 'Align items', 'align-items', [['', 'Как на сайте'], ['stretch', 'stretch'], ['flex-start', 'flex-start'], ['center', 'center'], ['flex-end', 'flex-end'], ['baseline', 'baseline']])}
    ${styleField(node, 'Gap', 'gap', {placeholder: '16px'})}
    ${styleField(node, 'Порядок', 'order', {type: 'number', placeholder: '0'})}
    ${styleField(node, 'Колонки Grid', 'grid-template-columns', {placeholder: 'repeat(3, minmax(0, 1fr))'})}
  </div>
  <div class="vb-section-subtitle">Внутренние отступы (padding)</div>
  <div class="vb-grid4">
    ${styleField(node, 'Сверху', 'padding-top', {placeholder: '0px'})}
    ${styleField(node, 'Справа', 'padding-right', {placeholder: '0px'})}
    ${styleField(node, 'Снизу', 'padding-bottom', {placeholder: '0px'})}
    ${styleField(node, 'Слева', 'padding-left', {placeholder: '0px'})}
  </div>
  <div class="vb-section-subtitle">Внешние отступы (margin)</div>
  <div class="vb-grid4">
    ${styleField(node, 'Сверху', 'margin-top', {placeholder: '0px'})}
    ${styleField(node, 'Справа', 'margin-right', {placeholder: '0px'})}
    ${styleField(node, 'Снизу', 'margin-bottom', {placeholder: '0px'})}
    ${styleField(node, 'Слева', 'margin-left', {placeholder: '0px'})}
  </div>
</div>`;
    $('#vb-reset-mode')?.addEventListener('click', resetModeStyles);
  }

  function onInspectorInput(event) {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    const node = nodeFor(state.selectedId);
    if (!node) return;
    if (target.id === 'vb-image-file') {
      const file = target.files && target.files[0];
      if (file) uploadImage(file);
      target.value = '';
      return;
    }
    if (target.dataset.vbField !== undefined) {
      const key = target.dataset.vbField;
      const value = target.value;
      recordEdit(`field:${node.id}:${key}`);
      if (node.kind === 'anchor') {
        const override = ensureOverride(node.id);
        override.content = override.content || {};
        const fields = override.content.fields || {};
        if (value === '') delete fields[key];
        else fields[key] = value;
        if (Object.keys(fields).length) override.content.fields = fields;
        else delete override.content.fields;
        if (!Object.keys(override.content).length) delete override.content;
      }
      markDirty();
      commitHistory();
      scheduleApply();
      return;
    }
    if (target.dataset.vbMarkdown !== undefined) {
      const enabled = Boolean(target.checked);
      recordEdit(`markdown:${node.id}`);
      const bucket = node.kind === 'custom'
        ? (node.custom.content = node.custom.content || {})
        : (ensureOverride(node.id).content = ensureOverride(node.id).content || {});
      if (enabled) bucket.markdown = true;
      else delete bucket.markdown;
      if (enabled && typeof bucket.text !== 'string') {
        bucket.text = node.content?.text ?? node.initial?.text ?? '';
      }
      renderInspector();
      markDirty();
      commitHistory();
      scheduleApply();
      return;
    }
    if (target.dataset.vbContent !== undefined) {
      const key = target.dataset.vbContent;
      const value = target.value;
      recordEdit(`content:${node.id}:${key}`);
      if (node.kind === 'custom') {
        node.custom.content = node.custom.content || {};
        if (value === '') delete node.custom.content[key];
        else node.custom.content[key] = value;
      } else {
        const override = ensureOverride(node.id);
        override.content = override.content || {};
        if (value === '') delete override.content[key];
        else override.content[key] = value;
      }
      renderTree();
      markDirty();
      commitHistory();
      scheduleApply();
      return;
    }
    if (target.dataset.vbGrid !== undefined) {
      const key = target.dataset.vbGrid;
      recordEdit(`grid:${node.id}:${key}`);
      let value;
      if (key === 'featured') value = target.checked;
      else if (key === 'limit') value = Math.max(1, Math.min(24, Number(target.value) || 1));
      else value = target.value;
      node.custom.content = node.custom.content || {};
      if (value === '' || value === false) delete node.custom.content[key];
      else node.custom.content[key] = value;
      markDirty();
      commitHistory();
      scheduleApply();
      return;
    }
    const prop = target.dataset.vbProp;
    if (!prop) return;
    recordEdit(`style:${node.id}:${state.mode}:${prop}`);
    const value = target.value.trim();
    if (node.kind === 'custom') {
      node.custom.styles = node.custom.styles || {};
      const bucket = node.custom.styles[state.mode] || {};
      if (value === '') delete bucket[prop];
      else bucket[prop] = value;
      if (Object.keys(bucket).length) node.custom.styles[state.mode] = bucket;
      else delete node.custom.styles[state.mode];
    } else {
      const override = ensureOverride(node.id);
      override.styles = override.styles || {};
      const bucket = override.styles[state.mode] || {};
      if (value === '') delete bucket[prop];
      else bucket[prop] = value;
      if (Object.keys(bucket).length) override.styles[state.mode] = bucket;
      else delete override.styles[state.mode];
    }
    markDirty();
    commitHistory();
    scheduleApply();
  }

  function onInspectorClick(event) {
    const previewButton = event.target.closest('[data-vb-markdown-preview]');
    if (previewButton) {
      toggleMarkdownPreview(previewButton);
      return;
    }
    const action = event.target.closest('[data-vb-action]')?.dataset.vbAction;
    if (!action) return;
    if (action === 'upload-image') {
      $('#vb-image-file')?.click();
      return;
    }
    if (action === 'hide') toggleHidden(state.selectedId);
    else if (action === 'duplicate') duplicateNode(state.selectedId);
    else if (action === 'delete') deleteNode(state.selectedId);
    else if (action === 'restore') restoreNode(state.selectedId);
  }

  async function uploadImage(file) {
    const node = nodeFor(state.selectedId);
    if (!node) return;
    status('Загружаю изображение…');
    const form = new FormData();
    form.append('file', file);
    try {
      const token = typeof getCmsCsrf === 'function' ? getCmsCsrf() : '';
      const response = await fetch('/api/admin/upload', {
        method: 'POST',
        credentials: 'same-origin',
        headers: token ? {'X-CSRF-Token': token} : {},
        body: form,
      });
      let data = {};
      try { data = await response.json(); } catch (error) { data = {}; }
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
      if (!data.url) throw new Error('Сервер не вернул URL изображения.');
      pushHistory();
      if (node.kind === 'custom') {
        node.custom.content = node.custom.content || {};
        node.custom.content.src = data.url;
        if (!node.custom.content.alt) node.custom.content.alt = String(file.name || '').slice(0, 200);
      } else {
        const override = ensureOverride(node.id);
        override.content = override.content || {};
        override.content.src = data.url;
        if (!override.content.alt) override.content.alt = String(file.name || '').slice(0, 200);
      }
      markDirty();
      commitHistory();
      renderInspector();
      renderTree();
      scheduleApply();
      status('Изображение загружено. Не забудьте сохранить черновик.', 'ok');
    } catch (error) {
      status(`Не удалось загрузить изображение: ${errorMessage(error)}`, 'error');
      if (typeof toast === 'function') toast(`Ошибка загрузки: ${errorMessage(error)}`, 'error');
    }
  }

  function resetModeStyles() {
    const node = nodeFor(state.selectedId);
    if (!node || state.mode === 'desktop') return;
    pushHistory();
    if (node.kind === 'custom') {
      if (node.custom.styles) delete node.custom.styles[state.mode];
    } else {
      const override = ensureOverride(node.id);
      if (override.styles) delete override.styles[state.mode];
    }
    markDirty();
    commitHistory();
    renderInspector();
    scheduleApply();
  }

  function toggleHidden(id) {
    const node = nodeFor(id);
    if (!node || node.locked) return;
    pushHistory();
    if (node.kind === 'custom') {
      node.custom.hidden = !node.custom.hidden;
    } else {
      const override = ensureOverride(id);
      const next = !Boolean(override.hidden);
      if (next) override.hidden = true;
      else {
        delete override.hidden;
        delete override.deleted;
      }
    }
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
  }

  function restoreNode(id) {
    const node = nodeFor(id);
    if (!node) return;
    pushHistory();
    if (node.kind === 'custom') node.custom.hidden = false;
    else {
      const override = ensureOverride(id);
      delete override.hidden;
      delete override.deleted;
    }
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
  }

  function deleteNode(id) {
    const node = nodeFor(id);
    if (!node || node.locked) return;
    if (!window.confirm(`Удалить «${node.label}»?`)) return;
    pushHistory();
    if (node.kind === 'custom') {
      const remove = new Set([id]);
      let changed = true;
      while (changed) {
        changed = false;
        for (const custom of state.doc.custom || []) {
          if (!remove.has(custom.id) && remove.has(custom.parent)) {
            remove.add(custom.id);
            changed = true;
          }
        }
      }
      state.doc.custom = (state.doc.custom || []).filter(item => !remove.has(item.id));
    } else {
      const override = ensureOverride(id);
      override.deleted = true;
      override.hidden = true;
    }
    if (state.selectedId === id) state.selectedId = null;
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
  }

  function duplicateNode(id) {
    const node = nodeFor(id);
    if (!node || node.locked) return;
    pushHistory();
    const parent = effectiveParent(node);
    const siblings = siblingsOf(parent);
    const index = siblings.findIndex(item => item.id === id);
    const order = index >= 0 ? index + 1 : siblings.length;
    let createdId = null;
    if (node.kind === 'custom') {
      const all = state.doc.custom || [];
      const subtree = [];
      const collect = sourceId => {
        const source = all.find(item => item.id === sourceId);
        if (!source || subtree.includes(source)) return;
        subtree.push(source);
        for (const child of all) {
          if (child.parent === sourceId) collect(child.id);
        }
      };
      collect(id);
      const idMap = new Map();
      for (const source of subtree) idMap.set(source.id, uid());
      const copies = subtree.map(source => {
        const copy = clone(source);
        copy.id = idMap.get(source.id);
        if (source.id === id) {
          copy.parent = parent;
          copy.order = order;
        } else {
          copy.parent = idMap.get(source.parent) || source.parent;
        }
        return copy;
      });
      state.doc.custom = [...all, ...copies];
      createdId = idMap.get(id);
    } else {
      const sourceOverride = state.doc.overrides?.[id] || {};
      const custom = {
        id: uid(), type: 'clone', parent, order,
        content: {}, styles: clone(sourceOverride.styles || {}), hidden: false, source: id,
      };
      state.doc.custom = [...(state.doc.custom || []), custom];
      createdId = custom.id;
    }
    cleanupOrders(parent);
    if (createdId) state.selectedId = createdId;
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
  }

  function addNode(type) {
    if (!ADD_TYPES.includes(type)) return;
    const selected = nodeFor(state.selectedId);
    let parent = 'page.main';
    if (selected) {
      if (selected.locked && selected.id !== 'page.main') parent = 'page.main';
      else if (selected.container) parent = selected.id;
      else parent = effectiveParent(selected);
    }
    if (parent === 'root') parent = 'page.main';
    const siblings = siblingsOf(parent);
    const order = siblings.length;
    const id = uid();
    const content = {};
    if (type === 'heading') content.text = 'Новый заголовок';
    if (type === 'text') content.text = 'Новый текст. Нажми на него в дереве и измени содержимое справа.';
    if (type === 'eyebrow') content.text = 'НАДЗАГОЛОВОК';
    if (type === 'button') {
      content.text = 'Кнопка';
      content.href = '/';
    }
    if (type === 'image') {
      content.src = '/assets/brand-mark.png';
      content.alt = 'Изображение';
    }
    if (type === 'project-grid') {
      content.limit = 6;
      content.featured = false;
    }
    const custom = {
      id, type, parent, order, content, styles: {}, hidden: false,
    };
    if (type === 'eyebrow') {
      custom.styles = {
        desktop: {
          display: 'inline-block',
          'font-size': '12px',
          'font-weight': '700',
          'letter-spacing': '0.12em',
          'text-transform': 'uppercase',
          color: '#efa68e',
        },
      };
    }
    pushHistory();
    state.doc.custom = [...(state.doc.custom || []), custom];
    state.selectedId = id;
    markDirty();
    commitHistory();
    renderTree();
    renderInspector();
    scheduleApply();
    status(`Добавлен элемент: ${TYPE_LABELS[type]}`);
  }

  async function saveDraft() {
    if (!state.doc || state.loading) return;
    const button = $('#vb-save');
    setBusy(button, true, 'Сохраняю…');
    state.loading = true;
    status('Сохраняю черновик…');
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/draft`, {
        method: 'PUT',
        body: JSON.stringify({document: cleanDoc(state.doc)}),
      });
      state.doc = cleanDoc(data.draft || state.doc);
      state.serverDoc = clone(state.doc);
      state.savedStable = stable(state.doc);
      state.publishedVersion = Number(data.published_version) || state.publishedVersion;
      state.unpublished = Boolean(data.dirty);
      state.dirty = false;
      state.lastEditKey = '';
      state.lastEditAt = 0;
      updateDirty();
      status(`Черновик сохранён · опубликованная версия ${state.publishedVersion || 0}`, 'ok');
      if (typeof toast === 'function') toast('Черновик сохранён.');
      renderInspector();
      renderTree();
      sendApply();
      return true;
    } catch (error) {
      status(`Не удалось сохранить черновик: ${errorMessage(error)}`, 'error');
      if (typeof toast === 'function') toast(`Ошибка сохранения: ${errorMessage(error)}`, 'error');
      return false;
    } finally {
      state.loading = false;
      setBusy(button, false);
    }
  }

  async function publish() {
    if (!state.doc || state.loading) return;
    if (!window.confirm('Опубликовать текущий черновик? Изменения сразу появятся на публичном сайте.')) return;
    const button = $('#vb-publish');
    setBusy(button, true, 'Публикую…');
    state.loading = true;
    status('Публикую изменения…');
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/publish`, {
        method: 'POST',
        body: JSON.stringify({document: cleanDoc(state.doc)}),
      });
      state.doc = cleanDoc(data.published || data.draft || state.doc);
      state.serverDoc = clone(state.doc);
      state.published = clone(state.doc);
      state.savedStable = stable(state.doc);
      state.publishedVersion = Number(data.published_version) || state.publishedVersion;
      state.unpublished = false;
      state.dirty = false;
      updateDirty();
      status(`Опубликовано · версия ${state.publishedVersion}`, 'ok');
      if (typeof toast === 'function') toast('Изменения опубликованы.');
      renderInspector();
      renderTree();
      sendApply();
    } catch (error) {
      status(`Не удалось опубликовать: ${errorMessage(error)}`, 'error');
      if (typeof toast === 'function') toast(`Ошибка публикации: ${errorMessage(error)}`, 'error');
    } finally {
      state.loading = false;
      setBusy(button, false);
    }
  }

  function preview() {
    if (state.dirty) {
      if (!window.confirm('В предпросмотре будет сохранённый черновик. Сохранить изменения сейчас?')) return;
      saveDraft().then(saved => {
        if (saved) window.open(previewUrl(), '_blank', 'noopener');
      });
      return;
    }
    window.open(previewUrl(), '_blank', 'noopener');
  }

  async function openHistory() {
    const modal = $('#vb-history-modal');
    const list = $('#vb-history-list');
    modal.classList.remove('hidden');
    list.innerHTML = '<p class="vb-hint">Загружаю историю…</p>';
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/versions`);
      state.versions = Array.isArray(data.versions) ? data.versions : [];
      renderHistory();
    } catch (error) {
      list.innerHTML = `<p class="vb-error">${he(errorMessage(error))}</p>`;
    }
  }

  function renderHistory() {
    const list = $('#vb-history-list');
    if (!list) return;
    if (!state.versions.length) {
      list.innerHTML = '<p class="vb-hint">Опубликованных версий пока нет.</p>';
      return;
    }
    list.innerHTML = state.versions.map(version => `<div class="vb-history-row">
      <div><strong>Версия ${he(version.version)}</strong><span>${he(formatDate(version.created_at))} · ${Math.round((Number(version.size) || 0) / 1024)} КБ</span></div>
      <div class="vb-history-actions">
        <button type="button" class="secondary" data-vb-version="${he(version.version)}" data-vb-version-action="draft">В черновик</button>
        <button type="button" data-vb-version="${he(version.version)}" data-vb-version-action="publish">Опубликовать</button>
      </div>
    </div>`).join('');
  }

  function closeHistory() {
    $('#vb-history-modal')?.classList.add('hidden');
  }

  async function onHistoryClick(event) {
    const button = event.target.closest('[data-vb-version]');
    if (!button) return;
    const version = Number(button.dataset.vbVersion);
    const publishVersion = button.dataset.vbVersionAction === 'publish';
    if (state.dirty && !window.confirm('Есть несохранённые изменения. Восстановление версии заменит их. Продолжить?')) return;
    if (!window.confirm(publishVersion
      ? `Опубликовать версию ${version}?`
      : `Восстановить версию ${version} в черновик?`)) return;
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/restore`, {
        method: 'POST',
        body: JSON.stringify({version, publish: publishVersion}),
      });
      state.doc = cleanDoc(data.published || data.draft);
      state.serverDoc = clone(state.doc);
      state.savedStable = stable(state.doc);
      state.publishedVersion = Number(data.published_version) || state.publishedVersion;
      state.unpublished = Boolean(data.dirty);
      state.dirty = false;
      state.history = [];
      state.historyIndex = -1;
      updateUndoButtons();
      closeHistory();
      updateDirty();
      renderTree();
      renderInspector();
      scheduleApply();
      status(publishVersion
        ? `Версия ${version} опубликована как ${state.publishedVersion}`
        : `Версия ${version} восстановлена в черновик`, 'ok');
    } catch (error) {
      status(`Не удалось восстановить версию: ${errorMessage(error)}`, 'error');
    }
  }

  async function discardDraft() {
    if (!window.confirm('Сбросить черновик к последней опубликованной версии? Несохранённые изменения будут потеряны.')) return;
    try {
      const data = await request(`/api/admin/visual/pages/${encodeURIComponent(state.page)}/${encodeURIComponent(state.lang)}/discard`, {
        method: 'POST',
        body: '{}',
      });
      state.doc = cleanDoc(data.draft);
      state.serverDoc = clone(state.doc);
      state.savedStable = stable(state.doc);
      state.dirty = false;
      state.unpublished = false;
      state.selectedId = null;
      state.history = [];
      state.historyIndex = -1;
      updateUndoButtons();
      updateDirty();
      renderTree();
      renderInspector();
      scheduleApply();
      status('Черновик сброшен.', 'ok');
    } catch (error) {
      status(`Не удалось сбросить черновик: ${errorMessage(error)}`, 'error');
    }
  }

  async function switchPage(page) {
    if (page === state.page) return;
    if (state.dirty && !window.confirm('Есть несохранённые изменения. Переключить страницу и потерять их?')) {
      $('#vb-page').value = state.page;
      return;
    }
    const previousPage = state.page;
    const previousProject = state.projectId;
    state.page = page;
    if (pageInfo(page).needs_project && !state.projects.length) {
      state.page = 'home';
      $('#vb-page').value = state.page;
      status('Нет опубликованных проектов для страницы проекта.', 'error');
      return;
    }
    state.projectId = state.projects[0]?.id || state.projectId;
    renderProjectOptions();
    try {
      await loadDocument(true);
    } catch (error) {
      state.page = previousPage;
      state.projectId = previousProject;
      $('#vb-page').value = previousPage;
      renderProjectOptions();
      status(errorMessage(error), 'error');
    }
  }

  async function switchLang(lang) {
    if (!LANGS.includes(lang) || lang === state.lang) return;
    if (state.dirty && !window.confirm('Есть несохранённые изменения. Переключить язык и потерять их?')) {
      $('#vb-lang').value = state.lang;
      return;
    }
    const previousLang = state.lang;
    state.lang = lang;
    try {
      await loadDocument(true);
    } catch (error) {
      state.lang = previousLang;
      $('#vb-lang').value = previousLang;
      status(errorMessage(error), 'error');
    }
  }

  function close() {
    if (state.dirty && !window.confirm('Есть несохранённые изменения. Закрыть конструктор и потерять их?')) return;
    state.dirty = false;
    state.open = false;
    document.body.classList.remove('vb-open');
    const overlay = $('#vb-overlay');
    if (overlay) overlay.classList.add('hidden');
    const frame = $('#vb-frame');
    if (frame) frame.src = 'about:blank';
    state.frameReady = false;
    clearTimeout(state.applyTimer);
    clearTimeout(state.readyTimer);
    state.readyTimer = null;
  }

  function formatDate(value) {
    if (!value) return '';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('ru-RU');
  }

  const openButton = $('#open-visual-builder');
  if (openButton) openButton.addEventListener('click', open);
})();
