(() => {
  'use strict';

  const $ = selector => document.querySelector(selector);
  const $$ = selector => Array.from(document.querySelectorAll(selector));
  const esc = value => String(value ?? '').replace(/[&<>"']/g, character => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[character]));

  const DRAFT_KEY = 'stakanyash.publication-editor.draft.v1';
  const AUTOSAVE_DELAY = 1600;
  const STORAGE_DELAY = 220;
  const SAVE_LABELS = {
    saved: 'Сохранено',
    dirty: 'Есть несохранённые изменения',
    saving: 'Сохранение…',
    error: 'Ошибка сохранения',
  };
  const SAVE_DETAILS = {
    saved: 'Все изменения сохранены.',
    dirty: 'Есть несохранённые изменения.',
    saving: 'Выполняется сохранение…',
    error: 'Не удалось сохранить изменения.',
  };

  let csrf = '';
  let publications = [];
  let categories = [];
  let tags = [];
  let projects = [];
  let previewRequest = 0;
  const filters = {status: '', category: '', tag: '', q: ''};
  const editor = {
    slug: null,
    dirty: false,
    saving: false,
    savingKind: '',
    autosaveTimer: null,
    storageTimer: null,
    lang: 'ru',
    mode: 'edit',
    paramsOpen: false,
    revision: 0,
    lastSavedAt: '',
    langState: {ru: null, en: null},
    lastFocusedId: '',
    opened: false,
  };

  const translit = {
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
  };

  function slugify(value) {
    const text = String(value || '').toLowerCase().split('')
      .map(character => translit[character] ?? character).join('');
    return text.normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
      .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 80) || 'publication';
  }

  function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.getTime())
      ? String(value)
      : date.toLocaleString('ru-RU', {year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'});
  }

  function formatTime(value = Date.now()) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'});
  }

  function toLocalInput(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value).slice(0, 16);
    const pad = number => String(number).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function toast(message, kind = 'ok') {
    const element = $('#toast');
    element.textContent = message;
    element.className = `toast ${kind}`;
    element.classList.remove('hidden');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => element.classList.add('hidden'), 4500);
  }

  function setStatus(id, message, error = false) {
    const element = $('#' + id);
    if (!element) return;
    element.textContent = message || '';
    element.classList.toggle('error', Boolean(error));
  }

  function setSaveState(state, detail = '') {
    const normalized = SAVE_LABELS[state] ? state : 'saved';
    const host = $('#pub-save-state');
    if (host) {
      host.dataset.state = normalized;
      const label = host.querySelector('[data-save-label]');
      if (label) label.textContent = SAVE_LABELS[normalized];
    }
    const status = $('#pub-editor-status');
    if (status) {
      status.dataset.state = normalized;
      status.textContent = detail || SAVE_DETAILS[normalized];
      status.classList.toggle('error', normalized === 'error');
    }
  }

  function setEditorNotice(message, error = false) {
    const status = $('#pub-editor-status');
    if (!status) return;
    status.textContent = message || '';
    status.classList.toggle('error', Boolean(error));
  }

  function editorIsOpen() {
    return editor.opened && !$('#pub-editor').classList.contains('hidden');
  }

  async function api(url, options = {}) {
    const headers = {...(options.headers || {}), Accept: 'application/json'};
    if (csrf) headers['X-CSRF-Token'] = csrf;
    if (options.body !== undefined && !(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }
    let response;
    try {
      response = await fetch(url, {...options, headers, credentials: 'same-origin'});
    } catch (error) {
      throw new Error('Сетевая ошибка: не удалось связаться с сервером.');
    }
    let data = null;
    const type = (response.headers.get('content-type') || '').toLowerCase();
    if (type.includes('application/json')) {
      try { data = await response.json(); } catch (error) { data = null; }
    }
    if (!response.ok) {
      if (response.status === 401) show(false);
      const detail = data && typeof data.detail === 'string'
        ? data.detail
        : data && Array.isArray(data.detail) ? data.detail.map(item => item.msg || item).join('; ')
          : `HTTP ${response.status}`;
      throw new Error(detail);
    }
    return data || {};
  }

  function show(auth) {
    $('#login').classList.toggle('hidden', auth);
    $('#app').classList.toggle('hidden', !auth);
    $('#logout').classList.toggle('hidden', !auth);
    if (!auth) closeEditor(true, {preserveDraft: true});
  }

  function categoryName(slug) {
    const category = categories.find(item => item.slug === slug);
    return category ? category.name_ru : slug;
  }

  function tagName(slug) {
    const tag = tags.find(item => item.slug === slug);
    return tag ? tag.name_ru : slug;
  }

  function fillFilters() {
    const categorySelect = $('#filter-category');
    const tagSelect = $('#filter-tag');
    categorySelect.innerHTML = '<option value="">Все</option>' + categories.map(category =>
      `<option value="${esc(category.slug)}">${esc(category.name_ru)}</option>`).join('');
    tagSelect.innerHTML = '<option value="">Все</option>' + tags.map(tag =>
      `<option value="${esc(tag.slug)}">${esc(tag.name_ru)}</option>`).join('');
    categorySelect.value = filters.category;
    tagSelect.value = filters.tag;
    $('#filter-status').value = filters.status;
    $('#filter-search').value = filters.q;
  }

  function visiblePublications() {
    const query = filters.q.trim().toLowerCase();
    return publications.filter(item => {
      if (filters.status && item.status !== filters.status) return false;
      if (filters.category && item.category_slug !== filters.category) return false;
      if (filters.tag && !(item.tags || []).includes(filters.tag)) return false;
      if (query) {
        const haystack = `${item.title_ru || ''} ${item.title_en || ''}`.toLowerCase();
        if (!haystack.includes(query)) return false;
      }
      return true;
    });
  }

  function renderPublications() {
    const host = $('#publication-list');
    const items = visiblePublications();
    if (!items.length) {
      host.innerHTML = '<div class="panel muted">Публикаций по выбранным условиям нет.</div>';
      return;
    }
    host.innerHTML = items.map(item => {
      const statusLabel = item.status === 'published' ? 'Опубликовано' : 'Черновик';
      const tagsMarkup = (item.tag_names || []).map(tag =>
        `<span class="pub-chip">#${esc(tag.name_ru)}</span>`).join('');
      return `<article class="pub-row" data-publication="${esc(item.slug)}">
        <div class="pub-row-main">
          <div class="pub-row-title">${esc(item.title_ru || item.title_en || 'Без названия')}<span class="pub-status ${esc(item.status)}">${statusLabel}</span></div>
          <div class="pub-row-meta"><span>${esc(item.category_name_ru)}</span><span>Создано: ${esc(formatDate(item.created_at))}</span><span>Публикация: ${esc(formatDate(item.published_at))}</span>${item.project_id ? `<span>Проект: ${esc(item.project_title || item.project_id)}</span>` : ''}</div>
          ${tagsMarkup ? `<div class="pub-row-tags">${tagsMarkup}</div>` : ''}
        </div>
        <div class="pub-row-actions">
          <button type="button" class="secondary" data-edit="${esc(item.slug)}">Изменить</button>
          <button type="button" class="secondary" data-toggle="${esc(item.slug)}">${item.status === 'published' ? 'Снять с публикации' : 'Опубликовать'}</button>
          <button type="button" class="danger" data-delete="${esc(item.slug)}">Удалить</button>
        </div>
      </article>`;
    }).join('');
  }

  function renderTaxonomy() {
    $('#category-list').innerHTML = categories.map(category => `<div class="tax-row" data-category="${esc(category.slug)}">
      <label>RU<input data-category-name-ru value="${esc(category.name_ru)}"></label>
      <label>EN<input data-category-name-en value="${esc(category.name_en)}"></label>
      <label>Порядок<input data-category-order type="number" min="0" max="10000" value="${esc(category.sort_order)}"></label>
      <div class="tax-actions">
        <button type="button" class="secondary" data-save-category>Сохранить</button>
        <button type="button" class="danger" data-delete-category ${category.protected ? 'disabled title="Системная категория"' : ''}>Удалить</button>
      </div>
      <div class="muted tax-usage">Использований: ${category.usage ?? 0}${category.protected ? ' · системная' : ''}</div>
    </div>`).join('') || '<p class="muted">Категорий нет.</p>';

    $('#tag-list').innerHTML = tags.map(tag => `<div class="tax-row" data-tag="${esc(tag.slug)}">
      <label>RU<input data-tag-name-ru value="${esc(tag.name_ru)}"></label>
      <label>EN<input data-tag-name-en value="${esc(tag.name_en)}"></label>
      <label>Использований<input value="${tag.usage ?? 0}" disabled></label>
      <div class="tax-actions">
        <button type="button" class="secondary" data-save-tag>Сохранить</button>
        <button type="button" class="danger" data-delete-tag>Удалить</button>
      </div>
    </div>`).join('') || '<p class="muted">Тегов нет.</p>';
  }

  function renderEditorOptions() {
    const categorySelect = $('#pub-category');
    const previousCategory = categorySelect.value;
    categorySelect.innerHTML = categories.map(category =>
      `<option value="${esc(category.slug)}">${esc(category.name_ru)} / ${esc(category.name_en)}</option>`).join('');
    if (previousCategory && categories.some(category => category.slug === previousCategory)) {
      categorySelect.value = previousCategory;
    } else if (categories.length) {
      categorySelect.value = categories[0].slug;
    }

    const projectSelect = $('#pub-project');
    const previousProject = projectSelect.value;
    projectSelect.innerHTML = '<option value="">Без проекта</option>' + projects.map(project =>
      `<option value="${esc(project.id)}">${esc(project.title || project.id)}${project.published === false ? ' · черновик' : ''}</option>`).join('');
    projectSelect.value = previousProject || '';

    const selected = new Set($$('#pub-tags input:checked').map(input => input.value));
    $('#pub-tags').innerHTML = tags.map(tag =>
      `<label class="tag-check"><input type="checkbox" value="${esc(tag.slug)}"${selected.has(tag.slug) ? ' checked' : ''}> ${esc(tag.name_ru)}</label>`).join('') ||
      '<span class="muted">Теги пока не созданы.</span>';
  }

  async function loadAll() {
    const [publicationData, categoryData, tagData, projectData] = await Promise.all([
      api('/api/admin/publications'),
      api('/api/admin/publication-categories'),
      api('/api/admin/publication-tags'),
      api('/api/admin/projects'),
    ]);
    publications = Array.isArray(publicationData.items) ? publicationData.items : [];
    categories = Array.isArray(categoryData.items) ? categoryData.items : [];
    tags = Array.isArray(tagData.items) ? tagData.items : [];
    projects = Array.isArray(projectData) ? projectData : [];
    fillFilters();
    renderPublications();
    renderTaxonomy();
    renderEditorOptions();
  }

  async function reloadPublications() {
    const data = await api('/api/admin/publications');
    publications = Array.isArray(data.items) ? data.items : [];
    renderPublications();
  }

  async function reloadTaxonomy() {
    const [categoryData, tagData] = await Promise.all([
      api('/api/admin/publication-categories'),
      api('/api/admin/publication-tags'),
    ]);
    categories = Array.isArray(categoryData.items) ? categoryData.items : [];
    tags = Array.isArray(tagData.items) ? tagData.items : [];
    fillFilters();
    renderTaxonomy();
    renderEditorOptions();
    await reloadPublications();
  }

  // -------------------------------------------------------------------------
  // Editor state, counters and persistence
  // -------------------------------------------------------------------------

  function currentContent() {
    return $(`#pub-content-${editor.lang}`)?.value || '';
  }

  function plural(number, one, few, many) {
    const mod100 = number % 100;
    const mod10 = number % 10;
    if (mod100 >= 11 && mod100 <= 14) return many;
    if (mod10 === 1) return one;
    if (mod10 >= 2 && mod10 <= 4) return few;
    return many;
  }

  function updateStats() {
    const content = currentContent();
    const words = content.trim() ? (content.trim().match(/\S+/g) || []).length : 0;
    const characters = content.length;
    const host = $('#pub-stats');
    if (host) {
      host.textContent = `${words} ${plural(words, 'слово', 'слова', 'слов')} · ${characters} ${plural(characters, 'символ', 'символа', 'символов')}`;
    }
  }

  function syncPreviewCopy() {
    ['ru', 'en'].forEach(lang => {
      const title = $(`#pub-title-${lang}`)?.value.trim() || '';
      const summary = $(`#pub-summary-${lang}`)?.value.trim() || '';
      const titleNode = $(`[data-preview-title="${lang}"]`);
      const summaryNode = $(`[data-preview-summary="${lang}"]`);
      if (titleNode) titleNode.textContent = title || (lang === 'ru' ? 'Без названия' : 'Untitled');
      if (summaryNode) summaryNode.textContent = summary;
    });
  }

  function updateChrome() {
    const langTitle = $(`#pub-title-${editor.lang}`)?.value.trim() || '';
    const otherLang = editor.lang === 'ru' ? 'en' : 'ru';
    const fallbackTitle = $(`#pub-title-${otherLang}`)?.value.trim() || '';
    const title = langTitle || fallbackTitle || 'Новая публикация';
    const status = $('#pub-status-select')?.value || 'draft';
    const statusText = status === 'published' ? 'Опубликовано' : 'Черновик';
    const titleNode = $('#pub-editor-title');
    if (titleNode) {
      titleNode.textContent = editor.slug ? `Редактирование: ${editor.slug}` : 'Новая публикация';
      titleNode.title = title;
    }
    const subtitle = $('#pub-editor-subtitle');
    if (subtitle) {
      subtitle.textContent = editor.slug
        ? `${editor.slug} · ${statusText}`
        : (status === 'published' ? 'Новая публикация · будет опубликована' : 'Новая публикация · ещё не сохранена');
    }
    const badge = $('#pub-params-badge');
    if (badge) {
      badge.textContent = statusText;
      badge.dataset.status = status;
    }
    document.title = titleNode && editorIsOpen()
      ? `${title === 'Новая публикация' ? 'Новая публикация' : title} - CMS stakanyash`
      : 'Публикации - CMS stakanyash';
  }

  function updateSavedAt(value) {
    editor.lastSavedAt = value || '';
    const host = $('#pub-saved-at');
    if (!host) return;
    host.textContent = value ? `Последнее сохранение: ${formatDate(value)}` : '';
  }

  function updateLiveUi() {
    updateStats();
    syncPreviewCopy();
    updateChrome();
  }

  function markDirty() {
    if (!editorIsOpen()) return;
    editor.dirty = true;
    editor.revision += 1;
    setSaveState('dirty', editor.slug ? 'Есть несохранённые изменения.' : 'Новая публикация ещё не сохранена.');
    updateLiveUi();
    persistDraftSoon();
    scheduleAutosave();
  }

  function scheduleAutosave() {
    clearTimeout(editor.autosaveTimer);
    if (!editorIsOpen() || !editor.dirty || editor.saving) return;
    if ($('#pub-status-select').value !== 'draft') return;
    editor.autosaveTimer = setTimeout(() => {
      if (!editorIsOpen() || !editor.dirty || editor.saving) return;
      if (!$('#pub-title-ru').value.trim() && !$('#pub-title-en').value.trim()) return;
      saveEditor({autosave: true});
    }, AUTOSAVE_DELAY);
  }

  function collectForm(forceStatus = null) {
    return {
      slug: $('#pub-slug').value.trim(),
      title_ru: $('#pub-title-ru').value,
      title_en: $('#pub-title-en').value,
      summary_ru: $('#pub-summary-ru').value,
      summary_en: $('#pub-summary-en').value,
      content_ru: $('#pub-content-ru').value,
      content_en: $('#pub-content-en').value,
      category_slug: $('#pub-category').value,
      project_id: $('#pub-project').value,
      cover: $('#pub-cover').value.trim(),
      status: forceStatus || $('#pub-status-select').value,
      published_at: $('#pub-date').value || null,
      tags: $$('#pub-tags input:checked').map(input => input.value),
    };
  }

  function persistDraftSoon() {
    clearTimeout(editor.storageTimer);
    editor.storageTimer = setTimeout(persistDraft, STORAGE_DELAY);
  }

  function persistDraft() {
    if (!editorIsOpen()) return;
    if (!editor.dirty && !editor.saving) {
      clearPersistedDraft();
      return;
    }
    try {
      const record = {
        version: 1,
        savedAt: new Date().toISOString(),
        slug: editor.slug,
        dirty: true,
        lang: editor.lang,
        mode: editor.mode,
        paramsOpen: editor.paramsOpen,
        values: collectForm(),
      };
      window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(record));
    } catch (error) {
      // The form remains fully usable without the reload safety net. Autosave
      // and manual save still protect the publication on the server.
    }
  }

  function clearPersistedDraft() {
    try {
      window.sessionStorage.removeItem(DRAFT_KEY);
    } catch (error) {
      // Storage can be unavailable in hardened browser contexts.
    }
  }

  function readPersistedDraft() {
    try {
      const raw = window.sessionStorage.getItem(DRAFT_KEY);
      if (!raw) return null;
      const record = JSON.parse(raw);
      if (!record || record.version !== 1 || !record.values || typeof record.values !== 'object') {
        clearPersistedDraft();
        return null;
      }
      if (record.lang !== 'en' && record.lang !== 'ru') record.lang = 'ru';
      if (record.mode !== 'preview') record.mode = 'edit';
      return record;
    } catch (error) {
      clearPersistedDraft();
      return null;
    }
  }

  function restoreDraftAfterLoad() {
    if (editorIsOpen()) return false;
    const record = readPersistedDraft();
    if (!record) return false;
    openEditor(null, {draft: record});
    return true;
  }

  // -------------------------------------------------------------------------
  // Language, mode and metadata panel
  // -------------------------------------------------------------------------

  function captureLanguageState() {
    const panel = $(`[data-lang-panel="${editor.lang}"]`);
    if (!panel) return;
    const fields = {};
    panel.querySelectorAll('input, textarea').forEach(field => {
      if (!field.id) return;
      fields[field.id] = {
        start: typeof field.selectionStart === 'number' ? field.selectionStart : null,
        end: typeof field.selectionEnd === 'number' ? field.selectionEnd : null,
        scrollTop: field.scrollTop,
        scrollLeft: field.scrollLeft,
      };
    });
    const active = document.activeElement;
    const activeId = active && panel.contains(active) && active.id
      ? active.id
      : (editor.lastFocusedId && panel.contains($('#' + editor.lastFocusedId)) ? editor.lastFocusedId : '');
    editor.langState[editor.lang] = {activeId, fields};
  }

  function restoreLanguageState(lang) {
    if (editor.mode !== 'edit') return;
    const panel = $(`[data-lang-panel="${lang}"]`);
    if (!panel || panel.classList.contains('hidden')) return;
    const state = editor.langState[lang];
    const previousSuffix = lang === 'ru' ? 'en' : 'ru';
    const fallbackId = editor.lastFocusedId.replace(new RegExp(`-${previousSuffix}$`), `-${lang}`);
    const targetId = state?.activeId || fallbackId;
    const target = targetId ? $('#' + targetId) : null;
    if (!target || !panel.contains(target) || target.closest('.hidden')) return;
    if (state) {
      panel.querySelectorAll('input, textarea').forEach(field => {
        const saved = state.fields[field.id];
        if (!saved) return;
        if (field.tagName === 'TEXTAREA') {
          field.scrollTop = saved.scrollTop || 0;
          field.scrollLeft = saved.scrollLeft || 0;
        }
      });
    }
    try {
      target.focus({preventScroll: true});
      const savedSelection = state?.fields[target.id];
      if (typeof savedSelection?.start === 'number') {
        target.setSelectionRange(savedSelection.start, savedSelection.end ?? savedSelection.start);
      }
    } catch (error) {
      target.focus({preventScroll: true});
    }
    editor.lastFocusedId = target.id;
    if (state && target.tagName === 'TEXTAREA') {
      const saved = state.fields[target.id];
      if (saved) {
        requestAnimationFrame(() => {
          if (!editorIsOpen() || editor.mode !== 'edit' || editor.lang !== lang) return;
          target.scrollTop = saved.scrollTop || 0;
          target.scrollLeft = saved.scrollLeft || 0;
        });
      }
    }
  }

  function applyLanguageUi() {
    $$('.lang-tab').forEach(tab => {
      const active = tab.dataset.lang === editor.lang;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-pressed', String(active));
    });
    $$('[data-lang-panel]').forEach(panel => {
      panel.classList.toggle('hidden', panel.dataset.langPanel !== editor.lang);
    });
    $$('[data-preview-document]').forEach(panel => {
      panel.classList.toggle('hidden', editor.mode !== 'preview' || panel.dataset.previewDocument !== editor.lang);
    });
  }

  function switchLanguage(lang) {
    if (lang !== 'ru' && lang !== 'en') return;
    if (lang === editor.lang) {
      if (editor.mode === 'edit') restoreLanguageState(lang);
      return;
    }
    captureLanguageState();
    editor.lang = lang;
    applyLanguageUi();
    updateStats();
    syncPreviewCopy();
    persistDraft();
    if (editor.mode === 'preview') {
      loadMarkdownPreview(lang, true);
    } else {
      restoreLanguageState(lang);
    }
  }

  function applyEditorModeUi() {
    $$('[data-edit-only]').forEach(node => node.classList.toggle('hidden', editor.mode !== 'edit'));
    $$('[data-preview-document]').forEach(node => {
      node.classList.toggle('hidden', editor.mode !== 'preview' || node.dataset.previewDocument !== editor.lang);
    });
    $$('[data-editor-mode]').forEach(button => {
      const active = button.dataset.editorMode === editor.mode;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  function setEditorMode(mode, {persist = true} = {}) {
    if (mode !== 'preview') mode = 'edit';
    if (editor.mode === mode) {
      if (mode === 'preview') loadMarkdownPreview(editor.lang, true);
      else restoreLanguageState(editor.lang);
      return;
    }
    if (editor.mode === 'edit') captureLanguageState();
    if (mode !== 'preview') previewRequest += 1;
    editor.mode = mode;
    applyEditorModeUi();
    if (mode === 'preview') {
      syncPreviewCopy();
      loadMarkdownPreview(editor.lang, true);
    } else {
      restoreLanguageState(editor.lang);
    }
    if (persist) persistDraft();
  }

  function setParamsOpen(open, {persist = true} = {}) {
    editor.paramsOpen = Boolean(open);
    const panel = $('#pub-params');
    const toggle = $('#pub-params-toggle');
    panel.classList.toggle('hidden', !editor.paramsOpen);
    panel.setAttribute('aria-hidden', String(!editor.paramsOpen));
    $('#pub-editor').classList.toggle('params-open', editor.paramsOpen);
    toggle.classList.toggle('is-active', editor.paramsOpen);
    toggle.setAttribute('aria-expanded', String(editor.paramsOpen));
    if (persist) persistDraft();
  }

  // -------------------------------------------------------------------------
  // Markdown preview
  // -------------------------------------------------------------------------

  async function loadMarkdownPreview(lang, force = false) {
    const pane = $(`[data-markdown-pane="${lang}"]`);
    if (!pane) return;
    const request = ++previewRequest;
    const status = $(`[data-preview-status="${lang}"]`);
    pane.innerHTML = '<p class="preview-placeholder">Формирую предпросмотр…</p>';
    if (status) status.textContent = '';
    const markdown = $(`#pub-content-${lang}`)?.value || '';
    if (!markdown.trim()) {
      pane.innerHTML = '<p class="preview-placeholder">Пока нечего показывать. Начните писать в режиме «Редактор».</p>';
      if (status) status.textContent = 'Предпросмотр пуст.';
      return;
    }
    try {
      const data = await api('/api/admin/markdown-preview', {
        method: 'POST',
        body: JSON.stringify({markdown, lang, renderer: 'visual'}),
      });
      if (request !== previewRequest || lang !== editor.lang || editor.mode !== 'preview') return;
      pane.innerHTML = typeof data.html === 'string' && data.html
        ? data.html
        : '<p class="preview-placeholder">Пока нечего показывать.</p>';
      if (status) status.textContent = 'Предпросмотр обновлён.';
    } catch (error) {
      if (request !== previewRequest || lang !== editor.lang || editor.mode !== 'preview') return;
      pane.textContent = 'Не удалось построить предпросмотр: ' + error.message;
      if (status) status.textContent = 'Ошибка предпросмотра.';
    }
  }

  // -------------------------------------------------------------------------
  // Fill / open / close
  // -------------------------------------------------------------------------

  function setCoverPreview(url) {
    const host = $('#pub-cover-preview');
    if (!url) {
      host.innerHTML = '';
      host.classList.add('hidden');
      return;
    }
    host.innerHTML = `<img src="${esc(url)}" alt="Обложка публикации">`;
    host.classList.remove('hidden');
  }

  function valuesFor(item, draft) {
    const source = draft?.values || item || {};
    const text = key => {
      const value = source[key];
      return value === null || value === undefined ? '' : String(value);
    };
    return {
      slug: text('slug'),
      title_ru: text('title_ru'),
      title_en: text('title_en'),
      summary_ru: text('summary_ru'),
      summary_en: text('summary_en'),
      content_ru: text('content_ru'),
      content_en: text('content_en'),
      category_slug: text('category_slug'),
      project_id: text('project_id'),
      cover: text('cover'),
      status: text('status') || 'draft',
      published_at: text('published_at'),
      tags: Array.isArray(source.tags) ? source.tags.filter(tag => typeof tag === 'string') : [],
    };
  }

  function fillEditor(item = null, draft = null) {
    const values = valuesFor(item, draft);
    editor.slug = item ? item.slug : (draft?.slug || null);
    editor.dirty = Boolean(draft?.dirty);
    editor.saving = false;
    editor.savingKind = '';
    editor.revision = 0;
    editor.lang = draft?.lang === 'en' ? 'en' : 'ru';
    editor.mode = draft?.mode === 'preview' ? 'preview' : 'edit';
    editor.paramsOpen = Boolean(draft?.paramsOpen);
    editor.langState = {ru: null, en: null};
    editor.lastFocusedId = '';
    clearTimeout(editor.autosaveTimer);
    clearTimeout(editor.storageTimer);

    renderEditorOptions();

    $('#pub-slug').value = values.slug;
    $('#pub-category').value = values.category_slug
      || categories.find(category => category.slug === 'notes')?.slug
      || categories[0]?.slug
      || '';
    $('#pub-project').value = values.project_id || '';
    $('#pub-status-select').value = values.status === 'published' ? 'published' : 'draft';
    $('#pub-date').value = values.published_at ? toLocalInput(values.published_at) : '';
    $('#pub-cover').value = values.cover;
    setCoverPreview(values.cover);
    $('#pub-title-ru').value = values.title_ru;
    $('#pub-summary-ru').value = values.summary_ru;
    $('#pub-content-ru').value = values.content_ru;
    $('#pub-title-en').value = values.title_en;
    $('#pub-summary-en').value = values.summary_en;
    $('#pub-content-en').value = values.content_en;

    const selected = new Set(values.tags);
    $$('#pub-tags input').forEach(input => { input.checked = selected.has(input.value); });

    $$('[data-markdown-pane]').forEach(pane => { pane.innerHTML = ''; });
    $$('[data-preview-status]').forEach(status => { status.textContent = ''; });
    applyLanguageUi();
    applyEditorModeUi();
    setParamsOpen(editor.paramsOpen, {persist: false});
    updateSavedAt(item?.updated_at || draft?.savedAt || '');
    updateLiveUi();

    if (draft) {
      setSaveState('dirty', 'Восстановлены несохранённые изменения.');
    } else if (item) {
      setSaveState('saved', 'Все изменения сохранены.');
    } else {
      editor.dirty = false;
      setSaveState('dirty', 'Новая публикация. Заполните заголовок и начните писать.');
    }
  }

  async function openEditor(slug = null, {draft = null} = {}) {
    try {
      let item = null;
      if (slug && !draft) {
        item = await api(`/api/admin/publications/${encodeURIComponent(slug)}`);
      }
      fillEditor(item, draft);
      editor.opened = true;
      $('#pub-editor').classList.remove('hidden');
      document.body.classList.add('editor-open');
      document.documentElement.classList.add('modal-open');
      updateLiveUi();
      if (editor.mode === 'preview') {
        loadMarkdownPreview(editor.lang, true);
      } else if (!draft && !slug) {
        requestAnimationFrame(() => $('#pub-title-ru').focus());
      } else {
        restoreLanguageState(editor.lang);
      }
      if (draft) toast('Восстановлены несохранённые изменения.');
    } catch (error) {
      editor.opened = false;
      toast(error.message, 'error');
    }
  }

  function closeEditor(force = false, {preserveDraft = false} = {}) {
    if (!editorIsOpen()) return;
    if (!force && editor.saving) {
      toast('Дождитесь завершения сохранения.', 'error');
      return;
    }
    if (!force && editor.dirty && !window.confirm('Закрыть редактор и потерять несохранённые изменения?')) return;
    if (preserveDraft) {
      persistDraft();
    } else {
      clearPersistedDraft();
    }
    clearTimeout(editor.autosaveTimer);
    clearTimeout(editor.storageTimer);
    previewRequest += 1;
    editor.opened = false;
    editor.slug = null;
    editor.dirty = false;
    editor.saving = false;
    editor.savingKind = '';
    editor.mode = 'edit';
    editor.paramsOpen = false;
    editor.langState = {ru: null, en: null};
    $('#pub-editor').classList.add('hidden');
    document.body.classList.remove('editor-open');
    document.documentElement.classList.remove('modal-open');
    document.title = 'Публикации - CMS stakanyash';
    if (!$('#app').classList.contains('hidden')) $('#new-publication').focus();
  }

  // -------------------------------------------------------------------------
  // Save / publish
  // -------------------------------------------------------------------------

  function updateBusy() {
    const saveButton = $('#pub-save');
    const publishButton = $('#pub-publish');
    saveButton.disabled = editor.saving;
    publishButton.disabled = editor.saving;
    saveButton.classList.toggle('is-busy', editor.saving);
    publishButton.classList.toggle('is-busy', editor.saving);
    saveButton.setAttribute('aria-busy', String(editor.saving));
    publishButton.setAttribute('aria-busy', String(editor.saving));
    saveButton.textContent = editor.saving ? 'Сохраняю…' : 'Сохранить';
    publishButton.textContent = editor.saving ? 'Сохраняю…' : 'Опубликовать';
    $('#pub-form').setAttribute('aria-busy', String(editor.saving));
  }

  async function saveEditor({autosave = false, forceStatus = null} = {}) {
    if (editor.saving || !editorIsOpen()) return false;
    const status = forceStatus || $('#pub-status-select').value;
    if (autosave && status !== 'draft') return false;
    const payload = collectForm(autosave ? 'draft' : status);
    if (autosave && !payload.title_ru.trim() && !payload.title_en.trim()) return false;
    const revisionAtStart = editor.revision;
    const targetSlug = editor.slug;
    editor.saving = true;
    editor.savingKind = autosave ? 'autosave' : 'manual';
    updateBusy();
    setSaveState('saving', autosave ? 'Автосохранение черновика…' : 'Выполняется сохранение…');
    try {
      const url = targetSlug
        ? `/api/admin/publications/${encodeURIComponent(targetSlug)}`
        : '/api/admin/publications';
      const result = await api(url, {
        method: targetSlug ? 'PUT' : 'POST',
        body: JSON.stringify(payload),
      });
      editor.slug = result.slug || targetSlug;
      $('#pub-slug').value = editor.slug;
      if (!autosave) $('#pub-status-select').value = result.status || payload.status;
      updateSavedAt(result.updated_at || new Date().toISOString());
      const unchanged = editor.revision === revisionAtStart && editor.slug === result.slug;
      if (unchanged) {
        editor.dirty = false;
        clearTimeout(editor.autosaveTimer);
        clearPersistedDraft();
        setSaveState('saved', autosave
          ? `Черновик автоматически сохранён в ${formatTime()}.`
          : 'Все изменения сохранены.');
      } else {
        editor.dirty = true;
        setSaveState('dirty', 'Сохранена предыдущая версия. Новые изменения ещё не сохранены.');
        persistDraft();
        scheduleAutosave();
      }
      updateLiveUi();
      if (!autosave) toast('Публикация сохранена.');
      reloadPublications().catch(() => {});
      return true;
    } catch (error) {
      editor.dirty = true;
      setSaveState('error', error.message || 'Ошибка сохранения.');
      setEditorNotice(error.message, true);
      persistDraft();
      if (!autosave) toast(error.message, 'error');
      return false;
    } finally {
      editor.saving = false;
      editor.savingKind = '';
      updateBusy();
    }
  }

  async function publishEditor() {
    const previousStatus = $('#pub-status-select').value;
    const ok = await saveEditor({forceStatus: 'published'});
    if (!ok) {
      $('#pub-status-select').value = previousStatus;
      updateChrome();
    }
  }

  // -------------------------------------------------------------------------
  // Cover upload and public preview
  // -------------------------------------------------------------------------

  async function uploadCover(file) {
    if (!file) return;
    const button = $('#pub-cover-upload');
    const previous = button.textContent;
    button.disabled = true;
    button.textContent = 'Загружаю…';
    setEditorNotice('Загружаю обложку…');
    try {
      const form = new FormData();
      form.append('file', file);
      const response = await fetch('/api/admin/upload', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'X-CSRF-Token': csrf},
        body: form,
      });
      let data = {};
      try { data = await response.json(); } catch (error) { data = {}; }
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
      if (!data.url) throw new Error('Сервер не вернул URL файла.');
      $('#pub-cover').value = data.url;
      setCoverPreview(data.url);
      markDirty();
      setEditorNotice('Обложка загружена. Сохраните публикацию.');
    } catch (error) {
      setEditorNotice('Ошибка загрузки: ' + error.message, true);
      toast(error.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = previous;
      $('#pub-cover-file').value = '';
    }
  }

  function openPublicationPreview() {
    persistDraft();
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = '/admin/publication-preview';
    form.target = '_blank';
    form.hidden = true;
    const csrfInput = document.createElement('input');
    csrfInput.type = 'hidden';
    csrfInput.name = 'csrf';
    csrfInput.value = csrf;
    const dataInput = document.createElement('input');
    dataInput.type = 'hidden';
    dataInput.name = 'publication';
    dataInput.value = JSON.stringify(collectForm());
    const langInput = document.createElement('input');
    langInput.type = 'hidden';
    langInput.name = 'lang';
    langInput.value = editor.lang;
    form.append(csrfInput, dataInput, langInput);
    document.body.appendChild(form);
    form.submit();
    form.remove();
  }

  // -------------------------------------------------------------------------
  // Publications list and taxonomy
  // -------------------------------------------------------------------------

  async function togglePublication(slug) {
    try {
      const item = await api(`/api/admin/publications/${encodeURIComponent(slug)}`);
      const nextStatus = item.status === 'published' ? 'draft' : 'published';
      const payload = {
        slug: item.slug,
        title_ru: item.title_ru,
        title_en: item.title_en,
        summary_ru: item.summary_ru,
        summary_en: item.summary_en,
        content_ru: item.content_ru,
        content_en: item.content_en,
        category_slug: item.category_slug,
        project_id: item.project_id || '',
        cover: item.cover,
        status: nextStatus,
        published_at: item.published_at || null,
        tags: item.tags || [],
      };
      await api(`/api/admin/publications/${encodeURIComponent(slug)}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      toast(nextStatus === 'published' ? 'Публикация опубликована.' : 'Публикация снята с публикации.');
      await reloadPublications();
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  async function deletePublication(slug) {
    if (!window.confirm(`Удалить публикацию «${slug}»?`)) return;
    try {
      await api(`/api/admin/publications/${encodeURIComponent(slug)}`, {method: 'DELETE'});
      toast('Публикация удалена.');
      await reloadPublications();
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  async function saveTaxonomyItem(kind, slug, payload) {
    try {
      await api(`/api/admin/publication-${kind}/${encodeURIComponent(slug)}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      });
      toast('Изменения сохранены.');
      await reloadTaxonomy();
    } catch (error) {
      setStatus(kind === 'categories' ? 'category-status' : 'tag-status', error.message, true);
      toast(error.message, 'error');
    }
  }

  async function addTaxonomyItem(kind, payload) {
    try {
      await api(`/api/admin/publication-${kind}`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      toast(kind === 'categories' ? 'Категория добавлена.' : 'Тег добавлен.');
      await reloadTaxonomy();
      return true;
    } catch (error) {
      setStatus(kind === 'categories' ? 'category-status' : 'tag-status', error.message, true);
      toast(error.message, 'error');
      return false;
    }
  }

  async function deleteTaxonomyItem(kind, slug) {
    if (!window.confirm(`Удалить ${kind === 'categories' ? 'категорию' : 'тег'} «${slug}»?`)) return;
    try {
      const result = await api(`/api/admin/publication-${kind}/${encodeURIComponent(slug)}`, {method: 'DELETE'});
      toast(kind === 'categories'
        ? `Категория удалена${result.reassigned ? `, публикаций перенесено: ${result.reassigned}` : ''}.`
        : `Тег удалён${result.removed_from ? `, отвязан от публикаций: ${result.removed_from}` : ''}.`);
      await reloadTaxonomy();
    } catch (error) {
      setStatus(kind === 'categories' ? 'category-status' : 'tag-status', error.message, true);
      toast(error.message, 'error');
    }
  }

  // -------------------------------------------------------------------------
  // Events
  // -------------------------------------------------------------------------

  function bindEvents() {
    $('#login-form').addEventListener('submit', async event => {
      event.preventDefault();
      const button = event.submitter || $('#login-form button');
      button.disabled = true;
      setStatus('login-status', 'Проверяю пароль…');
      try {
        const response = await fetch('/api/admin/login', {
          method: 'POST',
          credentials: 'same-origin',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({password: $('#password').value}),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
        csrf = data.csrf;
        $('#password').value = '';
        setStatus('login-status', '');
        show(true);
        await loadAll();
        restoreDraftAfterLoad();
      } catch (error) {
        setStatus('login-status', error.message, true);
      } finally {
        button.disabled = false;
      }
    });

    $('#logout').addEventListener('click', async () => {
      try { await api('/api/admin/logout', {method: 'POST'}); } catch (error) { /* ignore */ }
      csrf = '';
      clearPersistedDraft();
      show(false);
    });

    $$('.tab').forEach(button => button.addEventListener('click', () => {
      $$('.tab').forEach(tab => tab.classList.toggle('is-active', tab === button));
      $('#posts-panel').classList.toggle('hidden', button.dataset.tab !== 'posts');
      $('#taxonomy-panel').classList.toggle('hidden', button.dataset.tab !== 'taxonomy');
    }));

    $('#new-publication').addEventListener('click', () => openEditor());
    $('#filter-status').addEventListener('change', event => { filters.status = event.target.value; renderPublications(); });
    $('#filter-category').addEventListener('change', event => { filters.category = event.target.value; renderPublications(); });
    $('#filter-tag').addEventListener('change', event => { filters.tag = event.target.value; renderPublications(); });
    let searchTimer = null;
    $('#filter-search').addEventListener('input', event => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { filters.q = event.target.value; renderPublications(); }, 150);
    });
    $('#filter-reset').addEventListener('click', () => {
      filters.status = ''; filters.category = ''; filters.tag = ''; filters.q = '';
      fillFilters(); renderPublications();
    });

    $('#publication-list').addEventListener('click', event => {
      const edit = event.target.closest('[data-edit]');
      if (edit) { openEditor(edit.dataset.edit); return; }
      const toggle = event.target.closest('[data-toggle]');
      if (toggle) { togglePublication(toggle.dataset.toggle); return; }
      const remove = event.target.closest('[data-delete]');
      if (remove) { deletePublication(remove.dataset.delete); }
    });

    $('#pub-form').addEventListener('submit', event => {
      event.preventDefault();
      saveEditor();
    });
    $('#pub-close').addEventListener('click', () => closeEditor());
    $('#pub-cancel').addEventListener('click', () => closeEditor());
    $('#pub-publish').addEventListener('click', publishEditor);
    $('#pub-preview').addEventListener('click', openPublicationPreview);
    $('#pub-slug-generate').addEventListener('click', () => {
      const title = $('#pub-title-ru').value.trim() || $('#pub-title-en').value.trim();
      $('#pub-slug').value = slugify(title);
      markDirty();
    });
    $('#pub-cover-upload').addEventListener('click', () => $('#pub-cover-file').click());
    $('#pub-cover-file').addEventListener('change', event => uploadCover(event.target.files[0]));
    $('#pub-cover').addEventListener('input', () => { setCoverPreview($('#pub-cover').value.trim()); markDirty(); });

    $('#pub-form').addEventListener('input', event => {
      if (event.target.id === 'pub-cover-file') return;
      if (event.target.matches('input, textarea, select')) markDirty();
    });
    $('#pub-form').addEventListener('change', event => {
      if (event.target.id === 'pub-cover-file') return;
      if (event.target.id === 'pub-status-select') {
        if (event.target.value !== 'draft') clearTimeout(editor.autosaveTimer);
        updateChrome();
      }
      if (event.target.matches('input, textarea, select')) markDirty();
    });
    $('#pub-form').addEventListener('focusin', event => {
      if (event.target.id && event.target.matches('input, textarea, select')) {
        editor.lastFocusedId = event.target.id;
      }
    });

    $$('.lang-tab').forEach(button => {
      button.addEventListener('click', () => switchLanguage(button.dataset.lang));
    });
    $$('[data-editor-mode]').forEach(button => {
      button.addEventListener('click', () => setEditorMode(button.dataset.editorMode));
    });

    $('#pub-params-toggle').addEventListener('click', () => setParamsOpen(!editor.paramsOpen));
    $('#pub-params-close').addEventListener('click', () => setParamsOpen(false));

    document.addEventListener('keydown', event => {
      if (!editorIsOpen()) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        saveEditor();
        return;
      }
      if (event.key === 'Escape') {
        if (editor.paramsOpen) {
          setParamsOpen(false);
        } else if (!window.confirm('Закрыть редактор?')) {
          return;
        } else {
          closeEditor(true);
        }
      }
    });

    window.addEventListener('beforeunload', () => {
      if (editorIsOpen()) persistDraft();
    });
    window.addEventListener('pagehide', () => {
      if (editorIsOpen()) persistDraft();
    });

    $('#category-add-form').addEventListener('submit', async event => {
      event.preventDefault();
      const nameRu = $('#category-name-ru').value.trim();
      const nameEn = $('#category-name-en').value.trim();
      if (!nameRu) return;
      if (await addTaxonomyItem('categories', {name_ru: nameRu, name_en: nameEn || nameRu})) {
        $('#category-name-ru').value = '';
        $('#category-name-en').value = '';
      }
    });
    $('#tag-add-form').addEventListener('submit', async event => {
      event.preventDefault();
      const nameRu = $('#tag-name-ru').value.trim();
      const nameEn = $('#tag-name-en').value.trim();
      if (!nameRu && !nameEn) return;
      if (await addTaxonomyItem('tags', {name_ru: nameRu || nameEn, name_en: nameEn || nameRu})) {
        $('#tag-name-ru').value = '';
        $('#tag-name-en').value = '';
      }
    });
    $('#category-list').addEventListener('click', event => {
      const row = event.target.closest('[data-category]');
      if (!row) return;
      if (event.target.closest('[data-save-category]')) {
        saveTaxonomyItem('categories', row.dataset.category, {
          name_ru: row.querySelector('[data-category-name-ru]').value,
          name_en: row.querySelector('[data-category-name-en]').value,
          sort_order: Number(row.querySelector('[data-category-order]').value) || 0,
        });
      } else if (event.target.closest('[data-delete-category]')) {
        deleteTaxonomyItem('categories', row.dataset.category);
      }
    });
    $('#tag-list').addEventListener('click', event => {
      const row = event.target.closest('[data-tag]');
      if (!row) return;
      if (event.target.closest('[data-save-tag]')) {
        saveTaxonomyItem('tags', row.dataset.tag, {
          name_ru: row.querySelector('[data-tag-name-ru]').value,
          name_en: row.querySelector('[data-tag-name-en]').value,
        });
      } else if (event.target.closest('[data-delete-tag]')) {
        deleteTaxonomyItem('tags', row.dataset.tag);
      }
    });
  }

  async function boot() {
    bindEvents();
    try {
      const response = await fetch('/api/admin/session', {credentials: 'same-origin'});
      if (!response.ok) throw new Error('auth');
      const data = await response.json();
      if (!data.authenticated) { show(false); return; }
      csrf = data.csrf;
      show(true);
      await loadAll();
      restoreDraftAfterLoad();
    } catch (error) {
      show(false);
    }
  }

  boot();
})();
