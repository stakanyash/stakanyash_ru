(() => {
 'use strict';
 const $ = (s,root=document)=>root.querySelector(s);
 const pathIsEnglish = location.pathname === '/en' || location.pathname.startsWith('/en/');
 const previewLang = window.__VISUAL_PREVIEW_LANG__;
 const previewProjectId = window.__VISUAL_PREVIEW_PROJECT_ID__ || '';
 const forcedSpa = new URLSearchParams(location.search).get('spa');
 const previewMode = Boolean(
  window.__VISUAL_PREVIEW__ || window.__VISUAL_EDIT__ ||
  window.__CMS_PREVIEW_PROJECT__ || window.__CMS_PREVIEW_PUBLICATION__
 );
 let spaPreference = null;
 try {
  if (forcedSpa === '0') localStorage.setItem('stakanyash-spa','0');
  else if (forcedSpa === '1') localStorage.setItem('stakanyash-spa','1');
  spaPreference = localStorage.getItem('stakanyash-spa');
 } catch (error) { spaPreference = null; }
 // A few legacy standalone files (for example tools.html) are served by Caddy
 // outside the CMS and render the catalogue as a static fallback. They must
 // stay on the classic full-render path.
 const staticPages = new Set(['tools']);
 const isStaticPage = staticPages.has(String(document.body.dataset.page || ''));
 // SPA is the default public navigation. `?spa=0` is the persistent MPA
 // fallback for the browser, `?spa=1` re-enables it, and preview/edit iframes
 // always stay on the classic full-render path.
 const SPA_ACTIVE = !previewMode && !isStaticPage && forcedSpa !== '0' &&
  !(forcedSpa === null && spaPreference === '0');
 const reducedMotion = typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches;
 const CANONICAL_ORIGIN = 'https://stakanyash.ru';
 let projectReadmeHtml = '';
 let shellReady = false;
 let routeState = null;
 let navController = null;
 let navToken = 0;
 const dataCache = {
  projects: {value: null, at: 0},
  categories: {value: null, at: 0},
  site: {value: null, at: 0},
 };
 const DATA_TTL = {projects: 60000, categories: 300000, site: 60000};
 let currentLang = previewLang === 'en' ? 'en' : previewLang === 'ru' ? 'ru' : (pathIsEnglish ? 'en' : 'ru');
 const isEn = () => currentLang === 'en';
 const T = (ru,en) => isEn()?en:ru;
 const homeHref = () => isEn() ? '/en' : '/';
 const localizedHref = path => `${isEn() ? '/en' : ''}${path}`;
 const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 // Stable anchors for the visual builder. They are inert for normal visitors.
 const va = (id, role, label, container=false, extra='') => ` data-visual-id="${esc(id)}" data-visual-role="${esc(role)}" data-visual-label="${esc(label)}"${container?' data-visual-container="1"':''}${extra}`;
 const projectText = p => p[currentLang] || p.ru;
 const releaseManifest = window.SITE_RELEASES || {};
 let siteConfig = {};
 const socialLinks = [
  {id:'github',name:'GitHub',handle:'@stakanyash',descRu:'Исходный код и мои проекты',descEn:'Source code and my projects',url:'https://github.com/stakanyash'},
  {id:'youtube',name:'YouTube',handle:'@stakanyash',descRu:'Видео и игровой контент',descEn:'Videos and gaming content',url:'https://www.youtube.com/@stakanyash'},
  {id:'telegram',name:'Telegram',handle:'@stakanyasher',descRu:'Канал и публикации',descEn:'Channel and updates',url:'https://t.me/stakanyasher'},
  {id:'discord',name:'Discord',handleRu:'Сервер сообщества',handleEn:'Community server',descRu:'Общение и новости',descEn:'Chat and project discussions',url:'https://discord.gg/asptBfyAWU'},
  {id:'vk',name:'VK',handle:'vk.ru/stakanyash',descRu:'Резервный источник связи',descEn:'VK profile',url:'https://vk.ru/stakanyash'}
 ];
 const socialLink = item => ({...item, handle: item.handle ?? T(item.handleRu,item.handleEn), desc: T(item.descRu,item.descEn)});
 const socialCardMarkup = (x, withVisual=true) => `<a class="social-card social-${esc(x.id)}" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer"${withVisual?va('links.social.'+x.id,'dynamic','Соцсеть: '+x.name):''}><span class="social-mark">${brandIcon(x.id)}</span><span class="social-copy"><strong data-visual-field="name" data-visual-field-label="Название">${esc(x.name)}</strong><small data-visual-field="handle" data-visual-field-label="Ник / адрес">${esc(x.handle)}</small><span class="social-description" data-visual-field="description" data-visual-field-label="Описание">${esc(x.desc)}</span></span><span class="social-arrow" aria-hidden="true">${iconArrow()}</span></a>`;
  // Official platform marks (Simple Icons paths), rendered inline so they inherit the current accent colour.
  const brandPaths = {
   github:'M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12',
   youtube:'M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z',
   telegram:'M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z',
   discord:'M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z',
   vk:'m9.489.004.729-.003h3.564l.73.003.914.01.433.007.418.011.403.014.388.016.374.021.36.025.345.03.333.033c1.74.196 2.933.616 3.833 1.516.9.9 1.32 2.092 1.516 3.833l.034.333.029.346.025.36.02.373.025.588.012.41.013.644.009.915.004.98-.001 3.313-.003.73-.01.914-.007.433-.011.418-.014.403-.016.388-.021.374-.025.36-.03.345-.033.333c-.196 1.74-.616 2.933-1.516 3.833-.9.9-2.092 1.32-3.833 1.516l-.333.034-.346.029-.36.025-.373.02-.588.025-.41.012-.644.013-.915.009-.98.004-3.313-.001-.73-.003-.914-.01-.433-.007-.418-.011-.403-.014-.388-.016-.374-.021-.36-.025-.345-.03-.333-.033c-1.74-.196-2.933-.616-3.833-1.516-.9-.9-1.32-2.092-1.516-3.833l-.034-.333-.029-.346-.025-.36-.02-.373-.025-.588-.012-.41-.013-.644-.009-.915-.004-.98.001-3.313.003-.73.01-.914.007-.433.011-.418.014-.403.016-.388.021-.374.025-.36.03-.345.033-.333c.196-1.74.616-2.933 1.516-3.833.9-.9 2.092-1.32 3.833-1.516l.333-.034.346-.029.36-.025.373-.02.588-.025.41-.012.644-.013.915-.009ZM6.79 7.3H4.05c.13 6.24 3.25 9.99 8.72 9.99h.31v-3.57c2.01.2 3.53 1.67 4.14 3.57h2.84c-.78-2.84-2.83-4.41-4.11-5.01 1.28-.74 3.08-2.54 3.51-4.98h-2.58c-.56 1.98-2.22 3.78-3.8 3.95V7.3H10.5v6.92c-1.6-.4-3.62-2.34-3.71-6.92Z'
  };
  const brandIcon = id => `<svg class="brand-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${brandPaths[id]||''}"/></svg>`;
  const iconArrow = () => `<svg class="icon-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M7 17 17 7M8 7h9v9"/></svg>`;
  const iconDownload = () => `<svg class="icon-download" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>`;
  const iconSun = () => `<svg class="icon-ui" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.66 6.34l1.41-1.41"/></svg>`;
  const iconMoon = () => `<svg class="icon-ui" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
  const iconMenu = () => `<svg class="icon-ui" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M4 7h16M4 12h16M4 17h16"/></svg>`;
  const iconClose = () => `<svg class="icon-ui" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6 6 18"/></svg>`;
  const iconTheme = () => document.body.classList.contains('light') ? iconMoon() : iconSun();
 let categoryMap = {};
 let categoryRows = [];
 const rebuildCategoryMap = () => {
  categoryMap=Object.fromEntries(categoryRows.map(c=>[c.tag,isEn()?c.name_en:c.name_ru]));
 };
 const setCategories = rows => {
  categoryRows=(Array.isArray(rows)?rows:[]).slice().sort((a,b)=>(Number(a.sort_order)||0)-(Number(b.sort_order)||0)||String(a.tag).localeCompare(String(b.tag)));
  rebuildCategoryMap();
 };
 let WORKS = Array.isArray(window.WORKS) ? window.WORKS : [];
 WORKS.forEach(p => { if (Array.isArray(releaseManifest[p.id])) p.downloads = releaseManifest[p.id]; });
 // Release ordering mirrors the CMS/API comparator so preview data and legacy
 // manifests render the same way as the published project payload.
 const releaseSortMode = p => ['version','date','manual'].includes(p && p.release_sort) ? p.release_sort : 'version';
 const releaseVersionText = value => {let text=String(value??'').trim();if(/^[vV](?=\d)/.test(text))text=text.slice(1);return text.split('+')[0]};
 const releaseVersionParts = value => {const text=releaseVersionText(value),dash=text.indexOf('-');if(dash>0&&/\d/.test(text.slice(0,dash)))return [text.slice(0,dash),text.slice(dash+1)];const match=/^(\S*\d\S*)\s+(.+)$/.exec(text);return match?[match[1],match[2]]:[text,'']};
 const releaseVersionTokens = text => {const tokens=[],re=/\d+|[^\d]+/g;let match;while((match=re.exec(String(text||''))))tokens.push(/^\d+$/.test(match[0])?[0,Number(match[0])]:[1,match[0].toLowerCase()]);return tokens};
 const compareVersionTokens = (left,right) => {const length=Math.max(left.length,right.length);for(let index=0;index<length;index+=1){if(index>=left.length)return -1;if(index>=right.length)return 1;const a=left[index],b=right[index];if(a[0]!==b[0])return a[0]<b[0]?-1:1;if(a[1]!==b[1])return a[1]<b[1]?-1:1}return 0};
 const compareReleaseVersions = (left,right) => {const leftText=releaseVersionText(left),rightText=releaseVersionText(right),leftRank=/^\d/.test(leftText)?0:1,rightRank=/^\d/.test(rightText)?0:1;if(leftRank!==rightRank)return leftRank<rightRank?-1:1;const [leftCore,leftPre]=releaseVersionParts(left),[rightCore,rightPre]=releaseVersionParts(right);const core=compareVersionTokens(releaseVersionTokens(leftCore),releaseVersionTokens(rightCore));if(core)return core;if(leftPre===rightPre)return 0;if(!leftPre)return 1;if(!rightPre)return -1;return compareVersionTokens(releaseVersionTokens(leftPre),releaseVersionTokens(rightPre))};
 const releaseDateParts = value => {const text=String(value??'').trim();if(!text)return null;let match,y,mo,day;if((match=/^(\d{4})-(\d{1,2})-(\d{1,2})(?:$|[T ].*)$/.exec(text))){y=Number(match[1]);mo=Number(match[2]);day=Number(match[3])}else if((match=/^(\d{1,2})[.\/-](\d{1,2})[.\/-](\d{4})$/.exec(text))){day=Number(match[1]);mo=Number(match[2]);y=Number(match[3])}else if((match=/^(\d{4})[.\/](\d{1,2})[.\/](\d{1,2})$/.exec(text))){y=Number(match[1]);mo=Number(match[2]);day=Number(match[3])}else if((match=/^(\d{4})-(\d{1,2})$/.exec(text))){y=Number(match[1]);mo=Number(match[2]);day=1}else if((match=/^(\d{4})$/.exec(text))){y=Number(match[1]);mo=1;day=1}else return null;if(mo<1||mo>12||day<1||day>31)return null;const date=new Date(Date.UTC(y,mo-1,day));if(date.getUTCFullYear()!==y||date.getUTCMonth()!==mo-1||date.getUTCDate()!==day)return null;return date.getTime()};
 const releaseOrderValue = (item,index) => {const value=item&&item.order;if(value===''||value===null||value===undefined||typeof value==='boolean')return index;const order=Number(value);return Number.isFinite(order)?order:index};
 const sortProjectReleases = (items,project) => {
  const mode=releaseSortMode(project);
  const indexed=(Array.isArray(items)?items:[]).map((item,index)=>({item,index}));
  if(mode==='manual'){indexed.sort((a,b)=>releaseOrderValue(a.item,a.index)-releaseOrderValue(b.item,b.index)||a.index-b.index);return indexed.map(entry=>entry.item)}
  indexed.sort((a,b)=>{
   if(mode==='date'){
    const left=releaseDateParts(a.item&&a.item.date),right=releaseDateParts(b.item&&b.item.date);
    if(left===null&&right===null)return a.index-b.index;
    if(left===null)return 1;
    if(right===null)return -1;
    if(left!==right)return left>right?-1:1;
    return a.index-b.index;
   }
   const leftRank=/^\d/.test(releaseVersionText(a.item&&a.item.version))?0:1,rightRank=/^\d/.test(releaseVersionText(b.item&&b.item.version))?0:1;
   if(leftRank!==rightRank)return leftRank-rightRank;
   const result=compareReleaseVersions(a.item&&a.item.version,b.item&&b.item.version);
   return result?-result:a.index-b.index;
  });
  return indexed.map(entry=>entry.item);
 };
 const releaseChangelogLink = file => {
  const publication=file&&file.publication;
  if(!publication||!publication.slug)return '';
  const title=isEn()?(publication.title_en||publication.title_ru||publication.slug):(publication.title_ru||publication.title_en||publication.slug);
  return `<a class="release-changelog" href="${publicationUrl(publication.slug)}">${T('Читать changelog','Read changelog')}${title?`: ${esc(title)}`:''} ${iconArrow()}</a>`;
 };
 const projectUrl = p => `${localizedHref('/project')}?id=${encodeURIComponent(p.id)}`;
 const image = (src,alt='') => src ? `<img src="${esc(src)}" alt="${esc(alt)}" loading="lazy">` : `<div class="empty-art">${T('ИЗОБРАЖЕНИЕ НЕ ДОБАВЛЕНО','NO IMAGE AVAILABLE')}</div>`;
 const navItems = [['home','/','Главная','Home'],['catalog','/projects','Проекты','Projects'],['publications','/publications','Публикации','Publications'],['links','/links','Ссылки','Links']];
 let currentPage = document.body.dataset.page || 'home';
 const assetPath = src => {const value=String(src||'').trim();if(!value)return '';if(value.startsWith('/')&&!value.startsWith('//'))return value;if(/^https:\/\//i.test(value))return value;return '/'+value.replace(/^\/+/, '').split('/').map(encodeURIComponent).join('/');}; 
 const header = () => `<header class="topbar"${va('site.header','container','Шапка сайта',true,' data-visual-locked="1"')}><div class="wrap nav"><a class="brand" href="${homeHref()}"${va('site.header.brand','dynamic','Логотип')}><img src="/assets/brand-mark.png" alt=""></a><nav class="navlinks"${va('site.header.nav','container','Навигация',true)}>${navItems.map(([id,url,ru,en])=>`<a class="${currentPage===id||(id==='catalog'&&currentPage==='project')||(id==='publications'&&currentPage==='publication')?'active':''}" href="${url==='/'?homeHref():localizedHref(url)}" data-nav="${id}"${va('site.header.nav.'+id,'link','Навигация: '+ru)}>${T(ru,en)}</a>`).join('')}</nav><div class="navtools"${va('site.header.tools','container','Кнопки языка и темы',true)}><button class="pill" id="lang">${isEn()?'RU':'EN'}</button><button class="pill" id="theme" aria-label="Toggle theme">${iconTheme()}</button><button class="pill mobile-toggle" id="menu" aria-label="Menu">${iconMenu()}</button></div><nav class="mobile-nav" id="mobile-nav"${va('site.header.mobile-nav','container','Мобильная навигация',true)}>${navItems.map(([id,url,ru,en])=>`<a class="${currentPage===id||(id==='catalog'&&currentPage==='project')||(id==='publications'&&currentPage==='publication')?'active':''}" href="${url==='/'?homeHref():localizedHref(url)}" data-nav="${id}">${T(ru,en)}</a>`).join('')}</nav></div></header>`;
 const footerSocials = () => `<nav class="footer-socials" aria-label="${T('Социальные сети','Social networks')}"${va('site.footer.socials','container','Соцсети в подвале',true)}>${socialLinks.map(x=>`<a class="footer-social social-${esc(x.id)}" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer"${va('site.footer.social.'+x.id,'dynamic','Соцсеть в подвале: '+x.name)}><span class="footer-social-mark">${brandIcon(x.id)}</span><span data-visual-field="name" data-visual-field-label="Название">${esc(x.name)}</span></a>`).join('')}</nav>`;
 const footer = () => `<footer class="footer"${va('site.footer','container','Подвал',true,' data-visual-locked="1"')}><div class="wrap footer-inner"${va('site.footer.inner','container','Содержимое подвала',true)}><a class="footer-brand" href="${homeHref()}"${va('site.footer.brand','dynamic','Логотип в подвале')}><img src="/assets/brand-mark.png" alt=""><span data-visual-field="name" data-visual-field-label="Название сайта">stakanyash</span></a>${currentPage==='links'?'':footerSocials()}<span class="footer-copy"${va('site.footer.copy','text','Копирайт')}>© ${new Date().getFullYear()} stakanyash</span></div></footer><div class="modal" id="modal"><button aria-label="Close">${iconClose()}</button><img alt=""></div>`;
 const card = (p,large=false) => {const t=projectText(p);const category=categoryMap[p.kind]||t.type||p.kind||'';return `<a class="work-card ${large?'large':''}" href="${projectUrl(p)}"><div class="work-image">${image(assetPath(p.cover),p.title)}</div><div class="work-body"><span class="eyebrow">${esc(category)}</span>${p.legacy?`<span class="legacy-tag">${T('Legacy','Legacy')}</span>`:''}<h3>${esc(p.title)}</h3><p>${esc(t.short)}</p><div class="work-meta"><span>${T('Открыть проект','View project')}</span><span class="work-arrow" aria-hidden="true">${iconArrow()}</span></div></div></a>`};
 const emptyState = () => `<div class="empty-catalog"${va('page.empty','container','Пустой каталог',true)}><span class="eyebrow">${T('ПОКА ПУСТО','COMING SOON')}</span><h2>${T('Проекты появятся здесь','Projects will appear here')}</h2><p>${T('Каталог постепенно наполняется. Новые проекты будут опубликованы здесь.','The catalogue is being prepared. New projects will appear here.')}</p></div>`;
 const heroPlaceholder = () => `<div class="hero-frame hero-placeholder"${va('home.hero','dynamic','Hero-блок')}><div class="hero-caption"><strong data-visual-field="title" data-visual-field-label="Заголовок Hero">${T('Мои проекты','My projects')}</strong><span data-visual-field="subtitle" data-visual-field-label="Подпись Hero">STAKANYASH</span></div></div>`;
 const heroBlock = () => {const heroId=String(siteConfig.hero_project_id||'');const p=heroId?WORKS.find(item=>item.id===heroId):null;if(!p)return heroPlaceholder();const t=projectText(p);const cover=assetPath(p.cover);const category=categoryMap[p.kind]||t.type||p.kind||'';return `<a class="hero-frame hero-placeholder hero-project"${va('home.hero','dynamic','Hero-проект')} href="${projectUrl(p)}" aria-label="${esc(p.title)}">${cover?`<img src="${esc(cover)}" alt="${esc(p.title)}" loading="eager">`:''}<div class="hero-caption"><strong data-visual-field="title" data-visual-field-label="Заголовок Hero">${esc(p.title)}</strong><span><span data-visual-field="subtitle" data-visual-field-label="Подпись Hero">${esc(category||T('Открыть проект','View project'))}</span> ${iconArrow()}</span></div></a>`;};
 const home = () => { const featured=WORKS.filter(p=>p.featured); const items=featured.length?featured:WORKS.slice(0,3); return `<main class="wrap"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><section class="home-intro"${va('home.intro','container','Вступление',true)}><div class="intro-copy"${va('home.intro.copy','container','Текст вступления',true)}><span class="eyebrow"${va('home.intro.eyebrow','text','Надзаголовок')}>${T('ЛИЧНЫЙ САЙТ И ПРОЕКТЫ','PERSONAL WEBSITE & PROJECTS')}</span><h1${va('home.intro.title','heading','Заголовок')}>${T('Привет, я stakanyash','Hi, I’m stakanyash')}</h1><p${va('home.intro.lead','text','Описание')}>${T('Здесь собраны мои проекты, инструменты и эксперименты.','A place for my projects, tools and experiments.')}</p><div class="actions"${va('home.intro.actions','container','Кнопки',true)}><a class="btn" href="${localizedHref('/projects')}"${va('home.intro.catalog','button','Кнопка каталога')}>${T('Каталог проектов','Project catalogue')} ${iconArrow()}</a><a class="btn ghost" href="https://github.com/stakanyash" target="_blank" rel="noopener noreferrer"${va('home.intro.github','button','Кнопка GitHub')}>GitHub ${iconArrow()}</a></div></div>${heroBlock()}</section><section class="section"${va('home.featured','container','Избранные проекты',true)}>${items.length?`<div class="section-head"${va('home.featured.head','container','Заголовок секции',true)}><div><span class="eyebrow"${va('home.featured.eyebrow','text','Надзаголовок секции')}>${T('В ФОКУСЕ','IN FOCUS')}</span><h2${va('home.featured.title','heading','Заголовок секции')}>${T('Избранные проекты','Featured projects')}</h2></div><a href="${localizedHref('/projects')}"${va('home.featured.all','link','Ссылка на все проекты')}>${T('Все проекты','All projects')} ${iconArrow()}</a></div><div class="work-grid"${va('home.featured.grid','dynamic','Сетка проектов',true)}>${items.map(p=>card(p)).join('')}</div>`:emptyState()}</section></main>`; };
 const sectionBlock = (id, title, subtitle, items) => items.length ? `<section class="catalog-section" id="${esc(id)}"${va('catalog.'+id,'container','Секция каталога: '+title,true)}><div class="catalog-section-head"${va('catalog.'+id+'.head','container','Заголовок секции',true)}><div><span class="eyebrow">${esc(subtitle)}</span><h2${va('catalog.'+id+'.title','heading','Заголовок секции')}>${esc(title)}</h2></div><span class="section-count">${String(items.length).padStart(2,'0')}</span></div><div class="catalog-grid"${va('catalog.'+id+'.grid','dynamic','Сетка проектов',true)}>${items.map(p=>card(p)).join('')}</div></section>` : '';
 const projectOrder = (a,b) => {
  const value = item => {
   if(item.category_rank!==null&&item.category_rank!==undefined){
    const rank = Number(item.category_rank);
    if (Number.isFinite(rank)) return rank;
   }
   if(item.rank!==null&&item.rank!==undefined){
    const fallback = Number(item.rank);
    if (Number.isFinite(fallback)) return fallback;
   }
   return 1_000_000;
  };
  return value(a)-value(b) || String(a.id).localeCompare(String(b.id));
 };
 const catalog = () => {
  const pageTitle=T('Проекты','Projects');
  const subtitle=T('МОИ РАБОТЫ','MY WORK');
  const byKind=new Map();
  WORKS.forEach(p=>{const key=p.kind||'';if(!byKind.has(key))byKind.set(key,[]);byKind.get(key).push(p)});
  const orderedTags=[...categoryRows.map(c=>c.tag),...Object.keys(categoryMap).filter(tag=>!categoryRows.some(c=>c.tag===tag))];
  const sections=[];
  for(const tag of orderedTags){
   const items=(byKind.get(tag)||[]).slice().sort(projectOrder);
   if(!items.length) continue;
   sections.push(sectionBlock(`category-${tag}`,categoryMap[tag]||tag,T('КАТЕГОРИЯ','CATEGORY'),items));
   byKind.delete(tag);
  }
  const uncategorized=[...byKind.values()].flat().sort(projectOrder);
  if(uncategorized.length) sections.push(sectionBlock('category-uncategorized',T('Без категории','Uncategorized'),T('ПРОЕКТЫ','PROJECTS'),uncategorized));
  return `<main class="wrap"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><section class="page-intro"${va('catalog.intro','container','Вступление каталога',true)}><div><span class="eyebrow"${va('catalog.intro.eyebrow','text','Надзаголовок')}>${subtitle}</span><h1${va('catalog.intro.title','heading','Заголовок страницы')}>${pageTitle}</h1></div></section>${sections.length?sections.join(''):emptyState()}</main>`;
 };
 const projectPage = id => {
  const p=WORKS.find(x=>x.id===id); if(!p) return `<main class="wrap page-intro"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><h1>404</h1><p>${T('Проект не найден','Project not found')}</p></main>`;
  const t=projectText(p); const images=[...(p.cover?[p.cover]:[]),...(p.gallery||[])].filter((v,i,a)=>a.indexOf(v)===i);
  const downloads = sortProjectReleases(Array.isArray(p.downloads) ? p.downloads : [], p);
  const downloadsMarkup = downloads.length ? downloads.map(file => `<article class="release-item"><div class="release-main"><span class="release-version">${esc(file.version || T('Сборка','Build'))}</span><strong>${esc(file.name || p.title)}</strong><span class="release-meta">${[file.platform,file.size,file.date].filter(Boolean).map(esc).join(' · ')}</span>${(isEn()?(file.notes_en||file.notes):(file.notes_ru||file.notes))?`<p>${esc(isEn()?(file.notes_en||file.notes):(file.notes_ru||file.notes))}</p>`:''}${releaseChangelogLink(file)}</div><a class="btn release-download" href="${esc(assetPath(file.file))}" download>${T('Скачать','Download')} ${iconDownload()}</a></article>`).join('') : `<div class="release-empty"><span class="release-empty-icon">${iconDownload()}</span><div><strong>${T('Загрузки пока не опубликованы','No downloads published yet')}</strong><p>${T('Когда для этого проекта появятся сборки, их можно будет скачать прямо отсюда.','When builds are available for this project, they will be downloadable directly from this page.')}</p></div></div>`;
  const devs=Array.isArray(p.developers)?p.developers:[]; const participants=Array.isArray(p.participants)?p.participants:[]; const legacyCredits=(p.contributors||[]); const people=[...devs.map(name=>({name,contribution:T('Разработка','Development')})),...participants.filter(c=>!devs.some(name=>String(name).toLowerCase()===String(c.name).toLowerCase()))]; const localizedCredits=isEn()?(p.credits_en||p.credits||''):(p.credits||''); const contributors=(people.length||localizedCredits||legacyCredits.length)?`<section class="section project-contributors"${va('project.contributors','container','Участники проекта',true)}><div class="section-head"${va('project.contributors.head','container','Заголовок участников',true)}><div><span class="eyebrow"${va('project.contributors.eyebrow','text','Надзаголовок участников')}>${T('АВТОРСТВО','CREDITS')}</span><h2${va('project.contributors.title','heading','Заголовок участников')}>${T('Участники разработки','Project contributors')}</h2></div></div>${people.length?`<div class="contributors-grid"${va('project.contributors.grid','dynamic','Сетка участников')}>${people.map(c=>{const contribution=isEn()?(c.contribution_en||c.contribution||''):(c.contribution||'');return `<article class="contributor-card"><strong>${esc(c.name)}</strong>${contribution?`<p>${esc(contribution)}</p>`:''}</article>`}).join('')}</div>`:''}${localizedCredits?`<div class="credits-notes">${esc(localizedCredits).replace(/\n/g,'<br>')}</div>`:''}${legacyCredits.length?`<div class="contributors-grid legacy-contributors">${legacyCredits.map(c=>`<article class="contributor-card"><strong>${esc(c.name)}</strong><p>${esc(c.role||T('Участник','Contributor'))}${c.contribution?` · ${esc(c.contribution)}`:''}</p></article>`).join('')}</div>`:''}</section>`:'';
  const readme = p.readme && p.readme.has_content ? `<section class="section readme-section"${va('project.readme','container','README проекта',true)}><details><summary><span class="eyebrow"${va('project.readme.eyebrow','text','Надзаголовок README')}>${T('ПОДРОБНОЕ ОПИСАНИЕ','DETAILED DESCRIPTION')}</span><strong${va('project.readme.title','text','Заголовок README')}>${T('README проекта','Project README')}</strong></summary><div class="readme-content" id="project-readme"${va('project.readme.content','dynamic','Текст README')}>${projectReadmeHtml||T('Загрузка описания…','Loading description…')}</div></details></section>` : '';
  return `<main class="wrap"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><section class="project-hero"${va('project.hero','container','Шапка проекта',true)}><div class="project-copy"${va('project.hero.copy','container','Текст проекта',true)}><span class="eyebrow"${va('project.hero.eyebrow','dynamic','Категория проекта')} data-visual-field="eyebrow" data-visual-field-label="Категория проекта">${esc(categoryMap[p.kind]||t.type||p.kind||'')}${p.legacy?` · ${T('LEGACY · НЕАКТУАЛЕН','LEGACY')}`:''}</span><h1${va('project.hero.title','dynamic','Название проекта')} data-visual-field="title" data-visual-field-label="Название проекта">${esc(p.title)}</h1><p class="lead"${va('project.hero.lead','dynamic','Краткое описание')} data-visual-field="lead" data-visual-field-label="Краткое описание">${esc(t.short)}</p><div class="project-links"${va('project.hero.links','container','Ссылки проекта',true)}><a class="btn" href="https://github.com/${encodeURIComponent(p.owner||'').replace(/%2F/g,'')}/${encodeURIComponent(p.repo||'').replace(/%2F/g,'')}" target="_blank" rel="noopener noreferrer"${va('project.hero.github','button','Кнопка GitHub')}>GitHub ${iconArrow()}</a>${p.release?`<a class="btn ghost" href="https://github.com/${encodeURIComponent(p.owner||'').replace(/%2F/g,'')}/${encodeURIComponent(p.repo||'').replace(/%2F/g,'')}/releases" target="_blank" rel="noopener noreferrer">${T('Релизы на GitHub','GitHub releases')} ${iconArrow()}</a>`:''}</div></div><div class="project-image"${va('project.hero.cover','dynamic','Обложка проекта')}>${image(assetPath(p.cover),p.title)}</div></section><section class="project-content"${va('project.content','container','Содержимое проекта',true)}><article class="project-description"${va('project.description','container','Описание',true)}><span class="eyebrow"${va('project.description.eyebrow','text','Надзаголовок описания')}>${T('О ПРОЕКТЕ','ABOUT THE PROJECT')}</span><h2${va('project.description.title','heading','Заголовок описания')}>${T('Описание','Overview')}</h2><p${va('project.description.body','dynamic','Текст описания')}>${esc(t.body||'').replace(/\n/g,'<br>')}</p>${images.length>1?`<div class="gallery"${va('project.gallery','dynamic','Галерея')}>${images.map(src=>`<button data-image="${esc(assetPath(src))}" aria-label="${T('Открыть изображение','Open image')}">${image(assetPath(src),p.title)}</button>`).join('')}</div>`:''}</article><aside class="project-facts"${va('project.facts','container','Информация о проекте',true)}><span class="eyebrow"${va('project.facts.eyebrow','text','Надзаголовок информации')}>${T('ДЕТАЛИ','DETAILS')}</span><h2${va('project.facts.title','heading','Заголовок информации')}>${T('Информация','Information')}</h2><div class="facts"${va('project.facts.list','dynamic','Список фактов')}>${(t.facts||[]).map(([a,b])=>`<div class="fact"><span>${esc(a)}</span><strong>${esc(b)}</strong></div>`).join('')}${p.release?`<div class="fact"><span>${T('Версия релиза','Release version')}</span><strong>${esc(p.release)}</strong></div>`:''}</div></aside></section><section class="releases-section"${va('project.releases','container','Релизы проекта',true)}><div class="releases-heading"${va('project.releases.head','container','Заголовок релизов',true)}><div><span class="eyebrow"${va('project.releases.eyebrow','text','Надзаголовок релизов')}>${T('ЗАГРУЗКИ','DOWNLOADS')}</span><h2${va('project.releases.title','heading','Заголовок релизов')}>${T('Релизы проекта','Project releases')}</h2></div><span class="release-host">${T('Загрузка напрямую с сайта','Direct website downloads')}</span></div><div class="release-list"${va('project.releases.list','dynamic','Список релизов')}>${downloadsMarkup}</div></section>${contributors}${readme}</main>`;
 };
 const links = () => {
  const socials=socialLinks.map(socialLink);
  return `<main class="wrap links-page"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><section class="page-intro"${va('links.intro','container','Вступление ссылок',true)}><div><span class="eyebrow"${va('links.intro.eyebrow','text','Надзаголовок')}>${T('СОЦСЕТИ И ПРОЕКТЫ','SOCIALS & PROJECTS')}</span><h1${va('links.intro.title','heading','Заголовок страницы')}>${T('Ссылки','Links')}</h1></div></section><section class="social-grid"${va('links.grid','container','Сетка ссылок',true)}>${socials.map(x=>socialCardMarkup(x)).join('')}</section></main>`;
  };
 let publicationFeed = {items:[],categories:[],tags:[],page:1,pages:1,total:0,filters:{category:'',tag:''}};
 let publicationDetail = null;
 let publicationError = '';
 const publicationUrl = slug => `${localizedHref('/publication')}?slug=${encodeURIComponent(slug)}`;
 const publicationDate = value => {
  if(!value)return '';
  const date=new Date(value);
  if(Number.isNaN(date.getTime()))return String(value);
  return date.toLocaleDateString(isEn()?'en-GB':'ru-RU',{year:'numeric',month:'long',day:'numeric'});
 };
 const publicationProjectUrl = id => `${localizedHref('/project')}?id=${encodeURIComponent(id)}`;
 const publicationFilterUrl = patch => {
  const state={category:publicationFeed.filters?.category||'',tag:publicationFeed.filters?.tag||'',...patch};
  const params=new URLSearchParams();
  if(state.category)params.set('category',state.category);
  if(state.tag)params.set('tag',state.tag);
  if(patch.page)params.set('page',String(patch.page));
  const query=params.toString();
  return `${localizedHref('/publications')}${query?`?${query}`:''}`;
 };
 // Dynamic lists keep their content from the CMS, so their builder anchors use a
 // stable hash of the CMS identifier instead of the (mutable) title.
 const visualIdHash = value => {
  const text=String(value||'');
  const hash=seed=>{let result=seed>>>0;for(let index=0;index<text.length;index+=1){result^=text.charCodeAt(index);result=Math.imul(result,16777619);}return(result>>>0).toString(16).padStart(8,'0');};
  return hash(2166136261)+hash(0x9e3779b9);
 };
 const publicationCardId = item => `publications.card.${visualIdHash(item.slug)}`;
 const publicationCategoryAnchor = slug => `publications.filters.category.${visualIdHash(slug)}`;
 const publicationTagAnchor = slug => `publications.filters.tag.${visualIdHash(slug)}`;
 const publicationTags = (tags=[], scope='') => tags.length ? `<div class="publication-tags"${scope?va(scope,'dynamic','Теги публикации'):''}>${tags.map(tag=>`<a class="publication-tag" href="${publicationFilterUrl({tag:tag.slug})}">#${esc(tag.name)}</a>`).join('')}</div>` : '';
 const publicationProject = project => project ? `<a class="publication-project-link" href="${publicationProjectUrl(project.id)}">${esc(project.title)}</a>` : '';
 const publicationCard = item => {
  const cardId=publicationCardId(item);
  const cardLabel='Карточка: '+String(item.title||'').slice(0,40);
  return `<article class="publication-card${item.cover?' has-cover':''}"${va(cardId,'dynamic',cardLabel)}>${item.cover?`<a class="publication-card-cover" href="${publicationUrl(item.slug)}" aria-hidden="true" tabindex="-1"${va(cardId+'.cover','dynamic','Обложка карточки')}>${image(assetPath(item.cover),item.title)}</a>`:''}<div class="publication-card-body"${va(cardId+'.body','dynamic','Содержимое карточки')}><div class="publication-meta"><a class="publication-category" href="${publicationFilterUrl({category:item.category?.slug||''})}"${va(cardId+'.category','dynamic','Категория публикации')}>${esc(item.category?.name||'')}</a><time datetime="${esc(item.published_at||'')}">${esc(publicationDate(item.published_at))}</time></div><h2 class="publication-card-title"${va(cardId+'.title','dynamic','Заголовок карточки')}><a href="${publicationUrl(item.slug)}">${esc(item.title)}</a></h2>${item.summary?`<p class="publication-card-summary"${va(cardId+'.summary','dynamic','Описание карточки')}>${esc(item.summary)}</p>`:''}${publicationTags(item.tags,cardId+'.tags')}${item.project?`<div class="publication-project">${T('Проект','Project')}: ${publicationProject(item.project)}</div>`:''}</div></article>`;
 };
 const publicationsPage = () => {
  const feed=publicationFeed;
  const categoryPills=[`<a class="filter${!feed.filters?.category?' active':''}" href="${publicationFilterUrl({category:''})}"${va('publications.filters.category.any','dynamic','Категория: все')}>${T('Все категории','All categories')}</a>`,...(feed.categories||[]).map(category=>`<a class="filter${feed.filters?.category===category.slug?' active':''}" href="${publicationFilterUrl({category:category.slug})}"${va(publicationCategoryAnchor(category.slug),'dynamic','Категория: '+(category.name||category.slug))}>${esc(category.name)}</a>`)].join('');
  const tagPills=(feed.tags||[]).length?`<div class="publication-tag-filter"${va('publications.filters.tags','dynamic','Фильтр по тегам',true)}><span${va('publications.filters.tags.label','text','Подпись тегов')}>${T('Теги','Tags')}:</span>${`<a class="filter${!feed.filters?.tag?' active':''}" href="${publicationFilterUrl({tag:''})}"${va('publications.filters.tag.any','dynamic','Тег: все')}>${T('Все','All')}</a>`}${feed.tags.map(tag=>`<a class="filter${feed.filters?.tag===tag.slug?' active':''}" href="${publicationFilterUrl({tag:tag.slug})}"${va(publicationTagAnchor(tag.slug),'dynamic','Тег: '+(tag.name||tag.slug))}>#${esc(tag.name)}</a>`).join('')}</div>`:'';
  const cards=feed.items.length?feed.items.map(publicationCard).join(''):`<div class="empty-catalog"${va('publications.empty','container','Пустой раздел публикаций',true)}><span class="eyebrow"${va('publications.empty.eyebrow','text','Надзаголовок')}>${T('ПОКА ПУСТО','NOTHING YET')}</span><h2${va('publications.empty.title','heading','Заголовок')}>${T('Публикаций пока нет','No publications yet')}</h2><p${va('publications.empty.text','text','Описание')}>${T('Здесь появятся заметки, новости и материалы о проектах.','Notes, news and project updates will appear here.')}</p></div>`;
  const pagination=feed.pages>1?`<nav class="publication-pagination" aria-label="${T('Страницы публикаций','Publication pages')}"${va('publications.pagination','container','Постраничная навигация',true)}>${feed.page>1?`<a class="btn ghost" href="${publicationFilterUrl({page:feed.page-1})}"${va('publications.pagination.prev','link','Новее')}>← ${T('Новее','Newer')}</a>`:''}<span${va('publications.pagination.status','text','Номер страницы')}>${T('Страница','Page')} ${feed.page} / ${feed.pages}</span>${feed.page<feed.pages?`<a class="btn ghost" href="${publicationFilterUrl({page:feed.page+1})}"${va('publications.pagination.next','link','Старше')}>${T('Старше','Older')} →</a>`:''}</nav>`:'';
  return `<main class="wrap publications-page"${va('page.main','container','Основное содержимое',true,' data-visual-locked="1"')}><section class="page-intro"${va('publications.intro','container','Вступление раздела',true)}><div${va('publications.intro.copy','container','Текст вступления',true)}><span class="eyebrow"${va('publications.intro.eyebrow','text','Надзаголовок')}>${T('ЗАМЕТКИ И НОВОСТИ','NOTES & NEWS')}</span><h1${va('publications.intro.title','heading','Заголовок страницы')}>${T('Публикации','Publications')}</h1></div><p${va('publications.intro.lead','text','Вводный текст')}>${T('Заметки о разработке, обновления проектов и другие материалы.','Development notes, project updates and other posts.')}</p></section><section class="publication-tools"${va('publications.tools','container','Фильтры и категории',true)}><div class="publication-categories"${va('publications.filters.categories','dynamic','Категории публикаций',true)}>${categoryPills}</div>${tagPills}</section>${publicationError?`<div class="publication-error"${va('publications.error','text','Сообщение об ошибке')}>${esc(publicationError)}</div>`:''}<section class="publication-grid"${va('publications.grid','dynamic','Сетка публикаций',true)}>${cards}</section>${pagination}</main>`;
 };
 const publicationPage = () => {
  const item=publicationDetail;
  if(!item)return `<main class="wrap publication-page"><div class="empty-catalog"><span class="eyebrow">404</span><h1>${T('Публикация не найдена','Publication not found')}</h1><p><a class="btn ghost" href="${localizedHref('/publications')}">← ${T('Все публикации','All publications')}</a></p></div></main>`;
  const projectButton=item.is_update&&item.project?`<div class="publication-project-action"><a class="btn" href="${publicationProjectUrl(item.project.id)}">${T('Перейти к проекту','View project')} ${iconArrow()}</a></div>`:'';
  return `<main class="wrap publication-page"><a class="publication-back" href="${localizedHref('/publications')}">← ${T('Все публикации','All publications')}</a><article class="publication-article"><header class="publication-header"><div class="publication-meta"><a class="publication-category" href="${publicationFilterUrl({category:item.category?.slug||''})}">${esc(item.category?.name||'')}</a><time datetime="${esc(item.published_at||'')}">${esc(publicationDate(item.published_at))}</time></div><h1>${esc(item.title)}</h1>${item.summary?`<p class="publication-lead">${esc(item.summary)}</p>`:''}${publicationTags(item.tags)}${item.project?`<div class="publication-project">${T('Проект','Project')}: ${publicationProject(item.project)}</div>`:''}</header>${item.cover?`<div class="publication-cover">${image(assetPath(item.cover),item.title)}</div>`:''}<div class="readme-content publication-content">${item.content_html||''}</div>${projectButton}</article></main>`;
 };

 // Dynamic blocks for the visual builder reuse the existing render pipeline.
 window.SiteVisualBridge = {
  renderBlock(type, host, options={}){
   if(!host)return;
   if(type==='project-grid'){
    let items=Array.isArray(WORKS)?WORKS.slice():[];
    const category=String(options.category||'');
    if(category)items=items.filter(p=>(p.kind||'')===category);
    if(options.featured)items=items.filter(p=>p.featured);
    const limit=Math.max(1,Math.min(24,Number(options.limit)||6));
    items=items.slice(0,limit);
    host.innerHTML=items.length?`<div class="work-grid">${items.map(p=>card(p)).join('')}</div>`:`<div class="empty-catalog"><p>${T('Проекты не найдены.','No projects found.')}</p></div>`;
    return;
   }
   if(type==='social-links'){
    host.innerHTML=`<div class="social-grid">${socialLinks.map(socialLink).map(x=>socialCardMarkup(x,false)).join('')}</div>`;
   }
  }
 };
 // ---------------------------------------------------------------------------
 // SPA routing, data loading, rendering and transitions
 // ---------------------------------------------------------------------------
 const navActive = id => currentPage === id ||
  (id === 'catalog' && currentPage === 'project') ||
  (id === 'publications' && currentPage === 'publication');
 const Tr = (lang, ru, en) => lang === 'en' ? en : ru;
 const visualPageForRoute = name => (
  name === 'home' || name === 'catalog' || name === 'publications' ||
  name === 'links' || name === 'project'
 ) ? name : null;
 const abortError = () => {
  const error = new Error('Aborted');
  error.name = 'AbortError';
  return error;
 };
 const ensureNotAborted = signal => {
  if (signal && signal.aborted) throw abortError();
 };
 const emptyPublicationFeed = route => ({
  items: [], categories: [], tags: [], page: 1, pages: 1, total: 0,
  filters: {
   category: String(route && route.params && route.params.get ? route.params.get('category') || '' : ''),
   tag: String(route && route.params && route.params.get ? route.params.get('tag') || '' : ''),
  },
 });

 const parseRoute = (url = location) => {
  let path = String(url.pathname || '/');
  if (path.length > 1) path = path.replace(/\/+$/, '') || '/';
  let lang = 'ru';
  let rest = path;
  if (path === '/en') {
   lang = 'en';
   rest = '/';
  } else if (path.startsWith('/en/')) {
   lang = 'en';
   rest = path.slice(3) || '/';
  }
  const params = new URLSearchParams(url.search || '');
  if (rest === '/') return {name: 'home', lang, params};
  if (rest === '/projects') return {name: 'catalog', lang, params};
  if (rest === '/links') return {name: 'links', lang, params};
  if (rest === '/publications') return {name: 'publications', lang, params};
  if (rest === '/publication') {
   return {name: 'publication', lang, params, slug: params.get('slug') || ''};
  }
  if (rest === '/project') {
   return {name: 'project', lang, params, id: params.get('id') || ''};
  }
  return {name: 'notfound', lang, params};
 };

 const buildQuery = route => {
  const params = new URLSearchParams();
  if (route.name === 'publications' || route.name === 'publication') {
   const source = route.params instanceof URLSearchParams
    ? route.params : new URLSearchParams(route.params || '');
   for (const [key, value] of source) {
    if (key === 'spa') continue;
    params.append(key, value);
   }
  } else if (route.name === 'project' && route.id) {
   params.set('id', route.id);
  }
  return params;
 };

 const routeUrl = route => {
  const prefix = route.lang === 'en' ? '/en' : '';
  let path = '/';
  if (route.name === 'home') path = route.lang === 'en' ? '/en' : '/';
  else if (route.name === 'catalog') path = `${prefix}/projects`;
  else if (route.name === 'links') path = `${prefix}/links`;
  else if (route.name === 'publications') path = `${prefix}/publications`;
  else if (route.name === 'publication') path = `${prefix}/publication`;
  else if (route.name === 'project') path = `${prefix}/project`;
  const query = buildQuery(route).toString();
  return `${path}${query ? `?${query}` : ''}`;
 };

 const routeKey = route => `${route.name}:${route.lang}:${buildQuery(route).toString()}`;

 const routeFromPreview = () => {
  if (window.__CMS_PREVIEW_PUBLICATION__) {
   return {
    name: 'publication', lang: currentLang,
    slug: window.__CMS_PREVIEW_PUBLICATION__.slug || '',
    params: new URLSearchParams(),
   };
  }
  if (window.__CMS_PREVIEW_PROJECT__) {
   return {
    name: 'project', lang: currentLang,
    id: window.__CMS_PREVIEW_PROJECT__.id || '',
    params: new URLSearchParams(),
   };
  }
  if (window.__VISUAL_PREVIEW__ || window.__VISUAL_EDIT__) {
   const page = window.__VISUAL_PREVIEW_PAGE__ || document.body.dataset.page || 'home';
   return {
    name: page === 'publication' ? 'publication' : page,
    lang: window.__VISUAL_PREVIEW_LANG__ || currentLang,
    id: window.__VISUAL_PREVIEW_PROJECT_ID__ || previewProjectId || '',
    slug: '', params: new URLSearchParams(),
   };
  }
  return parseRoute(location);
 };

 const fetchJSON = async (url, signal) => {
  const response = await fetch(url, {cache: 'no-store', signal});
  if (!response.ok) {
   const error = new Error(`HTTP ${response.status}`);
   error.status = response.status;
   throw error;
  }
  return response.json();
 };

 const cacheFresh = key => dataCache[key].value !== null &&
  (Date.now() - dataCache[key].at) < DATA_TTL[key];
 const cacheValue = key => dataCache[key].value;
 const setCache = (key, value) => {
  dataCache[key] = {value, at: Date.now()};
 };

 const getProjects = async signal => {
  if (cacheFresh('projects')) return cacheValue('projects');
  const projects = await fetchJSON('/api/projects', signal);
  const list = Array.isArray(projects) ? projects : [];
  setCache('projects', list);
  return list;
 };

 const getCategories = async signal => {
  if (cacheFresh('categories')) return cacheValue('categories');
  const categories = await fetchJSON('/api/categories', signal);
  const list = Array.isArray(categories) ? categories : [];
  setCache('categories', list);
  return list;
 };

 const getSite = async signal => {
  if (cacheFresh('site')) return cacheValue('site');
  try {
   const site = await fetchJSON('/api/site', signal);
   const value = site && typeof site === 'object' && !Array.isArray(site) ? site : {};
   setCache('site', value);
   return value;
  } catch (error) {
   if (error && error.name === 'AbortError') throw error;
   return {};
  }
 };

 const applyReleaseManifest = () => {
  const manifest = window.SITE_RELEASES || {};
  (window.WORKS || []).forEach(project => {
   if (Array.isArray(manifest[project.id])) project.downloads = manifest[project.id];
  });
 };

 const loadPublications = async (route, signal) => {
  const params = new URLSearchParams();
  const page = Number.parseInt(route.params && route.params.get ? route.params.get('page') || '' : '', 10);
  if (Number.isFinite(page) && page > 0) params.set('page', String(page));
  const category = String(route.params && route.params.get ? route.params.get('category') || '' : '').trim();
  if (category) params.set('category', category);
  const tag = String(route.params && route.params.get ? route.params.get('tag') || '' : '').trim();
  if (tag) params.set('tag', tag);
  params.set('lang', route.lang);
  try {
   return {
    feed: await fetchJSON(`/api/publications?${params.toString()}`, signal),
    error: '',
   };
  } catch (error) {
   if (error && error.name === 'AbortError') throw error;
   return {
    feed: emptyPublicationFeed(route),
    error: Tr(route.lang, 'Не удалось загрузить публикации.', 'Could not load publications.'),
   };
  }
 };

 const loadPublication = async (route, signal) => {
  if (!route.slug) return null;
  try {
   return await fetchJSON(
    `/api/publications/${encodeURIComponent(route.slug)}?lang=${encodeURIComponent(route.lang)}`,
    signal
   );
  } catch (error) {
   if (error && error.name === 'AbortError') throw error;
   if (error && error.status === 404) return null;
   throw error;
  }
 };

 const loadReadme = async (project, lang, signal) => {
  if (!project || !project.readme || !project.readme.has_content) return '';
  try {
   const response = await fetch(
    `/api/projects/${encodeURIComponent(project.id)}/readme?lang=${encodeURIComponent(lang)}`,
    {cache: 'no-store', signal}
   );
   if (!response.ok) {
    return `<p>${esc(Tr(lang, 'Не удалось загрузить подробное описание.', 'Could not load detailed description.'))}</p>`;
   }
   return await response.text();
  } catch (error) {
   if (error && error.name === 'AbortError') throw error;
   return `<p>${esc(Tr(lang, 'Не удалось загрузить подробное описание.', 'Could not load detailed description.'))}</p>`;
  }
 };

 const prepareStylesheet = (href, signal) => new Promise(resolve => {
  if (signal && signal.aborted) {
   resolve(null);
   return;
  }
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  link.dataset.spaPending = '1';
  // Keep the sheet inert until it has loaded and is committed together with
  // the new view, so a navigation never flashes the wrong layout.
  link.media = 'print';
  let done = false;
  let timer = null;
  const finish = value => {
   if (done) return;
   done = true;
   if (timer) clearTimeout(timer);
   if (signal) signal.removeEventListener('abort', onAbort);
   if (!value) link.remove();
   resolve(value);
  };
  const onAbort = () => finish(null);
  link.onload = () => finish(link.isConnected ? link : null);
  link.onerror = () => finish(null);
  if (signal) signal.addEventListener('abort', onAbort, {once: true});
  timer = setTimeout(() => finish(null), 4000);
  document.head.appendChild(link);
 });

 const loadVisual = async (route, signal) => {
  const page = visualPageForRoute(route.name);
  if (!page) return {page: null, published: null, link: null};
  let published = null;
  try {
   const response = await fetch(
    `/api/visual/published?page=${encodeURIComponent(page)}&lang=${encodeURIComponent(route.lang)}`,
    {cache: 'no-store', signal}
   );
   if (response.ok) {
    const body = await response.json();
    const document_ = body && body.published;
    if (document_ && document_.page === page && document_.lang === route.lang) {
     published = document_;
    }
   }
  } catch (error) {
   if (error && error.name === 'AbortError') throw error;
  }
  ensureNotAborted(signal);
  if (!published) return {page, published: null, link: null};
  const href = `/api/visual/stylesheet?page=${encodeURIComponent(page)}&lang=${encodeURIComponent(route.lang)}`;
  const link = await prepareStylesheet(href, signal);
  ensureNotAborted(signal);
  if (!link) console.warn('[spa] visual stylesheet did not load', href);
  return {page, published, link};
 };

 const loadRouteData = async (route, signal, initial) => {
  if (window.__CMS_PREVIEW_PUBLICATION__) {
   return {detail: window.__CMS_PREVIEW_PUBLICATION__};
  }
  if (window.__CMS_PREVIEW_PROJECT__) {
   const readme = window.__CMS_PREVIEW_README__;
   return {
    projects: [window.__CMS_PREVIEW_PROJECT__],
    categories: window.__CMS_PREVIEW_CATEGORIES__ || [],
    site: {},
    readmeHtml: readme && typeof readme[route.lang] === 'string' ? readme[route.lang] : '',
   };
  }
  const visualPromise = (!initial && SPA_ACTIVE && visualPageForRoute(route.name))
   ? loadVisual(route, signal).catch(error => {
    if (error && error.name === 'AbortError') return null;
    console.warn('[spa] visual document failed', error);
    return null;
   })
   : null;
  const data = {};
  const needsProjects = route.name === 'home' || route.name === 'catalog' ||
   route.name === 'project' || route.name === 'links' || route.name === 'publications';
  if (needsProjects) {
   const required = route.name === 'home' || route.name === 'catalog' || route.name === 'project';
   const optional = promise => required ? promise : promise.catch(error => {
    if (error && error.name === 'AbortError') throw error;
    return [];
   });
   const categoriesPromise = getCategories(signal).catch(error => {
    if (error && error.name === 'AbortError') throw error;
    return [];
   });
   const tasks = [optional(getProjects(signal)), categoriesPromise];
   if (route.name === 'home') tasks.push(getSite(signal));
   const [projects, categories, site] = await Promise.all(tasks);
   data.projects = projects;
   data.categories = categories;
   if (route.name === 'home') data.site = site || {};
   if (route.name === 'project') {
    const project = projects.find(item => item.id === route.id);
    data.readmeHtml = await loadReadme(project, route.lang, signal);
   }
  }
  if (route.name === 'publications') {
   const result = await loadPublications(route, signal);
   data.feed = result.feed;
   data.error = result.error;
  } else if (route.name === 'publication') {
   data.detail = await loadPublication(route, signal);
  }
  if (visualPromise) data.visual = await visualPromise;
  ensureNotAborted(signal);
  return data;
 };

 const setMeta = (name, value, property = false) => {
  const selector = property ? `meta[property="${name}"]` : `meta[name="${name}"]`;
  let node = document.head.querySelector(selector);
  if (!node) {
   node = document.createElement('meta');
   if (property) node.setAttribute('property', name);
   else node.setAttribute('name', name);
   document.head.appendChild(node);
  }
  node.setAttribute('content', value);
 };

 const removeMeta = (name, property = false) => {
  const selector = property ? `meta[property="${name}"]` : `meta[name="${name}"]`;
  const node = document.head.querySelector(selector);
  if (node) node.remove();
 };

 const ensureCanonical = href => {
  let link = document.head.querySelector('link[rel="canonical"]');
  if (!link) {
   link = document.createElement('link');
   link.rel = 'canonical';
   document.head.appendChild(link);
  }
  link.href = href;
 };

 const updateMeta = (route, data = {}) => {
  const lang = route.lang;
  const tr = (ru, en) => Tr(lang, ru, en);
  const prefix = lang === 'en' ? '/en' : '';
  const detail = data.detail || (route.name === 'publication' ? publicationDetail : null);
  let title = tr('stakanyash - личный сайт и проекты', 'stakanyash - personal website and projects');
  let description = tr(
   'Личные проекты, инструменты и эксперименты stakanyash.',
   'Personal projects, tools and experiments by stakanyash.'
  );
  if (route.name === 'catalog') {
   title = `${tr('Проекты', 'Projects')} - stakanyash`;
   description = tr(
    'Каталог опубликованных проектов stakanyash.',
    'Catalogue of published projects by stakanyash.'
   );
  } else if (route.name === 'publications') {
   title = `${tr('Публикации', 'Publications')} - stakanyash`;
   description = tr(
    'Публикации, заметки и обновления проектов stakanyash.',
    'Publications, notes and project updates by stakanyash.'
   );
  } else if (route.name === 'publication') {
   if (detail) {
    title = `${detail.title} - stakanyash`;
    description = String(detail.summary || detail.title || '').slice(0, 300);
   } else {
    title = tr('Публикация не найдена - stakanyash', 'Publication not found - stakanyash');
    description = tr('Запрошенная публикация не найдена.', 'The requested publication was not found.');
   }
  } else if (route.name === 'links') {
   title = tr('Ссылки - stakanyash', 'Links - stakanyash');
   description = tr(
    'Социальные сети и проекты stakanyash.',
    'Social profiles and projects by stakanyash.'
   );
  } else if (route.name === 'project') {
   const selected = (window.WORKS || []).find(item => item.id === route.id);
   if (selected) {
    const localized = selected[lang] || selected.ru || {};
    title = `${selected.title} - stakanyash`;
    description = String(localized.short || localized.body || description).slice(0, 300);
   } else {
    title = tr('Проект не найден - stakanyash', 'Project not found - stakanyash');
    description = tr('Запрошенный проект не найден.', 'The requested project was not found.');
   }
  } else if (route.name === 'notfound') {
   title = tr('Страница не найдена - stakanyash', 'Page not found - stakanyash');
   description = tr('Запрошенная страница не найдена.', 'The requested page was not found.');
  }
  document.title = title;
  document.documentElement.lang = lang;
  setMeta('description', description);
  setMeta('og:title', title, true);
  setMeta('og:description', description, true);
  setMeta('og:type', route.name === 'publication' ? 'article' : 'website', true);
  setMeta('og:url', location.href, true);
  setMeta('twitter:card', 'summary');
  let canonicalPath = routeUrl(route);
  if (route.name === 'publications') canonicalPath = `${prefix}/publications`;
  else if (route.name === 'publication') {
   canonicalPath = route.slug
    ? `${prefix}/publication?slug=${encodeURIComponent(route.slug)}`
    : `${prefix}/publications`;
  } else if (route.name === 'project' && !route.id) {
   canonicalPath = `${prefix}/project`;
  }
  ensureCanonical(`${CANONICAL_ORIGIN}${canonicalPath}`);
  if (route.name === 'publication' && detail && detail.cover) {
   const cover = assetPath(detail.cover);
   setMeta('og:image', /^https:\/\//i.test(cover) ? cover : `${CANONICAL_ORIGIN}${cover}`, true);
  } else {
   removeMeta('og:image', true);
  }
 };

 const buildView = route => {
  if (route.name === 'home') return home();
  if (route.name === 'catalog') return catalog();
  if (route.name === 'links') return links();
  if (route.name === 'publications') return publicationsPage();
  if (route.name === 'publication') return publicationPage();
  if (route.name === 'project') return projectPage(route.id);
  return `<main class="wrap page-intro"><h1>404</h1><p>${T('Страница не найдена', 'Page not found')}</p><p><a class="btn ghost" href="${homeHref()}">← ${T('На главную', 'Back home')}</a></p></main>`;
 };

 const loadingView = () => `<main class="wrap spa-loading" aria-busy="true"><div class="spa-skeleton" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div><p class="spa-loading-text">${T('Загрузка…', 'Loading…')}</p></main>`;

 const errorView = () => `<main class="wrap spa-error" aria-busy="false"><div class="empty-catalog"><span class="eyebrow">${T('ОШИБКА', 'ERROR')}</span><h1>${T('Не удалось загрузить страницу', 'Could not load the page')}</h1><p>${T('Проверь подключение и попробуй ещё раз.', 'Check your connection and try again.')}</p><p><button class="btn" type="button" data-retry>${T('Повторить', 'Try again')}</button></p><p><a class="btn ghost" href="${homeHref()}">← ${T('На главную', 'Back home')}</a></p></div></main>`;

 const setMainHtml = html => {
  const app = document.getElementById('app');
  if (!app) return;
  const template = document.createElement('template');
  template.innerHTML = String(html || '').trim();
  let main = template.content.firstElementChild;
  if (!main) return;
  if (main.tagName !== 'MAIN') {
   const wrapper = document.createElement('main');
   wrapper.className = 'wrap';
   wrapper.appendChild(main);
   main = wrapper;
  }
  main.id = 'spa-main';
  main.setAttribute('tabindex', '-1');
  main.removeAttribute('aria-busy');
  const current = app.querySelector(':scope > main');
  if (current) {
   current.replaceWith(main);
  } else {
   const footer = app.querySelector(':scope > footer');
   if (footer) app.insertBefore(main, footer);
   else app.appendChild(main);
  }
 };

 const scrollPage = top => {
  const value = Number.isFinite(Number(top)) ? Math.max(0, Number(top)) : 0;
  try {
   const root = document.documentElement;
   const previous = root.style.scrollBehavior;
   root.style.scrollBehavior = 'auto';
   window.scrollTo(0, value);
   root.style.scrollBehavior = previous;
  } catch (error) {
   try { window.scrollTo(0, value); } catch (ignored) { /* ignore */ }
  }
 };

 const scrollToHash = hash => {
  if (!hash) return;
  let id = '';
  try { id = decodeURIComponent(String(hash).replace(/^#/, '')); }
  catch (error) { return; }
  if (!id) return;
  const element = document.getElementById(id);
  if (element) {
   try { element.scrollIntoView({block: 'start'}); } catch (error) { /* ignore */ }
  }
 };

 const focusMain = () => {
  const main = document.querySelector('#app > main');
  if (!main) return;
  try { main.focus({preventScroll: true}); }
  catch (error) { try { main.focus(); } catch (ignored) { /* ignore */ } }
 };

 const postRender = () => {
  const main = document.querySelector('#app > main');
  if (main) main.removeAttribute('aria-busy');
  const hero = document.querySelector('.hero-project img');
  if (hero) {
   hero.addEventListener('error', () => hero.remove(), {once: true});
   if (hero.complete && hero.naturalWidth === 0) hero.remove();
  }
 };

 const syncFooterSocials = () => {
  const footer = document.querySelector('#app > footer.footer');
  if (!footer) return;
  const existing = footer.querySelector('.footer-socials');
  if (currentPage === 'links') {
   if (existing) existing.remove();
   return;
  }
  if (existing) return;
  const inner = footer.querySelector('.footer-inner');
  if (!inner) return;
  const template = document.createElement('template');
  template.innerHTML = footerSocials().trim();
  const node = template.content.firstElementChild;
  if (!node) return;
  const copy = footer.querySelector('.footer-copy');
  inner.insertBefore(node, copy || null);
 };

 const refreshShell = () => {
  document.body.dataset.page = currentPage;
  document.documentElement.lang = currentLang;
  const home = homeHref();
  document.querySelectorAll('.navlinks a[data-nav], .mobile-nav a[data-nav]').forEach(link => {
   const item = navItems.find(entry => entry[0] === link.dataset.nav);
   if (!item) return;
   link.href = item[1] === '/' ? home : localizedHref(item[1]);
   const active = navActive(item[0]);
   link.classList.toggle('active', active);
   if (active) link.setAttribute('aria-current', 'page');
   else link.removeAttribute('aria-current');
  });
  const brand = document.querySelector('.brand');
  if (brand) brand.href = home;
  const footerBrand = document.querySelector('.footer-brand');
  if (footerBrand) footerBrand.href = home;
  const lang = document.getElementById('lang');
  if (lang) lang.textContent = isEn() ? 'RU' : 'EN';
  const mobile = document.getElementById('mobile-nav');
  if (mobile) mobile.classList.remove('open');
  const modal = document.getElementById('modal');
  if (modal) modal.classList.remove('open');
  syncFooterSocials();
 };

 const refreshShellText = () => {
  document.querySelectorAll('.navlinks a[data-nav], .mobile-nav a[data-nav]').forEach(link => {
   const item = navItems.find(entry => entry[0] === link.dataset.nav);
   if (item) link.textContent = T(item[2], item[3]);
  });
  const lang = document.getElementById('lang');
  if (lang) lang.textContent = isEn() ? 'RU' : 'EN';
  const socials = document.querySelector('.footer-socials');
  if (socials) socials.setAttribute('aria-label', T('Социальные сети', 'Social networks'));
 };

 const activatePublishedStylesheet = link => {
  document.querySelectorAll('link[data-spa-pending="1"]').forEach(node => {
   if (node !== link) node.remove();
  });
  const current = document.getElementById('cms-visual-published-style');
  if (link) {
   if (current && current !== link) current.remove();
   link.id = 'cms-visual-published-style';
   link.media = 'all';
   link.removeAttribute('data-spa-pending');
  } else if (current) {
   current.remove();
  }
 };

 const showNavigating = active => {
  if (!document.body) return;
  if (active) document.body.dataset.navigating = '1';
  else document.body.removeAttribute('data-navigating');
 };

 const ensureShell = () => {
  const app = document.getElementById('app');
  if (!app) return;
  if (shellReady && app.querySelector(':scope > footer.footer')) return;
  app.innerHTML = header() +
   '<div id="spa-progress" aria-hidden="true"></div>' +
   '<main class="wrap spa-loading" aria-busy="true"></main>' +
   footer();
  shellReady = true;
  bindShell();
 };

 const destroyShell = () => {
  const app = document.getElementById('app');
  if (app) app.innerHTML = '';
  shellReady = false;
  showNavigating(false);
 };

 const commitRoute = (route, data, options = {}) => {
  data = data || {};
  const initial = Boolean(options.initial);
  const languageChanged = Boolean(options.languageChanged ||
   (routeState && routeState.lang !== route.lang));
  currentPage = route.name;
  currentLang = route.lang;
  routeState = route;
  document.body.dataset.page = currentPage;
  if (Array.isArray(data.projects)) {
   WORKS = data.projects;
   window.WORKS = WORKS;
   applyReleaseManifest();
  }
  if (Array.isArray(data.categories)) setCategories(data.categories);
  else rebuildCategoryMap();
  if (data.site && typeof data.site === 'object') siteConfig = data.site;
  if (route.name === 'publications') publicationFeed = data.feed || emptyPublicationFeed(route);
  publicationDetail = route.name === 'publication' ? (data.detail || null) : null;
  publicationError = route.name === 'publications' ? (data.error || '') : '';
  projectReadmeHtml = typeof data.readmeHtml === 'string' ? data.readmeHtml : '';
  const html = buildView(route);
  const targetScroll = !initial && !options.hash
   ? (options.scrollTo == null ? 0 : options.scrollTo) : null;
  const restoreScrollAfterTransition = () => {
   if (targetScroll == null) return;
   if (options.isCurrent && !options.isCurrent()) return;
   scrollPage(targetScroll);
  };
  const mutate = () => {
   if (options.isCurrent && !options.isCurrent()) return;
   if (languageChanged && SPA_ACTIVE) {
    if (window.SiteVisual && typeof window.SiteVisual.resetInitial === 'function') {
     window.SiteVisual.resetInitial(document);
    }
    refreshShellText();
   }
   let publishedDoc = null;
   if (!initial && SPA_ACTIVE) {
    publishedDoc = data.visual && data.visual.published
     ? data.visual.published : null;
    window.__CMS_VISUAL_PUBLISHED__ = publishedDoc;
    activatePublishedStylesheet(data.visual ? data.visual.link : null);
   }
   updateMeta(route, data);
   setMainHtml(html);
   refreshShell();
   if (!initial && SPA_ACTIVE) {
    if (window.SiteVisual && typeof window.SiteVisual.applyPublished === 'function') {
     window.SiteVisual.applyPublished(currentPage, currentLang, publishedDoc);
    } else if (window.SiteVisual && typeof window.SiteVisual.applyPage === 'function') {
     window.SiteVisual.applyPage(currentPage, currentLang);
    }
   } else if (window.SiteVisual && typeof window.SiteVisual.applyPage === 'function') {
    window.SiteVisual.applyPage(currentPage, currentLang);
   }
   postRender();
   if (!initial) {
    if (options.hash) scrollToHash(options.hash);
    else scrollPage(targetScroll == null ? 0 : targetScroll);
    focusMain();
   } else if (location.hash) {
    scrollToHash(location.hash);
   }
  };
  if (initial || previewMode || reducedMotion || options.transition === false) {
   mutate();
   return Promise.resolve();
  }
  if (!options.mainOnly && typeof document.startViewTransition === 'function') {
   try {
    const transition = document.startViewTransition(mutate);
    return Promise.resolve(transition.finished)
     .then(restoreScrollAfterTransition)
     .catch(() => {});
   } catch (error) {
    mutate();
    restoreScrollAfterTransition();
    return Promise.resolve();
   }
  }
  return new Promise(resolve => {
   const current = document.querySelector('#app > main');
   if (current) current.classList.add('spa-leaving');
   setTimeout(() => {
    if (options.isCurrent && !options.isCurrent()) {
     if (current) current.classList.remove('spa-leaving');
     resolve();
     return;
    }
    mutate();
    const next = document.querySelector('#app > main');
    if (next) {
     next.classList.add('spa-entering');
     const raf = window.requestAnimationFrame || (callback => setTimeout(callback, 16));
     raf(() => next.classList.remove('spa-entering'));
    }
    setTimeout(() => {
     restoreScrollAfterTransition();
     resolve();
    }, 220);
   }, 120);
  });
 };

 const renderError = (route, error) => {
  const languageChanged = currentLang !== route.lang;
  if (SPA_ACTIVE && languageChanged &&
      window.SiteVisual && typeof window.SiteVisual.resetInitial === 'function') {
   window.SiteVisual.resetInitial(document);
  }
  currentPage = route.name;
  currentLang = route.lang;
  routeState = route;
  document.body.dataset.page = currentPage;
  if (SPA_ACTIVE) window.__CMS_VISUAL_PUBLISHED__ = null;
  activatePublishedStylesheet(null);
  updateMeta(route, {});
  if (languageChanged) refreshShellText();
  document.title = T('Ошибка - stakanyash', 'Error - stakanyash');
  document.documentElement.lang = currentLang;
  setMeta('description', T('Не удалось загрузить страницу.', 'Could not load the page.'));
  setMainHtml(errorView());
  refreshShell();
  if (window.SiteVisual && typeof window.SiteVisual.applyPage === 'function') {
   window.SiteVisual.applyPage(currentPage, currentLang);
  }
  postRender();
  scrollPage(0);
  focusMain();
  console.warn('[spa] route failed', error);
 };

 const renderNotFound = route => {
  const languageChanged = currentLang !== route.lang;
  if (SPA_ACTIVE && languageChanged &&
      window.SiteVisual && typeof window.SiteVisual.resetInitial === 'function') {
   window.SiteVisual.resetInitial(document);
  }
  currentPage = 'notfound';
  currentLang = route.lang;
  routeState = route;
  document.body.dataset.page = currentPage;
  if (SPA_ACTIVE) window.__CMS_VISUAL_PUBLISHED__ = null;
  activatePublishedStylesheet(null);
  document.documentElement.lang = currentLang;
  const title = T('Страница не найдена - stakanyash', 'Page not found - stakanyash');
  const description = T('Запрошенная страница не найдена.', 'The requested page was not found.');
  document.title = title;
  setMeta('description', description);
  setMeta('og:title', title, true);
  setMeta('og:description', description, true);
  setMeta('og:type', 'website', true);
  setMeta('og:url', location.href, true);
  removeMeta('og:image', true);
  const canonical = document.head.querySelector('link[rel="canonical"]');
  if (canonical) canonical.remove();
  if (languageChanged) refreshShellText();
  setMainHtml(buildView(route));
  refreshShell();
  postRender();
  scrollPage(0);
  focusMain();
 };

 const beginNavigation = async (route, options = {}) => {
  if (!route) return false;
  if (route.name === 'notfound') {
   const token = ++navToken;
   if (navController) navController.abort();
   if (SPA_ACTIVE && options.historyMode === 'push') {
    try {
     if (routeState) {
      history.replaceState(
       {...history.state, spa: true, scrollY: window.scrollY, route: routeKey(routeState)},
       '',
       location.href
      );
     }
     history.pushState(
      {spa: true, scrollY: 0, route: routeKey(route)},
      '',
      `${options.href || routeUrl(route)}${options.hash || ''}`
     );
    } catch (error) { /* history may be unavailable */ }
   }
   renderNotFound(route);
   if (token === navToken) showNavigating(false);
   return true;
  }
  if (!options.initial && !options.force && routeState &&
      routeKey(route) === routeKey(routeState)) {
   if (options.historyMode === 'push') scrollPage(0);
   return false;
  }
  const token = ++navToken;
  if (navController) navController.abort();
  const controller = new AbortController();
  navController = controller;
  const signal = controller.signal;
  if (SPA_ACTIVE && options.historyMode === 'push') {
   try {
    if (routeState) {
     history.replaceState(
      {...history.state, spa: true, scrollY: window.scrollY, route: routeKey(routeState)},
      '',
      location.href
     );
    }
    history.pushState(
     {spa: true, scrollY: 0, route: routeKey(route)},
     '',
     `${routeUrl(route)}${options.hash || ''}`
    );
   } catch (error) { /* history may be unavailable */ }
  }
  showNavigating(true);
  try {
   const data = await loadRouteData(route, signal, Boolean(options.initial));
   if (signal.aborted || token !== navToken) return false;
   await commitRoute(route, data, {
    ...options,
    isCurrent: () => !signal.aborted && token === navToken,
   });
   if (options.initial && SPA_ACTIVE) {
    try {
     history.replaceState(
      {spa: true, scrollY: window.scrollY, route: routeKey(route)},
      '',
      location.href
     );
    } catch (error) { /* ignore */ }
   }
   return true;
  } catch (error) {
   if (error && error.name === 'AbortError') return false;
   if (signal.aborted || token !== navToken) return false;
   try { controller.abort(); } catch (ignored) { /* ignore */ }
   renderError(route, error);
   return false;
  } finally {
   if (token === navToken) showNavigating(false);
  }
 };

 const switchPreviewLanguage = next => {
  currentLang = next;
  if (routeState) routeState = {...routeState, lang: next};
  rebuildCategoryMap();
  destroyShell();
  ensureShell();
  const html = buildView(routeState);
  updateMeta(routeState, {detail: publicationDetail});
  setMainHtml(html);
  refreshShell();
  if (window.SiteVisual && typeof window.SiteVisual.applyPage === 'function') {
   window.SiteVisual.applyPage(currentPage, currentLang);
  }
  postRender();
 };

 const handleThemeToggle = () => {
  const next = document.body.classList.contains('light') ? 'dark' : 'light';
  document.body.classList.add('theme-transition');
  void document.body.offsetWidth;
  document.body.classList.toggle('light', next === 'light');
  try { localStorage.setItem('stakanyash-theme', next); } catch (error) { /* ignore */ }
  const themeButton = document.getElementById('theme');
  if (themeButton) themeButton.innerHTML = iconTheme();
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) themeMeta.setAttribute('content', next === 'light' ? '#eee9e2' : '#171a1c');
  setTimeout(() => document.body.classList.remove('theme-transition'), 360);
 };

 const applyStoredTheme = () => {
  let light = false;
  try { light = localStorage.getItem('stakanyash-theme') === 'light'; }
  catch (error) { light = false; }
  document.body.classList.toggle('light', light);
  const themeMeta = document.querySelector('meta[name="theme-color"]');
  if (themeMeta) themeMeta.setAttribute('content', light ? '#eee9e2' : '#171a1c');
 };

 const handleLanguageToggle = () => {
  const next = isEn() ? 'ru' : 'en';
  try { localStorage.setItem('stakanyash-language', next); } catch (error) { /* ignore */ }
  if (previewMode) {
   switchPreviewLanguage(next);
   return;
  }
  const current = routeState || parseRoute(location);
  const target = {...current, lang: next};
  if (SPA_ACTIVE) {
   beginNavigation(target, {historyMode: 'push', languageChanged: true, mainOnly: true});
   return;
  }
  location.href = routeUrl(target);
 };

 const openImage = src => {
  const modal = document.getElementById('modal');
  if (!modal) return;
  const image = modal.querySelector('img');
  if (image) image.src = String(src || '');
  modal.classList.add('open');
 };

 const onDocumentClick = event => {
  const target = event.target;
  if (!target || !target.closest) return;
  const image = target.closest('[data-image]');
  if (image) {
   event.preventDefault();
   openImage(image.dataset.image);
   return;
  }
  const retry = target.closest('[data-retry]');
  if (retry) {
   event.preventDefault();
   beginNavigation(routeState || parseRoute(location), {historyMode: 'none', force: true});
  }
 };

 const onImageError = event => {
  const target = event.target;
  if (target && target.matches && target.matches('.hero-project img')) target.remove();
 };

 const onLinkClick = event => {
  if (!SPA_ACTIVE || event.defaultPrevented || event.button !== 0 ||
      event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = event.target;
  if (!target || !target.closest) return;
  const anchor = target.closest('a[href]');
  if (!anchor) return;
  if (anchor.dataset.noSpa !== undefined) return;
  if (anchor.hasAttribute('download')) return;
  const rel = String(anchor.getAttribute('rel') || '').toLowerCase().split(/\s+/);
  if (rel.includes('external')) return;
  if (anchor.target && anchor.target !== '_self') return;
  const raw = anchor.getAttribute('href');
  if (!raw || raw.startsWith('#') || /^(mailto|tel|javascript):/i.test(raw)) return;
  let url;
  try { url = new URL(raw, location.href); } catch (error) { return; }
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith('/admin') || url.pathname.startsWith('/api/') ||
      url.pathname.startsWith('/assets/') || url.pathname.startsWith('/scripts/') ||
      url.pathname.startsWith('/styles/')) return;
  if (url.searchParams.get('spa') === '0') return;
  if (/\.html?$/i.test(url.pathname) || url.pathname === '/tools' ||
      url.pathname === '/tools/' || url.pathname === '/gamedev' ||
      url.pathname === '/gamedev/' || url.pathname === '/en/gamedev' ||
      url.pathname === '/en/gamedev/') return;
  const samePath = url.pathname === location.pathname && url.search === location.search;
  if (samePath) {
   if (!url.hash) {
    event.preventDefault();
    scrollPage(0);
   }
   return;
  }
  const route = parseRoute(url);
  if (route.name === 'notfound') {
   if (/\.[a-z0-9]{1,8}$/i.test(url.pathname)) return;
   event.preventDefault();
   beginNavigation(route, {
    historyMode: 'push',
    href: `${url.pathname}${url.search}`,
    hash: url.hash || '',
   });
   return;
  }
  event.preventDefault();
  beginNavigation(route, {historyMode: 'push', hash: url.hash || ''});
 };

 const onPopState = event => {
  if (!SPA_ACTIVE) return;
  const route = parseRoute(location);
  const saved = event.state && Number.isFinite(Number(event.state.scrollY))
   ? Number(event.state.scrollY) : 0;
  beginNavigation(route, {
   historyMode: 'none',
   force: true,
   scrollTo: saved,
   hash: location.hash || '',
  });
 };

 let documentListenersBound = false;
 const bindDocumentEvents = () => {
  if (documentListenersBound) return;
  documentListenersBound = true;
  document.addEventListener('click', onDocumentClick);
  document.addEventListener('error', onImageError, true);
 };

 const bindShell = () => {
  const lang = document.getElementById('lang');
  if (lang) lang.addEventListener('click', handleLanguageToggle);
  const theme = document.getElementById('theme');
  if (theme) theme.addEventListener('click', handleThemeToggle);
  const menu = document.getElementById('menu');
  if (menu) {
   menu.addEventListener('click', () => {
    const mobile = document.getElementById('mobile-nav');
    if (mobile) mobile.classList.toggle('open');
   });
  }
  const modal = document.getElementById('modal');
  if (modal) {
   const close = () => modal.classList.remove('open');
   const button = modal.querySelector('button');
   if (button) button.addEventListener('click', close);
   modal.addEventListener('click', event => {
    if (event.target === modal) close();
   });
  }
 };

 const boot = async () => {
  let route = previewMode ? routeFromPreview() : parseRoute(location);
  if (!previewMode && route.name === 'notfound' && isStaticPage) {
   route = {name: 'catalog', lang: currentLang, params: new URLSearchParams()};
  }
  currentPage = route.name;
  currentLang = route.lang;
  routeState = route;
  document.documentElement.dataset.spa = SPA_ACTIVE ? '1' : '0';
  applyStoredTheme();
  ensureShell();
  bindDocumentEvents();
  if (SPA_ACTIVE) {
   try { history.scrollRestoration = 'manual'; } catch (error) { /* ignore */ }
   try {
    history.replaceState(
     {...history.state, spa: true, scrollY: window.scrollY, route: routeKey(route)},
     '',
     location.href
    );
   } catch (error) { /* ignore */ }
   document.addEventListener('click', onLinkClick);
   window.addEventListener('popstate', onPopState);
  }
  setMainHtml(loadingView());
  await beginNavigation(route, {initial: true, historyMode: 'none'});
 };

 boot().catch(error => {
  console.error('[spa] boot failed', error);
  const route = previewMode ? routeFromPreview() : (routeState || parseRoute(location));
  try { renderError(route, error); } catch (ignored) { /* ignore */ }
 });
})();
