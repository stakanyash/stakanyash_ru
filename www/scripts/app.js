(() => {
 const $ = (s,root=document)=>root.querySelector(s);
 const pathIsEnglish = location.pathname === '/en' || location.pathname.startsWith('/en/');
 let currentLang = pathIsEnglish ? 'en' : 'ru';
 const isEn = () => currentLang === 'en';
 const T = (ru,en) => isEn()?en:ru;
 const homeHref = () => isEn() ? '/en' : '/';
 const localizedHref = path => `${isEn() ? '/en' : ''}${path}`;
 const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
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
 const setCategories = rows => {
  categoryRows=(Array.isArray(rows)?rows:[]).slice().sort((a,b)=>(Number(a.sort_order)||0)-(Number(b.sort_order)||0)||String(a.tag).localeCompare(String(b.tag)));
  categoryMap=Object.fromEntries(categoryRows.map(c=>[c.tag,isEn()?c.name_en:c.name_ru]));
 };
 WORKS.forEach(p => { if (Array.isArray(releaseManifest[p.id])) p.downloads = releaseManifest[p.id]; });
 const projectUrl = p => `${localizedHref('/project')}?id=${encodeURIComponent(p.id)}`;
 const image = (src,alt='') => src ? `<img src="${esc(src)}" alt="${esc(alt)}" loading="lazy">` : `<div class="empty-art">${T('ИЗОБРАЖЕНИЕ НЕ ДОБАВЛЕНО','NO IMAGE AVAILABLE')}</div>`;
 const navItems = [['home','/','Главная','Home'],['catalog','/projects','Проекты','Projects'],['links','/links','Ссылки','Links']];
 const currentPage = document.body.dataset.page;
 const assetPath = src => {const value=String(src||'').trim();if(!value)return '';if(value.startsWith('/')&&!value.startsWith('//'))return value;if(/^https:\/\//i.test(value))return value;return '/'+value.replace(/^\/+/, '').split('/').map(encodeURIComponent).join('/');}; 
 const header = () => `<header class="topbar"><div class="wrap nav"><a class="brand" href="${homeHref()}"><img src="/assets/brand-mark.png" alt=""><span>stakanyash</span></a><nav class="navlinks">${navItems.map(([id,url,ru,en])=>`<a class="${currentPage===id||(id==='catalog'&&currentPage==='project')?'active':''}" href="${url==='/'?homeHref():localizedHref(url)}">${T(ru,en)}</a>`).join('')}</nav><div class="navtools"><button class="pill" id="lang">${isEn()?'RU':'EN'}</button><button class="pill" id="theme" aria-label="Toggle theme">${iconTheme()}</button><button class="pill mobile-toggle" id="menu" aria-label="Menu">${iconMenu()}</button></div><nav class="mobile-nav" id="mobile-nav">${navItems.map(([id,url,ru,en])=>`<a class="${currentPage===id||(id==='catalog'&&currentPage==='project')?'active':''}" href="${url==='/'?homeHref():localizedHref(url)}">${T(ru,en)}</a>`).join('')}</nav></div></header>`;
 const footerSocials = () => currentPage==='links' ? '' : `<nav class="footer-socials" aria-label="${T('Социальные сети','Social networks')}">${socialLinks.map(x=>`<a class="footer-social social-${esc(x.id)}" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer"><span class="footer-social-mark">${brandIcon(x.id)}</span><span>${esc(x.name)}</span></a>`).join('')}</nav>`;
 const footer = () => `<footer class="footer"><div class="wrap footer-inner"><a class="footer-brand" href="${homeHref()}"><img src="/assets/brand-mark.png" alt="">stakanyash</a>${footerSocials()}<span class="footer-copy">© ${new Date().getFullYear()} stakanyash</span></div></footer><div class="modal" id="modal"><button aria-label="Close">${iconClose()}</button><img alt=""></div>`;
 const card = (p,large=false) => {const t=projectText(p);const category=categoryMap[p.kind]||t.type||p.kind||'';return `<a class="work-card ${large?'large':''}" href="${projectUrl(p)}"><div class="work-image">${image(assetPath(p.cover),p.title)}</div><div class="work-body"><span class="eyebrow">${esc(category)}</span>${p.legacy?`<span class="legacy-tag">${T('Legacy','Legacy')}</span>`:''}<h3>${esc(p.title)}</h3><p>${esc(t.short)}</p><div class="work-meta"><span>${T('Открыть проект','View project')}</span><span class="work-arrow" aria-hidden="true">${iconArrow()}</span></div></div></a>`};
 const emptyState = () => `<div class="empty-catalog"><span class="eyebrow">${T('ПОКА ПУСТО','COMING SOON')}</span><h2>${T('Проекты появятся здесь','Projects will appear here')}</h2><p>${T('Каталог постепенно наполняется. Новые проекты будут опубликованы здесь.','The catalogue is being prepared. New projects will appear here.')}</p></div>`;
 const heroPlaceholder = () => `<div class="hero-frame hero-placeholder"><div class="hero-caption"><strong>${T('Мои проекты','My projects')}</strong><span>STAKANYASH</span></div></div>`;
 const heroBlock = () => {const heroId=String(siteConfig.hero_project_id||'');const p=heroId?WORKS.find(item=>item.id===heroId):null;if(!p)return heroPlaceholder();const t=projectText(p);const cover=assetPath(p.cover);const category=categoryMap[p.kind]||t.type||p.kind||'';return `<a class="hero-frame hero-placeholder hero-project" href="${projectUrl(p)}" aria-label="${esc(p.title)}">${cover?`<img src="${esc(cover)}" alt="${esc(p.title)}" loading="eager">`:''}<div class="hero-caption"><strong>${esc(p.title)}</strong><span>${esc(category||T('Открыть проект','View project'))} ${iconArrow()}</span></div></a>`;};
 const home = () => { const featured=WORKS.filter(p=>p.featured); const items=featured.length?featured:WORKS.slice(0,3); return `<main class="wrap"><section class="home-intro"><div class="intro-copy"><span class="eyebrow">${T('ЛИЧНЫЙ САЙТ И ПРОЕКТЫ','PERSONAL WEBSITE & PROJECTS')}</span><h1>${T('Привет, я stakanyash','Hi, I’m stakanyash')}</h1><p>${T('Здесь собраны мои проекты, инструменты и эксперименты.','A place for my projects, tools and experiments.')}</p><div class="actions"><a class="btn" href="${localizedHref('/projects')}">${T('Каталог проектов','Project catalogue')} ${iconArrow()}</a><a class="btn ghost" href="https://github.com/stakanyash" target="_blank" rel="noopener noreferrer">GitHub ${iconArrow()}</a></div></div>${heroBlock()}</section><section class="section">${items.length?`<div class="section-head"><div><span class="eyebrow">${T('В ФОКУСЕ','IN FOCUS')}</span><h2>${T('Избранные проекты','Featured projects')}</h2></div><a href="${localizedHref('/projects')}">${T('Все проекты','All projects')} ${iconArrow()}</a></div><div class="work-grid">${items.map(p=>card(p)).join('')}</div>`:emptyState()}</section></main>`; };
 const sectionBlock = (id, title, subtitle, items) => items.length ? `<section class="catalog-section" id="${esc(id)}"><div class="catalog-section-head"><div><span class="eyebrow">${esc(subtitle)}</span><h2>${esc(title)}</h2></div><span class="section-count">${String(items.length).padStart(2,'0')}</span></div><div class="catalog-grid">${items.map(p=>card(p)).join('')}</div></section>` : '';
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
  return `<main class="wrap"><section class="page-intro"><div><span class="eyebrow">${subtitle}</span><h1>${pageTitle}</h1></div></section>${sections.length?sections.join(''):emptyState()}</main>`;
 };
 const projectPage = id => {
  const p=WORKS.find(x=>x.id===id); if(!p) return `<main class="wrap page-intro"><h1>404</h1><p>${T('Проект не найден','Project not found')}</p></main>`;
  const t=projectText(p); const images=[...(p.cover?[p.cover]:[]),...(p.gallery||[])].filter((v,i,a)=>a.indexOf(v)===i);
  const downloads = Array.isArray(p.downloads) ? p.downloads : [];
  const downloadsMarkup = downloads.length ? downloads.map(file => `<article class="release-item"><div class="release-main"><span class="release-version">${esc(file.version || T('Сборка','Build'))}</span><strong>${esc(file.name || p.title)}</strong><span class="release-meta">${[file.platform,file.size,file.date].filter(Boolean).map(esc).join(' · ')}</span>${(isEn()?(file.notes_en||file.notes):(file.notes_ru||file.notes))?`<p>${esc(isEn()?(file.notes_en||file.notes):(file.notes_ru||file.notes))}</p>`:''}</div><a class="btn release-download" href="${esc(assetPath(file.file))}" download>${T('Скачать','Download')} ${iconDownload()}</a></article>`).join('') : `<div class="release-empty"><span class="release-empty-icon">${iconDownload()}</span><div><strong>${T('Загрузки пока не опубликованы','No downloads published yet')}</strong><p>${T('Когда для этого проекта появятся сборки, их можно будет скачать прямо отсюда.','When builds are available for this project, they will be downloadable directly from this page.')}</p></div></div>`;
  const devs=Array.isArray(p.developers)?p.developers:[]; const participants=Array.isArray(p.participants)?p.participants:[]; const legacyCredits=(p.contributors||[]); const people=[...devs.map(name=>({name,contribution:T('Разработка','Development')})),...participants.filter(c=>!devs.some(name=>String(name).toLowerCase()===String(c.name).toLowerCase()))]; const localizedCredits=isEn()?(p.credits_en||p.credits||''):(p.credits||''); const contributors=(people.length||localizedCredits||legacyCredits.length)?`<section class="section project-contributors"><div class="section-head"><div><span class="eyebrow">${T('АВТОРСТВО','CREDITS')}</span><h2>${T('Участники разработки','Project contributors')}</h2></div></div>${people.length?`<div class="contributors-grid">${people.map(c=>{const contribution=isEn()?(c.contribution_en||c.contribution||''):(c.contribution||'');return `<article class="contributor-card"><strong>${esc(c.name)}</strong>${contribution?`<p>${esc(contribution)}</p>`:''}</article>`}).join('')}</div>`:''}${localizedCredits?`<div class="credits-notes">${esc(localizedCredits).replace(/\n/g,'<br>')}</div>`:''}${legacyCredits.length?`<div class="contributors-grid legacy-contributors">${legacyCredits.map(c=>`<article class="contributor-card"><strong>${esc(c.name)}</strong><p>${esc(c.role||T('Участник','Contributor'))}${c.contribution?` · ${esc(c.contribution)}`:''}</p></article>`).join('')}</div>`:''}</section>`:'';
  const readme = p.readme && p.readme.has_content ? `<section class="section readme-section"><details><summary><span class="eyebrow">${T('ПОДРОБНОЕ ОПИСАНИЕ','DETAILED DESCRIPTION')}</span><strong>${T('README проекта','Project README')}</strong></summary><div class="readme-content" id="project-readme">${T('Загрузка описания…','Loading description…')}</div></details></section>` : '';
  return `<main class="wrap"><section class="project-hero"><div class="project-copy"><span class="eyebrow">${esc(categoryMap[p.kind]||t.type||p.kind||'')}${p.legacy?` · ${T('LEGACY · НЕАКТУАЛЕН','LEGACY')}`:''}</span><h1>${esc(p.title)}</h1><p class="lead">${esc(t.short)}</p><div class="project-links"><a class="btn" href="https://github.com/${encodeURIComponent(p.owner||'').replace(/%2F/g,'')}/${encodeURIComponent(p.repo||'').replace(/%2F/g,'')}" target="_blank" rel="noopener noreferrer">GitHub ${iconArrow()}</a>${p.release?`<a class="btn ghost" href="https://github.com/${encodeURIComponent(p.owner||'').replace(/%2F/g,'')}/${encodeURIComponent(p.repo||'').replace(/%2F/g,'')}/releases" target="_blank" rel="noopener noreferrer">${T('Релизы на GitHub','GitHub releases')} ${iconArrow()}</a>`:''}</div></div><div class="project-image">${image(assetPath(p.cover),p.title)}</div></section><section class="project-content"><article class="project-description"><span class="eyebrow">${T('О ПРОЕКТЕ','ABOUT THE PROJECT')}</span><h2>${T('Описание','Overview')}</h2><p>${esc(t.body||'').replace(/\n/g,'<br>')}</p>${images.length>1?`<div class="gallery">${images.map(src=>`<button data-image="${esc(assetPath(src))}" aria-label="${T('Открыть изображение','Open image')}">${image(assetPath(src),p.title)}</button>`).join('')}</div>`:''}</article><aside class="project-facts"><span class="eyebrow">${T('ДЕТАЛИ','DETAILS')}</span><h2>${T('Информация','Information')}</h2><div class="facts">${(t.facts||[]).map(([a,b])=>`<div class="fact"><span>${esc(a)}</span><strong>${esc(b)}</strong></div>`).join('')}${p.release?`<div class="fact"><span>${T('Версия релиза','Release version')}</span><strong>${esc(p.release)}</strong></div>`:''}</div></aside></section><section class="releases-section"><div class="releases-heading"><div><span class="eyebrow">${T('ЗАГРУЗКИ','DOWNLOADS')}</span><h2>${T('Релизы проекта','Project releases')}</h2></div><span class="release-host">${T('Загрузка напрямую с сайта','Direct website downloads')}</span></div><div class="release-list">${downloadsMarkup}</div></section>${contributors}${readme}</main>`;
 };
 const links = () => {
  const socials=socialLinks.map(socialLink);
  return `<main class="wrap links-page"><section class="page-intro"><div><span class="eyebrow">${T('СОЦСЕТИ И ПРОЕКТЫ','SOCIALS & PROJECTS')}</span><h1>${T('Ссылки','Links')}</h1></div></section><section class="social-grid">${socials.map((x,i)=>`<a class="social-card social-${x.id}" href="${x.url}" target="_blank" rel="noopener noreferrer"><span class="social-mark">${brandIcon(x.id)}</span><span class="social-copy"><strong>${x.name}</strong><small>${x.handle}</small><span class="social-description">${x.desc}</span></span><span class="social-arrow" aria-hidden="true">${iconArrow()}</span></a>`).join('')}</section></main>`;
 };
 const setMeta = (name, value, property=false) => {
  const selector=property?`meta[property="${name}"]`:`meta[name="${name}"]`;
  let node=document.head.querySelector(selector);
  if(!node){node=document.createElement('meta');if(property)node.setAttribute('property',name);else node.setAttribute('name',name);document.head.appendChild(node);}
  node.setAttribute('content',value);
 };
 const render = () => {
  document.body.classList.toggle('light',localStorage.getItem('stakanyash-theme')==='light');
  const themeMeta=document.querySelector('meta[name="theme-color"]');
  if(themeMeta)themeMeta.setAttribute('content',document.body.classList.contains('light')?'#eee9e2':'#171a1c');
  let content='';
  let pageTitle='stakanyash - '+T('личный сайт и проекты','personal website and projects');
  let pageDescription=T('Личные проекты, инструменты и эксперименты stakanyash.','Personal projects, tools and experiments by stakanyash.');
  if(currentPage==='catalog') {
   pageTitle=T('Проекты','Projects')+' - stakanyash';
   pageDescription=T('Каталог опубликованных проектов stakanyash.','Catalogue of published projects by stakanyash.');
  } else if(currentPage==='links') {
   pageTitle=T('Ссылки - stakanyash','Links - stakanyash');
   pageDescription=T('Социальные сети и проекты stakanyash.','Social profiles and projects by stakanyash.');
  } else if(currentPage==='project') {
   const projectId=new URLSearchParams(location.search).get('id') || document.body.dataset.project || window.__CMS_PREVIEW_PROJECT__?.id;
   const selected=WORKS.find(x=>x.id===projectId);
   if(selected){const localized=projectText(selected);pageTitle=selected.title+' - stakanyash';pageDescription=String(localized.short||localized.body||pageDescription).slice(0,300);}
   else {pageTitle=T('Проект не найден - stakanyash','Project not found - stakanyash');pageDescription=T('Запрошенный проект не найден.','The requested project was not found.');}
  }
  document.title=pageTitle;
  document.documentElement.lang=currentLang;
  setMeta('description',pageDescription);
  setMeta('og:title',pageTitle,true);setMeta('og:description',pageDescription,true);setMeta('og:type','website',true);setMeta('og:url',location.href,true);
  setMeta('twitter:card','summary');
  let canonical=document.head.querySelector('link[rel="canonical"]');
  if(!canonical){canonical=document.createElement('link');canonical.rel='canonical';document.head.appendChild(canonical);}
  const canonicalProjectId=new URLSearchParams(location.search).get('id');
  const languagePrefix=isEn()?'/en':'';
  canonical.href=currentPage==='project'&&canonicalProjectId
    ? `https://stakanyash.ru${languagePrefix}/project?id=${encodeURIComponent(canonicalProjectId)}`
    : `https://stakanyash.ru${languagePrefix}${currentPage==='home'?'':currentPage==='catalog'?'/projects':currentPage==='links'?'/links':'/project'}`;

  if(currentPage==='home') content=home();
  else if(currentPage==='project') content=projectPage(new URLSearchParams(location.search).get('id') || document.body.dataset.project || window.__CMS_PREVIEW_PROJECT__?.id);
  else if(currentPage==='links') content=links();
  else content=catalog();
  $('#app').innerHTML=header()+content+footer();
 const heroImage=$('.hero-project img'); if(heroImage){heroImage.addEventListener('error',()=>heroImage.remove());if(heroImage.complete&&heroImage.naturalWidth===0)heroImage.remove();}
  $('#lang').addEventListener('click',()=>{
   const nextLang=isEn()?'ru':'en';
   if(window.__CMS_PREVIEW_PROJECT__){currentLang=nextLang;render();return}
   const prefix=nextLang==='en'?'/en':'';
   let target=prefix||'/';
   if(currentPage==='catalog')target=`${prefix}/projects`;
   else if(currentPage==='links')target=`${prefix}/links`;
   else if(currentPage==='project'){
    const id=new URLSearchParams(location.search).get('id') || document.body.dataset.project || '';
    target=id&&WORKS.some(p=>p.id===id)?`${prefix}/project?id=${encodeURIComponent(id)}`:(prefix||'/');
   }
   localStorage.setItem('stakanyash-language',nextLang);
   location.href=target;
  });
  $('#theme').addEventListener('click',()=>{
   const next=document.body.classList.contains('light')?'dark':'light';
   document.body.classList.add('theme-transition');
   void document.body.offsetWidth;
   document.body.classList.toggle('light',next==='light');
   localStorage.setItem('stakanyash-theme',next);
   const themeButton=$('#theme');if(themeButton)themeButton.innerHTML=iconTheme();
   const themeMeta=document.querySelector('meta[name="theme-color"]');if(themeMeta)themeMeta.setAttribute('content',next==='light'?'#eee9e2':'#171a1c');
   setTimeout(()=>document.body.classList.remove('theme-transition'),360);
  });
  $('#menu')?.addEventListener('click',()=>$('#mobile-nav').classList.toggle('open'));
  const modal=$('#modal'); modal.querySelector('button').onclick=()=>modal.classList.remove('open');modal.onclick=e=>{if(e.target===modal)modal.classList.remove('open')};
  document.querySelectorAll('[data-image]').forEach(b=>b.addEventListener('click',()=>{modal.querySelector('img').src=b.dataset.image;modal.classList.add('open')}));
  const readmeHost=$('#project-readme'); if(readmeHost){const id=new URLSearchParams(location.search).get('id') || document.body.dataset.project || window.__CMS_PREVIEW_PROJECT__?.id || window.__CMS_PREVIEW_PROJECT__?.id;const preview=!!window.__CMS_PREVIEW_PROJECT__;const lang=isEn()?'en':'ru';const readmeUrl=preview?`/api/admin/projects/${encodeURIComponent(id)}/readme-html?lang=${lang}`:`/api/projects/${encodeURIComponent(id)}/readme?lang=${lang}`;fetch(readmeUrl,preview?{headers:{'X-CSRF-Token':window.__CMS_PREVIEW_CSRF__||''}}:{}).then(r=>r.ok?r.text():Promise.reject()).then(html=>{readmeHost.innerHTML=html}).catch(()=>{readmeHost.textContent=T('Не удалось загрузить подробное описание.','Could not load detailed description.')});}
 };
 (async()=>{if(window.__CMS_PREVIEW_PROJECT__){window.WORKS=[window.__CMS_PREVIEW_PROJECT__];setCategories(window.__CMS_PREVIEW_CATEGORIES__||[]);render();return;}try{const [response,cats]=await Promise.all([fetch('/api/projects',{cache:'no-store'}),fetch('/api/categories',{cache:'no-store'})]);if(response.ok)window.WORKS=await response.json();if(cats.ok)setCategories(await cats.json());}catch{}try{const response=await fetch('/api/site',{cache:'no-store'});if(response.ok){const config=await response.json();if(config&&typeof config==='object'&&!Array.isArray(config))siteConfig=config;}}catch{}render();})();
})();
