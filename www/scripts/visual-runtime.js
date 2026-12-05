/* Visual site builder runtime.
 *
 * It never renders user-provided HTML. Text is written with textContent,
 * links/images are attribute values validated by the CMS, and custom elements
 * are created from a fixed component list. Public pages only ever read the
 * published visual document; drafts are used only inside authenticated preview.
 */
(() => {
  'use strict';

  const params = new URLSearchParams(location.search);
  const inIframe = window.parent !== window;
  const builderMode = inIframe && (
    window.__VISUAL_EDIT__ === true || params.get('visual_edit') === '1'
  );
  const previewMode = !builderMode && window.__VISUAL_PREVIEW__ === true;
  const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/;
  const PAGE_KEYS = new Set(['home', 'catalog', 'publications', 'links', 'project', 'publication']);
  const CUSTOM_TYPES = new Set(['section', 'container', 'row', 'grid', 'heading',
    'text', 'eyebrow', 'button', 'image', 'spacer', 'divider', 'project-grid',
    'social-links', 'clone']);
  const CSS_PROPS = new Set([
    'color', 'background-color', 'border-color', 'border-top-color',
    'border-right-color', 'border-bottom-color', 'border-left-color',
    'font-size', 'font-family', 'font-weight', 'font-style', 'line-height',
    'letter-spacing', 'text-align', 'text-transform', 'opacity',
    'border-width', 'border-style', 'border-radius', 'box-shadow',
    'padding-top', 'padding-right', 'padding-bottom', 'padding-left',
    'margin-top', 'margin-right', 'margin-bottom', 'margin-left',
    'width', 'height', 'min-width', 'min-height', 'max-width', 'max-height',
    'display', 'flex-direction', 'flex-wrap', 'justify-content',
    'align-items', 'align-content', 'gap', 'row-gap', 'column-gap', 'order',
    'flex-grow', 'flex-shrink', 'grid-template-columns', 'object-fit',
  ]);
  const UNSAFE_CSS = [';', '{', '}', '<', '>', '\\', 'url(', 'expression',
    '@', '/*', '*/', '!important'];
  const state = {
    page: null,
    lang: null,
    doc: null,
    pendingDoc: null,
    tree: [],
    treeById: new Map(),
    customById: new Map(),
    rendered: {},
    styleEl: null,
    selectedId: null,
    hovered: null,
    draggingId: null,
    marker: null,
    readySentFor: '',
  };

  const byId = id => {
    if (!ID_RE.test(String(id || ''))) return null;
    return document.querySelector(`[data-visual-id="${id}"]`);
  };

  const post = message => {
    if (!builderMode) return;
    try {
      window.parent.postMessage(message, location.origin);
    } catch (error) {
      console.warn('[visual] postMessage failed', error);
    }
  };

  function cssValue(prop, value) {
    if (!CSS_PROPS.has(prop)) return '';
    if (typeof value !== 'string') value = String(value ?? '');
    const text = value.trim();
    if (!text || text.length > 200) return '';
    const lowered = text.toLowerCase();
    if (UNSAFE_CSS.some(token => lowered.includes(token))) return '';
    return text;
  }

  function styleText(styles, mode) {
    if (!styles || typeof styles !== 'object') return '';
    const values = styles[mode];
    if (!values || typeof values !== 'object') return '';
    const parts = [];
    for (const [prop, value] of Object.entries(values)) {
      const safe = cssValue(prop, value);
      if (safe) parts.push(`${prop}:${safe}!important`);
    }
    return parts.join(';');
  }

  function selectorFor(id) {
    if (!ID_RE.test(String(id || ''))) return '';
    return `html body [data-visual-id="${id}"]`;
  }

  function documentCss(doc, builder) {
    if (!doc || typeof doc !== 'object') return '';
    const blocks = [];
    const entries = [];
    if (doc.overrides && typeof doc.overrides === 'object') {
      for (const [id, override] of Object.entries(doc.overrides)) {
        if (!override || typeof override !== 'object') continue;
        entries.push([id, override.styles || {},
          Boolean(override.hidden || override.deleted)]);
      }
    }
    if (Array.isArray(doc.custom)) {
      for (const item of doc.custom) {
        if (!item || typeof item !== 'object') continue;
        entries.push([item.id, item.styles || {}, Boolean(item.hidden)]);
      }
    }
    for (const [id, styles, hidden] of entries) {
      const selector = selectorFor(id);
      if (!selector) continue;
      const desktop = styleText(styles, 'desktop');
      const tablet = styleText(styles, 'tablet');
      const mobile = styleText(styles, 'mobile');
      if (desktop) blocks.push(`${selector}{${desktop}}`);
      if (tablet) blocks.push(`@media (max-width: 900px){${selector}{${tablet}}}`);
      if (mobile) blocks.push(`@media (max-width: 640px){${selector}{${mobile}}}`);
      if (hidden) blocks.push(`${selector}{display:none!important}`);
    }
    if (builder) {
      blocks.push(
        '[data-visual-id]{cursor:pointer;user-select:none}',
        '[data-visual-id].cms-visual-hover{outline:1px dashed #78aaa4!important;outline-offset:2px}',
        '[data-visual-id].cms-visual-selected{outline:2px solid #f0a98e!important;outline-offset:2px}',
        '.cms-visual-drop-target{outline:2px dashed #78aaa4!important;outline-offset:-2px}',
        '.cms-visual-drop-marker{height:3px;margin:3px 0;border-radius:2px;background:#f0a98e;box-shadow:0 0 0 2px rgba(240,169,142,.2);pointer-events:none}'
      );
    }
    return blocks.join('\n');
  }

  function ensureStyleTag() {
    if (!state.styleEl || !state.styleEl.isConnected) {
      const style = document.createElement('style');
      style.id = 'cms-visual-style';
      const nonce = window.__VISUAL_STYLE_NONCE__;
      if (typeof nonce === 'string' && nonce) style.setAttribute('nonce', nonce);
      document.head.appendChild(style);
      state.styleEl = style;
    }
    return state.styleEl;
  }

  function setRuntimeCss(css) {
    ensureStyleTag().textContent = css || '';
  }

  function clearRuntimeCss() {
    if (state.styleEl) {
      state.styleEl.remove();
      state.styleEl = null;
    }
  }

  function setTextPreservingChildren(element, text) {
    if (!element) return;
    const childElements = Array.from(element.childNodes).filter(node => node.nodeType === 1);
    if (!childElements.length) {
      element.textContent = text;
      return;
    }
    let textNode = Array.from(element.childNodes).find(node =>
      node.nodeType === 3 && node.nodeValue.trim()
    );
    if (!textNode) {
      textNode = document.createTextNode('');
      element.insertBefore(textNode, element.firstChild);
    }
    textNode.nodeValue = text;
  }

  function safeUrl(value, image = false) {
    const text = String(value || '').trim();
    if (!text) return '';
    if (text.startsWith('//') || text.startsWith('\\\\')) return '';
    if (text.startsWith('/') || text.startsWith('#')) return text;
    const match = /^([a-z][a-z0-9+.-]*):/i.exec(text);
    if (!match) return '';
    const scheme = match[1].toLowerCase();
    const allowed = image ? ['http', 'https'] : ['http', 'https', 'mailto', 'tel'];
    return allowed.includes(scheme) ? text : '';
  }

  function visualFields(element) {
    const fields = [];
    if (!element) return fields;
    if (element.matches && element.matches('[data-visual-field]')) fields.push(element);
    element.querySelectorAll('[data-visual-field]').forEach(field => fields.push(field));
    return fields;
  }

  function initialContent(element, role) {
    const content = {};
    if (role === 'text' || role === 'heading' || role === 'link' || role === 'button') {
      content.text = String(element.textContent || '');
    }
    if (role === 'link' || role === 'button') {
      content.href = element.getAttribute('href') || '';
    }
    if (role === 'image') {
      content.src = element.getAttribute('src') || '';
      content.alt = element.getAttribute('alt') || '';
    }
    const fields = {};
    visualFields(element).forEach(field => {
      const key = field.dataset.visualField;
      if (!key) return;
      fields[key] = {
        value: String(field.textContent || ''),
        label: field.dataset.visualFieldLabel || key,
      };
    });
    if (Object.keys(fields).length) content.fields = fields;
    return content;
  }

  function discover() {
    const elements = Array.from(document.querySelectorAll('[data-visual-id]'));
    const unique = [];
    const seen = new Set();
    for (const element of elements) {
      const id = element.dataset.visualId;
      if (!ID_RE.test(String(id || '')) || seen.has(id)) continue;
      seen.add(id);
      unique.push(element);
      if (!Object.prototype.hasOwnProperty.call(element, '__visualInitial')) {
        const role = element.dataset.visualRole || 'container';
        element.__visualOriginalParent = element.parentNode;
        element.__visualOriginalIndex = element.parentNode
          ? Array.prototype.indexOf.call(element.parentNode.children, element)
          : -1;
        element.__visualInitial = {
          hidden: element.hidden,
          content: initialContent(element, role),
        };
        if (['text', 'heading', 'link', 'button'].includes(role)) {
          element.__visualInitialHtml = element.innerHTML;
        }
      }
      if (builderMode && element.dataset.visualLocked !== '1') {
        element.setAttribute('draggable', 'true');
      }
    }
    const tree = [];
    const map = new Map();
    for (const element of unique) {
      const id = element.dataset.visualId;
      const role = element.dataset.visualRole || 'container';
      const parentElement = element.parentElement
        ? element.parentElement.closest('[data-visual-id]')
        : null;
      const parentId = parentElement ? parentElement.dataset.visualId : 'root';
      const siblings = unique.filter(candidate => {
        const candidateParent = candidate.parentElement
          ? candidate.parentElement.closest('[data-visual-id]')
          : null;
        return (candidateParent ? candidateParent.dataset.visualId : 'root') === parentId;
      });
      const node = {
        id,
        label: element.dataset.visualLabel || id,
        role,
        container: element.dataset.visualContainer === '1',
        locked: element.dataset.visualLocked === '1',
        dynamic: role === 'dynamic',
        parent: parentId,
        order: Math.max(0, siblings.indexOf(element)),
        initial: element.__visualInitial.content || {},
      };
      tree.push(node);
      map.set(id, node);
    }
    state.tree = tree;
    state.treeById = map;
    return tree;
  }

  function restoreAnchors() {
    for (const node of state.tree) {
      const element = byId(node.id);
      if (!element) continue;
      const initial = element.__visualInitial;
      if (!initial) continue;
      const parent = element.__visualOriginalParent;
      if (parent && parent.isConnected) {
        const index = Math.max(0, element.__visualOriginalIndex || 0);
        const reference = parent.children[index] || null;
        if (reference !== element) parent.insertBefore(element, reference);
      }
      element.hidden = Boolean(initial.hidden);
      const content = initial.content || {};
      if (content.text !== undefined && (node.role === 'text' || node.role === 'heading' ||
          node.role === 'link' || node.role === 'button')) {
        if (typeof element.__visualInitialHtml === 'string' &&
            element.innerHTML !== element.__visualInitialHtml) {
          element.innerHTML = element.__visualInitialHtml;
        }
        element.classList.remove('cms-visual-markdown');
        setTextPreservingChildren(element, content.text);
      }
      if (content.href !== undefined && (node.role === 'link' || node.role === 'button')) {
        element.setAttribute('href', content.href);
      }
      if (content.src !== undefined && node.role === 'image') {
        element.setAttribute('src', content.src);
      }
      if (content.alt !== undefined && node.role === 'image') {
        element.setAttribute('alt', content.alt);
      }
      if (content.fields && typeof content.fields === 'object') {
        visualFields(element).forEach(field => {
          const key = field.dataset.visualField;
          const initialField = content.fields[key];
          if (initialField && initialField.value !== undefined) {
            field.textContent = initialField.value;
          }
        });
      }
      element.classList.remove('cms-visual-hover', 'cms-visual-selected', 'cms-visual-drop-target');
      element.removeAttribute('aria-selected');
    }
  }

  function clearCustom() {
    document.querySelectorAll('[data-visual-custom-node]').forEach(element => element.remove());
    state.customById.clear();
    removeMarker();
  }

  // Allow the public SPA shell to re-capture the language-specific base text
  // of persistent header/footer anchors before applying a document for the
  // other locale. Existing anchors keep working unchanged for the builder.
  function resetInitial(scope) {
    restoreAnchors();
    const root = scope && typeof scope.querySelectorAll === 'function' ? scope : document;
    const elements = [];
    if (root.matches && root.matches('[data-visual-id]')) elements.push(root);
    root.querySelectorAll('[data-visual-id]').forEach(element => elements.push(element));
    for (const element of elements) {
      delete element.__visualInitial;
      delete element.__visualInitialHtml;
      delete element.__visualOriginalParent;
      delete element.__visualOriginalIndex;
    }
    state.selectedId = null;
  }

  function clearAll() {
    restoreAnchors();
    clearCustom();
    clearRuntimeCss();
    state.doc = null;
    state.rendered = {};
    state.selectedId = null;
  }

  function resolveRootParent() {
    return byId('page.main') || document.querySelector('#app main.wrap') ||
      document.querySelector('main.wrap') || document.querySelector('#app') || document.body;
  }

  function resolveParent(parentId) {
    if (!parentId || parentId === 'root') return resolveRootParent();
    const element = byId(parentId);
    if (element) return element;
    const custom = state.customById.get(parentId);
    if (custom) return custom;
    return resolveRootParent();
  }

  function isContainerElement(element) {
    if (!element) return false;
    if (element === resolveRootParent()) return true;
    return element.dataset.visualContainer === '1' || element.dataset.visualCustomNode === '1';
  }

  function nodeDepth(id, map, guard = 0) {
    if (guard > 12) return 12;
    const node = map.get(id);
    if (!node) return 0;
    const parent = node.parent;
    if (!parent || parent === 'root' || !map.has(parent)) return 0;
    return 1 + nodeDepth(parent, map, guard + 1);
  }

  function createCustomElement(node) {
    if (!node || !CUSTOM_TYPES.has(node.type)) return null;
    const content = node.content || {};
    const markdown = Boolean(content.markdown);
    let element;
    switch (node.type) {
      case 'section':
        element = document.createElement('section');
        element.className = 'section cms-visual-node cms-visual-section';
        break;
      case 'container':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-container';
        break;
      case 'row':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-row';
        break;
      case 'grid':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-grid';
        break;
      case 'heading':
        element = document.createElement('h2');
        element.className = 'cms-visual-node cms-visual-heading' +
          (markdown ? ' cms-visual-markdown' : '');
        break;
      case 'text':
        element = document.createElement(markdown ? 'div' : 'p');
        element.className = 'cms-visual-node cms-visual-text' +
          (markdown ? ' cms-visual-markdown' : '');
        break;
      case 'eyebrow':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-eyebrow eyebrow';
        break;
      case 'button':
        element = document.createElement('a');
        element.className = 'btn cms-visual-node cms-visual-button';
        break;
      case 'image':
        element = document.createElement('img');
        element.className = 'cms-visual-node cms-visual-image';
        element.loading = 'lazy';
        break;
      case 'spacer':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-spacer';
        break;
      case 'divider':
        element = document.createElement('hr');
        element.className = 'cms-visual-node cms-visual-divider';
        break;
      case 'project-grid':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-project-grid';
        break;
      case 'social-links':
        element = document.createElement('div');
        element.className = 'cms-visual-node cms-visual-social-links';
        break;
      case 'clone': {
        const source = byId(node.source);
        if (!source) return null;
        element = source.cloneNode(true);
        element.hidden = false;
        element.removeAttribute('hidden');
        element.removeAttribute('id');
        element.querySelectorAll('[id]').forEach(child => child.removeAttribute('id'));
        element.removeAttribute('data-visual-container');
        element.removeAttribute('data-visual-locked');
        element.removeAttribute('data-visual-custom-node');
        element.querySelectorAll('[data-visual-id]').forEach(child => {
          child.removeAttribute('data-visual-id');
          child.removeAttribute('data-visual-container');
          child.removeAttribute('data-visual-role');
          child.removeAttribute('data-visual-label');
          child.removeAttribute('data-visual-locked');
          child.removeAttribute('data-visual-custom-node');
        });
        element.classList.add('cms-visual-node', 'cms-visual-clone');
        break;
      }
      default:
        return null;
    }
    element.setAttribute('data-visual-id', node.id);
    element.setAttribute('data-visual-custom-node', '1');
    element.setAttribute('data-visual-label', node.type);
    if (builderMode) element.setAttribute('draggable', 'true');
    const container = ['section', 'container', 'row', 'grid'].includes(node.type);
    if (container) {
      element.setAttribute('data-visual-container', '1');
      element.setAttribute('data-visual-role', 'container');
    } else if (node.type === 'heading' || node.type === 'text' || node.type === 'eyebrow') {
      element.setAttribute('data-visual-role', node.type);
    } else if (node.type === 'button') {
      element.setAttribute('data-visual-role', 'button');
    } else if (node.type === 'image') {
      element.setAttribute('data-visual-role', 'image');
    } else {
      element.setAttribute('data-visual-role', 'dynamic');
    }
    if (node.type === 'heading' || node.type === 'text' || node.type === 'eyebrow' ||
        node.type === 'button') {
      const html = (node.type === 'text' || node.type === 'heading') && markdown
        ? state.rendered[node.id] : undefined;
      if (typeof html === 'string') element.innerHTML = html;
      else element.textContent = String(content.text || '');
    }
    if (node.type === 'button') element.setAttribute('href', safeUrl(content.href, false) || '#');
    if (node.type === 'image') {
      const source = safeUrl(content.src, true);
      if (source) element.setAttribute('src', source);
      element.setAttribute('alt', String(content.alt || ''));
    }
    return element;
  }

  function renderCustomNodes() {
    const custom = Array.isArray(state.doc && state.doc.custom) ? state.doc.custom : [];
    const map = new Map();
    for (const node of custom) {
      if (node && typeof node === 'object' && ID_RE.test(String(node.id || ''))) {
        map.set(node.id, node);
      }
    }
    const ordered = Array.from(map.values()).sort((a, b) =>
      nodeDepth(a.id, map) - nodeDepth(b.id, map) ||
      (Number(a.order) || 0) - (Number(b.order) || 0) ||
      String(a.id).localeCompare(String(b.id))
    );
    state.customById.clear();
    for (const node of ordered) {
      if (node.hidden) continue;
      const parentId = node.parent || 'root';
      if (parentId !== 'root' && map.has(parentId) && !state.customById.has(parentId)) {
        continue;
      }
      const element = createCustomElement(node);
      if (!element) continue;
      state.customById.set(node.id, element);
      let parent = resolveParent(parentId);
      if (!isContainerElement(parent)) parent = resolveRootParent();
      if (!parent) continue;
      const order = Math.max(0, Math.min(Number(node.order) || 0, parent.children.length));
      parent.insertBefore(element, parent.children[order] || null);
      if (window.SiteVisualBridge && (node.type === 'project-grid' || node.type === 'social-links')) {
        try {
          window.SiteVisualBridge.renderBlock(node.type, element, node.content || {});
        } catch (error) {
          console.warn('[visual] dynamic block failed', error);
        }
      }
    }
  }

  function applyContentOverride(element, node, override) {
    const content = override && override.content;
    if (!content || typeof content !== 'object') return;
    if (content.text !== undefined && !node.dynamic &&
        ['text', 'heading', 'link', 'button'].includes(node.role)) {
      if (content.markdown && (node.role === 'text' || node.role === 'heading') &&
          typeof state.rendered[node.id] === 'string') {
        element.innerHTML = state.rendered[node.id];
        element.classList.add('cms-visual-markdown');
      } else {
        element.classList.remove('cms-visual-markdown');
        setTextPreservingChildren(element, String(content.text));
      }
    }
    if (content.href !== undefined && ['link', 'button'].includes(node.role)) {
      const target = safeUrl(content.href, false);
      if (target) element.setAttribute('href', target);
    }
    if (content.src !== undefined && node.role === 'image') {
      const target = safeUrl(content.src, true);
      if (target) element.setAttribute('src', target);
    }
    if (content.alt !== undefined && node.role === 'image') {
      element.setAttribute('alt', String(content.alt));
    }
    if (content.fields && typeof content.fields === 'object') {
      visualFields(element).forEach(field => {
        const key = field.dataset.visualField;
        if (key && content.fields[key] !== undefined) {
          field.textContent = String(content.fields[key]);
        }
      });
    }
  }

  function applyAnchors() {
    const overrides = state.doc && state.doc.overrides && typeof state.doc.overrides === 'object'
      ? state.doc.overrides : {};
    const moves = [];
    for (const [id, override] of Object.entries(overrides)) {
      if (!override || typeof override !== 'object') continue;
      const element = byId(id);
      if (!element) continue;
      const node = state.treeById.get(id);
      if (!node) continue;
      if (override.hidden || override.deleted) element.hidden = true;
      applyContentOverride(element, node, override);
      if (override.parent !== undefined || override.order !== undefined) {
        let target = resolveParent(override.parent || (node.parent !== 'root' ? node.parent : 'root'));
        if (!isContainerElement(target) || target === element || element.contains(target)) {
          target = resolveRootParent();
        }
        moves.push({ element, target, order: Number(override.order) || 0 });
      }
    }
    moves.sort((a, b) => a.order - b.order);
    for (const move of moves) {
      const order = Math.max(0, Math.min(move.order, move.target.children.length));
      move.target.insertBefore(move.element, move.target.children[order] || null);
    }
  }

  function applySelection() {
    document.querySelectorAll('.cms-visual-selected').forEach(element => {
      element.classList.remove('cms-visual-selected');
      element.removeAttribute('aria-selected');
    });
    if (!state.selectedId) return;
    const element = byId(state.selectedId);
    if (!element) return;
    element.classList.add('cms-visual-selected');
    element.setAttribute('aria-selected', 'true');
  }

  function applyDoc(doc) {
    if (!doc || typeof doc !== 'object') return;
    if (doc.page && doc.page !== state.page) return;
    if (doc.lang && doc.lang !== state.lang) return;
    state.doc = doc;
    state.rendered = doc.rendered && typeof doc.rendered === 'object' ? doc.rendered : {};
    restoreAnchors();
    clearCustom();
    if (previewMode || builderMode) {
      setRuntimeCss(documentCss(doc, builderMode));
    }
    renderCustomNodes();
    applyAnchors();
    applySelection();
  }

  function buildTreeMessage() {
    return state.tree.map(node => ({
      id: node.id,
      label: node.label,
      role: node.role,
      container: node.container,
      locked: node.locked,
      dynamic: node.dynamic,
      parent: node.parent,
      order: node.order,
      initial: node.initial,
    }));
  }

  function sendReady() {
    const key = `${state.page}:${state.lang}`;
    state.readySentFor = key;
    post({
      type: 'visual:ready',
      page: state.page,
      lang: state.lang,
      tree: buildTreeMessage(),
    });
  }

  function applyPage(page, lang) {
    const normalizedPage = PAGE_KEYS.has(page) ? page : 'home';
    const normalizedLang = lang === 'en' ? 'en' : 'ru';
    const changed = state.page !== normalizedPage || state.lang !== normalizedLang;
    state.page = normalizedPage;
    state.lang = normalizedLang;
    if (changed) {
      state.doc = null;
      state.rendered = {};
      state.pendingDoc = null;
      clearRuntimeCss();
    }
    discover();
    if (builderMode) {
      sendReady();
      const doc = state.pendingDoc || (changed ? window.__VISUAL_PREVIEW_DOCUMENT__ : state.doc);
      if (doc && typeof doc === 'object') {
        if (state.pendingDoc) state.pendingDoc = null;
        applyDoc(doc);
      }
      return;
    }
    if (previewMode) {
      const doc = window.__VISUAL_PREVIEW_DOCUMENT__;
      if (doc && typeof doc === 'object' && doc.page === state.page && doc.lang === state.lang) {
        applyDoc(doc);
      } else {
        clearAll();
      }
      return;
    }
    if (!changed && state.doc) {
      applyDoc(state.doc);
      return;
    }
    const published = window.__CMS_VISUAL_PUBLISHED__;
    if (published && typeof published === 'object'
        && published.page === state.page && published.lang === state.lang) {
      // The published page HTML already contains this document and its CSS.
      // Applying it here is synchronous and happens before the first paint,
      // so no second (asynchronous) layout is ever shown.
      applyDoc(published);
      return;
    }
    clearAll();
  }

  // Used by the public SPA router after it fetches a document for the target
  // route. It forces the fetched document even when the page key and language
  // did not change (for example a publication filter on the same page).
  function applyPublished(page, lang, doc) {
    const normalizedPage = PAGE_KEYS.has(page) ? page : 'home';
    const normalizedLang = lang === 'en' ? 'en' : 'ru';
    const changed = state.page !== normalizedPage || state.lang !== normalizedLang;
    state.page = normalizedPage;
    state.lang = normalizedLang;
    if (changed) {
      state.doc = null;
      state.rendered = {};
      state.pendingDoc = null;
      clearRuntimeCss();
    }
    clearCustom();
    discover();
    if (doc && typeof doc === 'object'
        && doc.page === normalizedPage && doc.lang === normalizedLang) {
      applyDoc(doc);
    } else {
      clearAll();
    }
  }

  function selectElement(element) {
    if (!element) return;
    const id = element.dataset.visualId;
    if (!id) return;
    state.selectedId = id;
    applySelection();
    post({type: 'visual:select', id});
  }

  function setSelected(id) {
    state.selectedId = id || null;
    applySelection();
    const element = byId(state.selectedId);
    if (element) {
      try {
        element.scrollIntoView({block: 'nearest', inline: 'nearest'});
      } catch (error) { /* ignore */ }
    }
  }

  function cleanupDrag() {
    document.querySelectorAll('.cms-visual-drop-target').forEach(element =>
      element.classList.remove('cms-visual-drop-target'));
    removeMarker();
    state.draggingId = null;
  }

  function removeMarker() {
    if (state.marker) {
      state.marker.remove();
      state.marker = null;
    }
  }

  function ensureMarker() {
    if (!state.marker) {
      state.marker = document.createElement('div');
      state.marker.className = 'cms-visual-drop-marker';
    }
    return state.marker;
  }

  function closestVisual(target) {
    return target && target.closest ? target.closest('[data-visual-id]') : null;
  }

  function moveIndexBefore(target, marker, dragged) {
    let index = 0;
    for (const child of target.children) {
      if (child === marker) break;
      if (child !== dragged) index += 1;
    }
    return index;
  }

  if (builderMode) {
    document.addEventListener('click', event => {
      const element = closestVisual(event.target);
      if (!element) return;
      event.preventDefault();
      event.stopPropagation();
      selectElement(element);
    }, true);

    document.addEventListener('mouseover', event => {
      const element = closestVisual(event.target);
      if (!element) return;
      if (state.hovered && state.hovered !== element) {
        state.hovered.classList.remove('cms-visual-hover');
      }
      state.hovered = element;
      if (!element.classList.contains('cms-visual-selected')) {
        element.classList.add('cms-visual-hover');
      }
    }, true);

    document.addEventListener('mouseout', event => {
      const element = closestVisual(event.target);
      if (element) element.classList.remove('cms-visual-hover');
    }, true);

    document.addEventListener('dragstart', event => {
      const element = closestVisual(event.target);
      if (!element) return;
      const id = element.dataset.visualId;
      if (!id || element.dataset.visualLocked === '1') {
        event.preventDefault();
        return;
      }
      state.draggingId = id;
      event.dataTransfer.effectAllowed = 'move';
      try {
        event.dataTransfer.setData('text/plain', id);
      } catch (error) { /* ignore */ }
      selectElement(element);
    }, true);

    document.addEventListener('dragover', event => {
      if (!state.draggingId) return;
      const target = event.target && event.target.closest
        ? event.target.closest('[data-visual-container="1"]')
        : null;
      if (!target || (target.dataset.visualLocked === '1' &&
          target.dataset.visualId !== 'page.main')) return;
      const dragged = byId(state.draggingId);
      if (!dragged || target === dragged || dragged.contains(target)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      document.querySelectorAll('.cms-visual-drop-target').forEach(element => {
        if (element !== target) element.classList.remove('cms-visual-drop-target');
      });
      target.classList.add('cms-visual-drop-target');
      const marker = ensureMarker();
      const children = Array.from(target.children).filter(child =>
        child !== dragged && child !== marker);
      const rect = target.getBoundingClientRect();
      const horizontal = getComputedStyle(target).display.includes('flex') ||
        getComputedStyle(target).display.includes('grid');
      let reference = null;
      for (const child of children) {
        const childRect = child.getBoundingClientRect();
        const middle = horizontal
          ? childRect.left + childRect.width / 2
          : childRect.top + childRect.height / 2;
        const pointer = horizontal ? event.clientX : event.clientY;
        if (pointer < middle) {
          reference = child;
          break;
        }
      }
      target.insertBefore(marker, reference);
    }, true);

    document.addEventListener('drop', event => {
      if (!state.draggingId) return;
      const target = event.target && event.target.closest
        ? event.target.closest('[data-visual-container="1"]')
        : null;
      if (!target || !state.marker) {
        cleanupDrag();
        return;
      }
      event.preventDefault();
      const dragged = byId(state.draggingId);
      if (!dragged || target === dragged || dragged.contains(target)) {
        cleanupDrag();
        return;
      }
      const order = moveIndexBefore(target, state.marker, dragged);
      const parentId = target.dataset.visualId || 'root';
      const movedId = state.draggingId;
      cleanupDrag();
      post({type: 'visual:move', id: movedId, parent: parentId, order});
    }, true);

    document.addEventListener('dragend', cleanupDrag, true);

    window.addEventListener('message', event => {
      if (event.origin !== location.origin) return;
      if (event.source !== window.parent) return;
      const message = event.data;
      if (!message || typeof message !== 'object') return;
      if (message.type === 'visual:apply' && message.document && typeof message.document === 'object') {
        state.pendingDoc = message.document;
        if (state.page) {
          state.pendingDoc = null;
          applyDoc(message.document);
        }
      } else if (message.type === 'visual:select-id') {
        setSelected(String(message.id || ''));
      }
    });
  }

  window.SiteVisual = {
    applyPage,
    applyPublished,
    documentCss,
    resetInitial,
    get tree() { return buildTreeMessage(); },
  };
})();
