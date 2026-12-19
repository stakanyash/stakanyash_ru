import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect, sync_playwright  # noqa: E402

from conftest import TEST_PASSWORD, project_payload  # noqa: E402
from argon2 import PasswordHasher  # noqa: E402

CMS_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = CMS_ROOT.parent
BASE_URL = 'http://127.0.0.1'
PASSWORD = TEST_PASSWORD


class ApiClient:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.csrf = ''

    def call(self, path, method='GET', data=None):
        body = None if data is None else json.dumps(data, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(self.base + path, data=body, method=method)
        request.add_header('Origin', self.base)
        request.add_header('Content-Type', 'application/json; charset=utf-8')
        if self.csrf:
            request.add_header('X-CSRF-Token', self.csrf)
        with self.opener.open(request) as response:
            payload = response.read().decode('utf-8')
        return json.loads(payload) if payload else {}

    def login(self):
        self.csrf = self.call('/api/admin/login', 'POST', {'password': PASSWORD})['csrf']


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _wait_for_health(base, process):
    deadline = time.time() + 40
    while time.time() < deadline:
        if process.poll() is not None:
            raise RuntimeError('The CMS test server exited during startup')
        try:
            with urllib.request.urlopen(base + '/health', timeout=2) as response:
                if response.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(0.25)
    raise RuntimeError('The CMS test server did not become healthy')


def _seed(base):
    api = ApiClient(base)
    api.login()
    api.call('/api/admin/projects', 'POST', {
        'id': 'e2e-project',
        'title': 'E2E Project',
        'kind': 'tool',
        'owner': 'octocat',
        'repo': 'hello-world',
        'published': True,
        'rank': 10,
        'ru': {'short': 'Краткое описание', 'body': 'Описание проекта'},
        'en': {'short': 'Short description', 'body': 'Project description'},
        'cover': '/assets/brand-mark.png',
        'gallery': ['/assets/favicon.png'],
        'downloads': [{
            'name': 'E2E build', 'file': '/api/media/e2e.zip', 'version': '1.0',
        }],
        'participants': [],
        'developers': [],
        'readme': {
            'markdown': '# E2E\n\nReadme.',
            'markdown_ru': '# E2E\n\nТекст описания.',
            'markdown_en': '# E2E\n\nReadme text.',
            'source': 'manual',
            'status': 'manual',
        },
    })
    tag = api.call('/api/admin/publication-tags', 'POST', {
        'name_ru': 'Engine', 'name_en': 'Engine',
    })
    for index in range(11):
        api.call('/api/admin/publications', 'POST', {
            'slug': f'e2e-publication-{index}',
            'title_ru': f'E2E Publication {index}',
            'title_en': f'E2E Publication {index}',
            'summary_ru': 'Краткое описание публикации',
            'summary_en': 'Publication summary',
            'content_ru': '# Заголовок\n\nТекст **публикации**.',
            'content_en': '# Heading\n\nPublication **text**.',
            'category_slug': 'notes',
            'project_id': '',
            'cover': '',
            'status': 'published',
            'published_at': f'2026-12-{20 - index:02d}T10:00:00+00:00',
            'tags': [tag['slug']],
        })
    documents = {
        ('home', 'ru'): {
            'schema': 1, 'page': 'home', 'lang': 'ru',
            'overrides': {
                'home.intro.title': {
                    'content': {'text': 'E2E Home'},
                    'styles': {'desktop': {'color': '#ff0000'}},
                },
                'site.footer.copy': {'content': {'text': 'E2E Footer'}},
            },
            'custom': [{
                'id': 'custom-00000000ea01', 'type': 'heading',
                'parent': 'home.intro.copy', 'order': 0,
                'content': {'text': 'E2E custom heading'},
            }],
        },
        ('home', 'en'): {
            'schema': 1, 'page': 'home', 'lang': 'en',
            'overrides': {
                'home.intro.title': {
                    'content': {'text': 'E2E Home EN'},
                    'styles': {'desktop': {'color': '#00aa00'}},
                },
            },
            'custom': [],
        },
        ('catalog', 'ru'): {
            'schema': 1, 'page': 'catalog', 'lang': 'ru',
            'overrides': {'catalog.intro.title': {'content': {'text': 'E2E Catalog'}}},
            'custom': [],
        },
        ('publications', 'ru'): {
            'schema': 1, 'page': 'publications', 'lang': 'ru',
            'overrides': {
                'publications.intro.title': {'content': {'text': 'E2E Publications'}},
                'publications.grid': {'styles': {'desktop': {'gap': '21px'}}},
            },
            'custom': [],
        },
        ('publications', 'en'): {
            'schema': 1, 'page': 'publications', 'lang': 'en',
            'overrides': {
                'publications.intro.title': {'content': {'text': 'E2E Publications EN'}},
            },
            'custom': [],
        },
        ('links', 'ru'): {
            'schema': 1, 'page': 'links', 'lang': 'ru',
            'overrides': {'links.intro.title': {'content': {'text': 'E2E Links'}}},
            'custom': [],
        },
        ('project', 'ru'): {
            'schema': 1, 'page': 'project', 'lang': 'ru',
            'overrides': {
                'project.hero.title': {'content': {'fields': {'title': 'E2E Project Title'}}},
            },
            'custom': [],
        },
    }
    for (page, lang), document in documents.items():
        api.call(f'/api/admin/visual/pages/{page}/{lang}/publish', 'POST',
                 {'document': document})


@pytest.fixture(scope='session')
def live_site(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp('spa-e2e-data')
    port = _free_port()
    base = f'{BASE_URL}:{port}'
    env = {
        **os.environ,
        'CMS_DB': str(data_dir / 'cms.sqlite3'),
        'CMS_UPLOAD_DIR': str(data_dir / 'uploads'),
        'CMS_BACKUP_DIR': str(data_dir / 'backups'),
        'CMS_GENERATED_SITE_DIR': str(data_dir / 'generated-site'),
        'CMS_SITE_DIR': str(PROJECT_ROOT / 'www'),
        'CMS_ALLOWED_HOSTS': '127.0.0.1,localhost',
        'CMS_COOKIE_SECURE': 'false',
        'CMS_ADMIN_PASSWORD_HASH': PasswordHasher(
            time_cost=3, memory_cost=65536, parallelism=1
        ).hash(PASSWORD),
        'CMS_README_SYNC_HOURS': '8760',
        'CMS_BACKUP_INTERVAL_HOURS': '0',
        'CMS_MAX_JSON_MB': '16',
        'CMS_MAX_README_MB': '16',
        'CMS_TRUST_PROXY': 'false',
        'PYTHONPATH': str(CMS_ROOT),
    }
    process = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1',
         '--port', str(port), '--log-level', 'warning'],
        cwd=str(CMS_ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_health(base, process)
        _seed(base)
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        shutil.rmtree(data_dir, ignore_errors=True)


@pytest.fixture(scope='session')
def browser():
    try:
        playwright = sync_playwright().start()
        browser_ = playwright.chromium.launch(headless=True)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f'Playwright browser is unavailable: {exc}')
    try:
        yield browser_
    finally:
        browser_.close()
        playwright.stop()


@pytest.fixture
def spa_page(browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(f'console.{message.type}: {message.text}')
            if message.type == 'error' else None)
    page.errors = errors
    try:
        yield page
    finally:
        context.close()


@pytest.mark.e2e
def test_spa_navigation_keeps_shell_and_visual_layout(live_site, spa_page):
    page = spa_page
    initial_requests = []
    page.on('request', lambda request: initial_requests.append((request.resource_type, request.url)))
    page.goto(live_site + '/', wait_until='domcontentloaded')
    expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
    assert page.evaluate("document.documentElement.dataset.spa") == '1'
    assert sum(1 for _, url in initial_requests if url.endswith('/api/projects')) == 1
    assert not any('/api/visual/published' in url for _, url in initial_requests)
    expect(page.locator('.footer-copy')).to_have_text('E2E Footer')
    page.evaluate("document.querySelector('#app > header').__spaMarker = 'keep'")

    documents = []
    page.on('request', lambda request: documents.append(request.url)
            if request.resource_type == 'document' else None)
    page.click('.navlinks a[data-nav="catalog"]')
    expect(page).to_have_url(live_site + '/projects')
    expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
    assert page.evaluate("document.querySelector('#app > header').__spaMarker") == 'keep'
    assert documents == [], documents
    assert page.title() == 'Проекты - stakanyash'
    assert page.eval_on_selector('link[rel="canonical"]', 'el => el.href') == 'https://stakanyash.ru/projects'

    page.go_back()
    expect(page).to_have_url(live_site + '/')
    expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
    assert page.evaluate("document.querySelector('#app > header').__spaMarker") == 'keep'

    page.go_forward()
    expect(page).to_have_url(live_site + '/projects')
    page.click('#lang')
    expect(page).to_have_url(live_site + '/en/projects')
    expect(page.locator('.navlinks a[data-nav="links"]')).to_have_text('Links')
    assert page.evaluate("document.documentElement.lang") == 'en'
    assert page.eval_on_selector('link[rel="canonical"]', 'el => el.href') == 'https://stakanyash.ru/en/projects'
    assert page.errors == [], page.errors


@pytest.mark.e2e
def test_publications_filters_pagination_and_detail(live_site, spa_page):
    page = spa_page
    page.goto(live_site + '/publications', wait_until='domcontentloaded')
    expect(page.locator('.publication-card')).to_have_count(9)
    documents = []
    page.on('request', lambda request: documents.append(request.url)
            if request.resource_type == 'document' else None)
    page.locator('.publication-pagination a', has_text='Старше').click()
    expect(page).to_have_url(live_site + '/publications?page=2')
    expect(page.locator('.publication-card')).to_have_count(2)
    assert documents == [], documents

    page.click('a.filter[href="/publications?category=notes"]')
    expect(page).to_have_url(live_site + '/publications?category=notes')
    expect(page.locator('.publication-card')).to_have_count(9)
    page.click('a.filter[href="/publications?category=notes&tag=engine"]')
    expect(page).to_have_url(live_site + '/publications?category=notes&tag=engine')
    expect(page.locator('.publication-card')).to_have_count(9)

    page.locator('.publication-card-title a').first.click()
    expect(page).to_have_url(live_site + '/publication?slug=e2e-publication-0')
    expect(page.locator('.publication-header h1')).to_have_text('E2E Publication 0')
    expect(page.locator('.publication-content h1')).to_have_count(1)
    page.go_back()
    expect(page).to_have_url(live_site + '/publications?category=notes&tag=engine')
    expect(page.locator('.publication-card')).to_have_count(9)
    assert page.errors == [], page.errors


@pytest.mark.e2e
def test_direct_urls_f5_and_mpa_fallback(live_site, browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    try:
        response = page.goto(live_site + '/?spa=0', wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
        assert page.evaluate("document.documentElement.dataset.spa") == '0'
        documents = []
        page.on('request', lambda request: documents.append(request.url)
                if request.resource_type == 'document' else None)
        page.click('.navlinks a[data-nav="catalog"]')
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        assert documents, 'MPA fallback must request a new document'
        assert page.evaluate("document.documentElement.dataset.spa") == '0'

        response = page.goto(live_site + '/publication?slug=e2e-publication-0',
                             wait_until='domcontentloaded')
        assert response.status == 200
        expect(page.locator('.publication-header h1')).to_have_text('E2E Publication 0')
        page.reload(wait_until='domcontentloaded')
        expect(page.locator('.publication-header h1')).to_have_text('E2E Publication 0')

        response = page.goto(live_site + '/publication?slug=missing-publication',
                             wait_until='domcontentloaded')
        assert response.status == 404
        expect(page.locator('text=Публикация не найдена')).to_be_visible()

        response = page.goto(live_site + '/project?id=e2e-project', wait_until='domcontentloaded')
        assert response.status == 200
        expect(page.locator('[data-visual-id="project.hero.title"]')).to_have_text('E2E Project Title')
        expect(page.locator('#project-readme h1')).to_have_count(1)
        page.goto(live_site + '/?spa=1', wait_until='domcontentloaded')
        assert page.evaluate("document.documentElement.dataset.spa") == '1'
    finally:
        context.close()


@pytest.mark.e2e
def test_spa_scroll_restoration_and_reduced_motion(live_site, browser):
    context = browser.new_context(viewport={'width': 900, 'height': 500})
    page = context.new_page()
    try:
        page.goto(live_site + '/', wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
        page.evaluate("window.scrollTo(0, 600)")
        assert page.evaluate("window.scrollY") > 0
        page.evaluate("document.querySelector('.navlinks a[data-nav=\"catalog\"]').click()")
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        page.wait_for_timeout(600)
        assert page.evaluate("window.scrollY") == 0
        page.go_back()
        expect(page).to_have_url(live_site + '/')
        expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
        page.wait_for_timeout(600)
        assert page.evaluate("window.scrollY") > 0
    finally:
        context.close()

    reduced_context = browser.new_context(
        viewport={'width': 900, 'height': 600}, reduced_motion='reduce'
    )
    reduced = reduced_context.new_page()
    try:
        reduced.goto(live_site + '/', wait_until='domcontentloaded')
        expect(reduced.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
        reduced.click('.navlinks a[data-nav="catalog"]')
        expect(reduced).to_have_url(live_site + '/projects')
        expect(reduced.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
    finally:
        reduced_context.close()


@pytest.mark.e2e
def test_header_has_no_site_name_but_footer_keeps_it(live_site, browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    try:
        paths = [
            '/', '/projects', '/publications', '/links',
            '/publication?slug=e2e-publication-0', '/project?id=e2e-project',
            '/en', '/en/projects', '/en/publications', '/en/links',
            '/en/publication?slug=e2e-publication-0', '/en/project?id=e2e-project',
        ]
        for path in paths:
            page.goto(live_site + path, wait_until='domcontentloaded')
            expect(page.locator('.brand img')).to_be_visible()
            assert page.evaluate("document.querySelector('.brand').textContent.trim()") == '', path
            assert page.evaluate("document.querySelectorAll('.brand img').length") == 1, path
            assert 'stakanyash' in page.locator('.footer-brand').inner_text(), path

        page.goto(live_site + '/', wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')
        page.click('.navlinks a[data-nav="catalog"]')
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        page.click('#lang')
        expect(page).to_have_url(live_site + '/en/projects')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        assert 'stakanyash' in page.locator('.footer-brand').inner_text()
        page.go_back()
        expect(page).to_have_url(live_site + '/projects')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        page.click('#theme')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        page.reload(wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        assert 'stakanyash' in page.locator('.footer-brand').inner_text()
    finally:
        context.close()

    mobile = browser.new_context(viewport={'width': 390, 'height': 844})
    page = mobile.new_page()
    try:
        page.goto(live_site + '/', wait_until='domcontentloaded')
        expect(page.locator('.brand img')).to_be_visible()
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        page.click('#menu')
        expect(page.locator('#mobile-nav.open')).to_have_count(1)
        page.click('#mobile-nav a[data-nav="catalog"]')
        expect(page).to_have_url(live_site + '/projects')
        assert page.evaluate("document.querySelector('.brand').textContent.trim()") == ''
        assert 'stakanyash' in page.locator('.footer-brand').inner_text()
    finally:
        mobile.close()


@pytest.mark.e2e
def test_visual_builder_publications_and_links(live_site, browser):
    context = browser.new_context(viewport={'width': 1600, 'height': 1000})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(f'console.{message.type}: {message.text}')
            if message.type == 'error' else None)
    page.on('dialog', lambda dialog: dialog.accept())
    try:
        page.goto(live_site + '/admin', wait_until='domcontentloaded')
        page.fill('#password', PASSWORD)
        page.click('#login-form button')
        expect(page.locator('#open-visual-builder')).to_be_visible()
        page.click('#open-visual-builder')
        expect(page.locator('#vb-overlay')).to_be_visible()
        page.wait_for_timeout(2000)
        frame = page.frame_locator('#vb-frame')
        expect(frame.locator('[data-visual-id="home.intro.title"]')).to_have_text('E2E Home')

        page.select_option('#vb-page', 'publications')
        expect(page.locator('.vb-tree-row[data-vb-id="publications.intro.title"]')).to_have_count(1)
        expect(page.locator('.vb-tree-row[data-vb-id^="publications.card."]').first).to_be_visible()
        expect(frame.locator('[data-visual-id="publications.intro.title"]')).to_have_text('E2E Publications')
        expect(frame.locator('.publication-card')).to_have_count(9)

        page.select_option('#vb-page', 'catalog')
        expect(page.locator('.vb-tree-row[data-vb-id="catalog.intro.title"]')).to_have_count(1)
        page.select_option('#vb-page', 'project')
        page.wait_for_timeout(1500)
        expect(page.locator('.vb-tree-row[data-vb-id="project.hero.title"]')).to_have_count(1)
        expect(frame.locator('[data-visual-id="project.hero.title"]')).to_have_text('E2E Project Title')

        page.select_option('#vb-page', 'links')
        expect(page.locator('.vb-tree-row[data-vb-id="links.intro.title"]')).to_have_count(1)
        page.locator('.vb-tree-row[data-vb-id="links.intro.title"] .vb-tree-label').click()
        expect(page.locator('#vb-inspector textarea[data-vb-content="text"]')).to_have_value('E2E Links')
        page.fill('#vb-inspector textarea[data-vb-content="text"]', 'E2E Builder Links')
        expect(frame.locator('[data-visual-id="links.intro.title"]')).to_have_text('E2E Builder Links')

        page.locator('.vb-tree-row[data-vb-id="site.footer.copy"] .vb-tree-label').click()
        expect(page.locator('#vb-inspector textarea[data-vb-content="text"]')).to_have_value('© 2026 stakanyash')
        page.fill('#vb-inspector textarea[data-vb-content="text"]', 'E2E Builder Footer')
        expect(frame.locator('.footer-copy')).to_have_text('E2E Builder Footer')

        page.click('#vb-add [data-vb-add="heading"]')
        expect(frame.locator('.cms-visual-heading')).to_have_count(1)
        page.click('#vb-save')
        expect(page.locator('#vb-status')).to_contain_text('Черновик сохранён')
        page.click('#vb-publish')
        expect(page.locator('#vb-status')).to_contain_text('Опубликовано')

        public = context.new_page()
        public.goto(live_site + '/links', wait_until='domcontentloaded')
        expect(public.locator('[data-visual-id="links.intro.title"]')).to_have_text('E2E Builder Links')
        expect(public.locator('.footer-copy')).to_have_text('E2E Builder Footer')
        expect(public.locator('.cms-visual-heading')).to_have_count(1)
        public.close()

        page.click('#vb-history')
        expect(page.locator('#vb-history-list .vb-history-row').first).to_be_visible()
        assert page.locator('#vb-history-list .vb-history-row').count() >= 2
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_release_management_cms_and_public_page(live_site, browser):
    api = ApiClient(live_site)
    api.login()

    def create_publication(slug, title, status='published'):
        api.call('/api/admin/publications', 'POST', {
            'slug': slug,
            'title_ru': title,
            'title_en': f'{title} EN',
            'summary_ru': 'Краткое описание',
            'summary_en': 'Summary',
            'content_ru': '# Публикация\n\nТекст публикации.',
            'content_en': '# Publication\n\nPublication text.',
            'category_slug': 'notes',
            'project_id': '',
            'cover': '',
            'status': status,
            'published_at': '2025-12-01T10:00:00+00:00' if status == 'published' else None,
            'tags': [],
        })

    def set_publication_status(slug, status):
        item = api.call(f'/api/admin/publications/{slug}')
        api.call(f'/api/admin/publications/{slug}', 'PUT', {
            'slug': item['slug'],
            'title_ru': item['title_ru'],
            'title_en': item['title_en'],
            'summary_ru': item['summary_ru'],
            'summary_en': item['summary_en'],
            'content_ru': item['content_ru'],
            'content_en': item['content_en'],
            'category_slug': item['category_slug'],
            'project_id': item.get('project_id', ''),
            'cover': item.get('cover', ''),
            'status': status,
            'published_at': item.get('published_at'),
            'tags': item.get('tags', []),
        })

    publication_slugs = [
        'e2e-release-changelog', 'e2e-release-second', 'e2e-release-draft',
    ]
    for slug in publication_slugs:
        try:
            api.call(f'/api/admin/publications/{slug}', 'DELETE')
        except Exception:
            pass
    try:
        api.call('/api/admin/projects/e2e-release-project', 'DELETE')
    except Exception:
        pass

    create_publication(
        'e2e-release-changelog', 'E2E Release Changelog', 'published'
    )
    create_publication('e2e-release-second', 'E2E Release Second', 'published')
    create_publication('e2e-release-draft', 'E2E Release Draft', 'draft')

    def release_item(version, *, date, publication_slug=''):
        item = {
            'version': version,
            'name': f'Build {version}',
            'file': f'/api/media/{version}.zip',
            'date': date,
        }
        if publication_slug:
            item['publication_slug'] = publication_slug
        return item

    project = project_payload(
        'e2e-release-project',
        title='E2E Release Management',
        downloads=[
            release_item('1.3.2', date='2024-01-01'),
            release_item('1.3.10', date='04.12.2024',
                         publication_slug='e2e-release-changelog'),
            release_item('1.3.9', date='2024-06-01',
                         publication_slug='e2e-release-draft'),
            release_item('2.0.0', date='2025-06-01'),
            release_item('1.10.0', date='2024-12-01'),
        ],
        release_sort='version',
    )
    api.call('/api/admin/projects', 'POST', project)

    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(f'console.{message.type}: {message.text}')
            if message.type == 'error' else None)
    page.on('dialog', lambda dialog: dialog.accept())
    public_page = None
    mobile_context = None
    mobile_admin_context = None
    try:
        def editor_versions():
            return page.locator(
                '#downloads-list [data-release-heading-version]'
            ).all_inner_texts()

        def wait_order(expected):
            page.wait_for_function(
                "expected => JSON.stringify([...document.querySelectorAll("
                "'#downloads-list [data-release-heading-version]')].map(el => el.textContent)) "
                '=== JSON.stringify(expected)',
                arg=expected,
            )

        page.goto(live_site + '/admin', wait_until='domcontentloaded')
        page.fill('#password', PASSWORD)
        page.click('#login-form button')
        edit_button = page.locator(
            '#project-list [data-edit="e2e-release-project"]'
        )
        expect(edit_button).to_be_visible()
        edit_button.click()

        blocks = page.locator('#downloads-list .release-block')
        expect(blocks).to_have_count(5)
        assert editor_versions() == ['2.0.0', '1.10.0', '1.3.10', '1.3.9', '1.3.2']
        assert page.input_value('#release-sort') == 'version'
        for index in range(5):
            expect(blocks.nth(index).locator('[data-release-body]')).to_be_hidden()

        # Date sorting and switching to manual order.
        page.select_option('#release-sort', 'date')
        wait_order(['2.0.0', '1.3.10', '1.10.0', '1.3.9', '1.3.2'])
        page.select_option('#release-sort', 'manual')
        wait_order(['1.3.2', '1.3.10', '1.3.9', '2.0.0', '1.10.0'])

        # Collapsible block keeps edited values and uses a native date picker.
        first = blocks.nth(4)
        expect(first.locator('[data-release-heading-version]')).to_have_text('1.10.0')
        first.locator('[data-release-toggle]').click()
        expect(first.locator('[data-release-body]')).to_be_visible()
        date_input = first.locator('input[data-field="date"]')
        assert date_input.get_attribute('type') == 'date'
        expect(date_input).to_have_value('2024-12-01')
        version_input = first.locator('input[data-field="version"]')
        version_input.fill('1.10.0-edit')
        expect(first.locator('[data-release-heading-version]')).to_have_text('1.10.0-edit')
        date_input.fill('2025-07-04')
        expect(first.locator('[data-release-heading-date]')).to_have_text('2025-07-04')
        first.locator('[data-release-toggle]').click()
        expect(first.locator('[data-release-body]')).to_be_hidden()
        first.locator('[data-release-toggle]').click()
        expect(version_input).to_have_value('1.10.0-edit')
        expect(date_input).to_have_value('2025-07-04')
        version_input.fill('1.10.0')
        date_input.fill('2024-12-01')

        # Legacy date storage remains readable via the picker.
        legacy = blocks.filter(has_text='1.3.10').first
        legacy.locator('[data-release-toggle]').click()
        expect(legacy.locator('input[data-field="date"]')).to_have_value('2024-12-04')
        expect(legacy.locator('.release-date-legacy')).to_contain_text('04.12.2024')
        legacy.locator('[data-release-toggle]').click()

        # Manual order: move the last release up one position and save.
        last = blocks.nth(4)
        expect(last.locator('[data-release-heading-version]')).to_have_text('1.10.0')
        last.locator('[data-release-move="up"]').click()
        wait_order(['1.3.2', '1.3.10', '1.3.9', '1.10.0', '2.0.0'])
        page.click('#editor-save')
        expect(page.locator('#editor')).to_be_hidden()

        # Reload: manual order is restored and existing releases stay collapsed.
        page.reload(wait_until='domcontentloaded')
        edit_button = page.locator(
            '#project-list [data-edit="e2e-release-project"]'
        )
        expect(edit_button).to_be_visible()
        edit_button.click()
        expect(blocks).to_have_count(5)
        assert page.input_value('#release-sort') == 'manual'
        wait_order(['1.3.2', '1.3.10', '1.3.9', '1.10.0', '2.0.0'])
        for index in range(5):
            expect(blocks.nth(index).locator('[data-release-body]')).to_be_hidden()

        # A new release is appended and expanded automatically.
        page.click('#add-download')
        expect(blocks).to_have_count(6)
        new_block = blocks.nth(5)
        expect(new_block.locator('[data-release-toggle]')).to_have_attribute(
            'aria-expanded', 'true'
        )
        expect(new_block.locator('[data-release-body]')).to_be_visible()
        new_block.locator('input[data-field="version"]').fill('3.0.0')
        new_block.locator('input[data-field="name"]').fill('Build 3.0.0')
        new_block.locator('input[data-field="file"]').fill('/api/media/3.0.0.zip')
        new_block.locator('input[data-field="date"]').fill('2025-08-01')
        publication_select = new_block.locator('select[data-field="publication_slug"]')
        second_option = publication_select.locator('option[value="e2e-release-second"]')
        expect(second_option).to_contain_text('E2E Release Second')
        expect(second_option).to_contain_text('e2e-release-second')
        publication_select.select_option('e2e-release-second')
        page.click('#editor-save')
        expect(page.locator('#editor')).to_be_hidden()

        # Public page: manual order, changelog links, RU and EN localization.
        public_page = context.new_page()
        public_page.goto(
            live_site + '/project?id=e2e-release-project',
            wait_until='domcontentloaded',
        )
        release_items = public_page.locator('.release-item')
        expect(release_items).to_have_count(6)
        assert public_page.locator('.release-version').all_inner_texts() == [
            '1.3.2', '1.3.10', '1.3.9', '1.10.0', '2.0.0', '3.0.0',
        ]

        def public_item(version):
            return release_items.filter(
                has=public_page.locator('.release-version', has_text=version)
            ).first

        changelog = public_item('1.3.10').locator('.release-changelog')
        expect(changelog).to_have_count(1)
        expect(changelog).to_contain_text('E2E Release Changelog')
        expect(changelog).to_have_attribute(
            'href', '/publication?slug=e2e-release-changelog'
        )
        expect(public_item('3.0.0').locator('.release-changelog')).to_have_count(1)
        # A draft publication is never exposed publicly.
        expect(public_item('1.3.9').locator('.release-changelog')).to_have_count(0)
        expect(public_item('1.3.2').locator('.release-changelog')).to_have_count(0)

        set_publication_status('e2e-release-second', 'draft')
        public_page.reload(wait_until='domcontentloaded')
        expect(release_items).to_have_count(6)
        expect(public_item('3.0.0').locator('.release-changelog')).to_have_count(0)
        set_publication_status('e2e-release-second', 'published')
        public_page.reload(wait_until='domcontentloaded')
        expect(public_item('3.0.0').locator('.release-changelog')).to_have_count(1)

        public_page.goto(
            live_site + '/en/project?id=e2e-release-project',
            wait_until='domcontentloaded',
        )
        expect(public_page.locator('.release-item')).to_have_count(6)
        english_link = public_page.locator('.release-item').filter(
            has=public_page.locator('.release-version', has_text='1.3.10')
        ).first.locator('.release-changelog')
        expect(english_link).to_contain_text('Read changelog')
        expect(english_link).to_have_attribute(
            'href', '/en/publication?slug=e2e-release-changelog'
        )

        # Mobile public and CMS layouts.
        mobile_context = browser.new_context(viewport={'width': 390, 'height': 844})
        mobile_page = mobile_context.new_page()
        mobile_page.goto(
            live_site + '/project?id=e2e-release-project',
            wait_until='domcontentloaded',
        )
        expect(mobile_page.locator('.release-item')).to_have_count(6)
        expect(mobile_page.locator('.release-changelog').first).to_be_visible()
        assert mobile_page.evaluate(
            'document.documentElement.scrollWidth <= window.innerWidth + 1'
        )

        mobile_admin_context = browser.new_context(viewport={'width': 390, 'height': 844})
        mobile_admin = mobile_admin_context.new_page()
        mobile_admin.on('dialog', lambda dialog: dialog.accept())
        mobile_admin.goto(live_site + '/admin', wait_until='domcontentloaded')
        mobile_admin.fill('#password', PASSWORD)
        mobile_admin.click('#login-form button')
        mobile_edit = mobile_admin.locator(
            '#project-list [data-edit="e2e-release-project"]'
        )
        expect(mobile_edit).to_be_visible()
        mobile_edit.click()
        mobile_blocks = mobile_admin.locator('#downloads-list .release-block')
        expect(mobile_blocks).to_have_count(6)
        expect(mobile_blocks.first.locator('[data-release-toggle]')).to_be_visible()
        assert mobile_admin.evaluate(
            "document.querySelector('.editor-dialog').scrollWidth <= "
            "document.querySelector('.editor-dialog').clientWidth + 1"
        )
        mobile_blocks.first.locator('[data-release-toggle]').click()
        expect(mobile_blocks.first.locator('[data-release-body]')).to_be_visible()
        expect(
            mobile_blocks.first.locator('input[data-field="date"]')
        ).to_be_visible()
        expect(
            mobile_blocks.first.locator('select[data-field="publication_slug"]')
        ).to_be_visible()

        # Deleting a release from the CMS keeps the rest intact.
        page.reload(wait_until='domcontentloaded')
        edit_button = page.locator(
            '#project-list [data-edit="e2e-release-project"]'
        )
        expect(edit_button).to_be_visible()
        edit_button.click()
        expect(blocks).to_have_count(6)
        restored = blocks.filter(has_text='3.0.0').first
        restored.locator('[data-release-toggle]').click()
        expect(
            restored.locator('select[data-field="publication_slug"]')
        ).to_have_value('e2e-release-second')
        expect(restored.locator('input[data-field="date"]')).to_have_value('2025-08-01')
        restored.locator('[data-release-toggle]').click()
        restored_legacy = blocks.filter(has_text='1.3.10').first
        restored_legacy.locator('[data-release-toggle]').click()
        expect(
            restored_legacy.locator('select[data-field="publication_slug"]')
        ).to_have_value('e2e-release-changelog')
        restored_legacy.locator('[data-release-toggle]').click()
        victim = blocks.filter(has_text='1.3.2').first
        victim.locator('[data-release-toggle]').click()
        victim.locator('[data-remove-download]').click()
        expect(blocks).to_have_count(5)
        page.click('#editor-save')
        expect(page.locator('#editor')).to_be_hidden()

        public_page.reload(wait_until='domcontentloaded')
        expect(public_page.locator('.release-item')).to_have_count(5)
        assert '1.3.2' not in public_page.locator('.release-version').all_inner_texts()

        stored = api.call('/api/admin/projects/e2e-release-project')
        stored_by_version = {item['version']: item for item in stored['downloads']}
        assert stored_by_version['1.3.10']['date'] == '04.12.2024'
        assert stored_by_version['1.3.10']['publication_slug'] == 'e2e-release-changelog'
        assert stored_by_version['3.0.0']['publication_slug'] == 'e2e-release-second'
        assert len(stored['downloads']) == 5
        assert errors == [], errors
    finally:
        if mobile_context is not None:
            mobile_context.close()
        if mobile_admin_context is not None:
            mobile_admin_context.close()
        if public_page is not None:
            public_page.close()
        context.close()
        try:
            api.call('/api/admin/projects/e2e-release-project', 'DELETE')
        except Exception:
            pass
        for slug in publication_slugs:
            try:
                api.call(f'/api/admin/publications/{slug}', 'DELETE')
            except Exception:
                pass


@pytest.mark.e2e
def test_routing_trailing_slashes_legacy_redirects_and_spa_not_found(live_site, browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(f'console.{message.type}: {message.text}')
            if message.type == 'error' else None)
    try:
        page.goto(live_site + '/projects/', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')

        page.reload(wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')

        page.goto(live_site + '/en/projects/', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/en/projects')
        expect(page.locator('html')).to_have_attribute('lang', 'en')
        expect(page.locator('.navlinks a[data-nav="catalog"]')).to_have_text('Projects')

        page.goto(live_site + '/en/publications/', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/en/publications')
        expect(page.locator('.publication-card')).to_have_count(9)

        # Legacy HTML redirects are handled by the server before the SPA loads.
        page.goto(live_site + '/publications.html', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/publications')
        expect(page.locator('.publication-card')).to_have_count(9)

        # The standalone tools page stays separate and renders the catalogue fallback.
        page.goto(live_site + '/tools', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/tools')
        expect(page.locator('main h1')).to_have_text('Проекты')
        assert page.evaluate("document.documentElement.dataset.spa") == '0'

        page.goto(live_site + '/projects/?spa=0', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/projects?spa=0')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        assert page.evaluate("document.documentElement.dataset.spa") == '0'

        page.evaluate("localStorage.removeItem('stakanyash-spa')")
        page.goto(live_site + '/projects', wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        page.evaluate(
            "() => { const link = document.createElement('a');"
            " link.id = 'spa-unknown-link'; link.href = '/spa-unknown-route';"
            " link.textContent = 'Unknown'; document.body.appendChild(link); }"
        )
        page.click('#spa-unknown-link')
        expect(page).to_have_url(live_site + '/spa-unknown-route')
        expect(page.locator('#spa-main h1')).to_have_text('404')
        expect(page.locator('#spa-main')).to_contain_text('Страница не найдена')
        assert page.evaluate("document.body.dataset.page") == 'notfound'
        assert page.evaluate("document.querySelector('#spa-main').classList.contains('spa-loading')") is False
        assert page.evaluate("document.body.dataset.navigating") is None
        assert page.evaluate("document.head.querySelector('link[rel=\"canonical\"]') === null")

        page.go_back()
        expect(page).to_have_url(live_site + '/projects')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        expect(page.locator('link[rel="canonical"]')).to_have_attribute(
            'href', 'https://stakanyash.ru/projects'
        )
        page.go_forward()
        expect(page).to_have_url(live_site + '/spa-unknown-route')
        expect(page.locator('#spa-main h1')).to_have_text('404')
        expect(page.locator('#spa-main')).to_contain_text('Страница не найдена')
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_gamedev_redirects_to_category_anchor(live_site, browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('console', lambda message: errors.append(f'console.{message.type}: {message.text}')
            if message.type == 'error' else None)
    try:
        page.goto(live_site + '/gamedev', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/projects#category-game')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        page.reload(wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/projects#category-game')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')

        page.goto(live_site + '/projects', wait_until='domcontentloaded')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')
        page.evaluate(
            "() => { const link = document.createElement('a');"
            " link.id = 'gamedev-link'; link.href = '/gamedev';"
            " link.textContent = 'Games'; document.body.appendChild(link); }"
        )
        page.click('#gamedev-link')
        expect(page).to_have_url(live_site + '/projects#category-game')
        expect(page.locator('[data-visual-id="catalog.intro.title"]')).to_have_text('E2E Catalog')

        page.goto(live_site + '/en/gamedev', wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/en/projects#category-game')
        expect(page.locator('html')).to_have_attribute('lang', 'en')
        page.reload(wait_until='domcontentloaded')
        expect(page).to_have_url(live_site + '/en/projects#category-game')
        expect(page.locator('html')).to_have_attribute('lang', 'en')
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_shared_ordering_utilities_preserve_release_and_project_order(live_site, browser):
    context = browser.new_context()
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(live_site + '/projects', wait_until='domcontentloaded')
        result = page.evaluate(
            """() => {
              const releases = [
                {version: '1.3.2', date: '2024-01-01', order: 3},
                {version: '1.3.10', date: '04.12.2024', order: 1},
                {version: '1.3.9', date: '2024-06-01', order: 2},
                {version: '2.0.0', date: '2025-06-01', order: 4},
                {version: '1.10.0', date: '2024-12-01', order: 0},
                {version: 'v1.3.11', date: '2025/01/15', order: 5},
                {version: '1.4.0-beta', date: '', order: 6},
                {version: 'Beta 2', date: 'not-a-date', order: 7},
                {version: 'Beta 10', date: '2024', order: 8},
                {version: '1.4.0', date: '31.12.2024', order: 9},
              ];
              const projects = [
                {id: 'c', category_rank: 20, rank: 1},
                {id: 'a', category_rank: 10, rank: 99},
                {id: 'b', category_rank: null, rank: 15},
                {id: 'd', category_rank: null, rank: 15},
                {id: 'e'},
              ];
              return {
                version: CmsUtils.sortReleasesForDisplay(releases, 'version').map(item => item.version),
                date: CmsUtils.sortReleasesForDisplay(releases, 'date').map(item => item.version),
                manual: CmsUtils.sortReleasesForDisplay(releases, 'manual').map(item => item.version),
                projects: projects.sort(CmsUtils.compareProjects).map(item => item.id),
              };
            }"""
        )
        assert result['version'] == [
            '2.0.0', '1.10.0', '1.4.0', '1.4.0-beta', 'v1.3.11',
            '1.3.10', '1.3.9', '1.3.2', 'Beta 10', 'Beta 2',
        ]
        assert result['date'] == [
            '2.0.0', 'v1.3.11', '1.4.0', '1.3.10', '1.10.0',
            '1.3.9', '1.3.2', 'Beta 10', '1.4.0-beta', 'Beta 2',
        ]
        assert result['manual'] == [
            '1.10.0', '1.3.10', '1.3.9', '1.3.2', '2.0.0',
            'v1.3.11', '1.4.0-beta', 'Beta 2', 'Beta 10', '1.4.0',
        ]
        assert result['projects'] == ['a', 'b', 'd', 'c', 'e']
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_project_editor_preserves_hidden_and_legacy_data(live_site, browser):
    api = ApiClient(live_site)
    api.login()
    project_id = 'e2e-preserve-data'
    try:
        api.call(f'/api/admin/projects/{project_id}', 'DELETE')
    except Exception:
        pass

    ru_content = {
        'type': 'Preserve type',
        'short': 'RU preservation short',
        'body': 'RU preservation body',
        'facts': [['Платформа', 'Windows']],
    }
    en_content = {
        'type': 'Preserve type',
        'short': 'EN preservation short',
        'body': 'EN preservation body',
        'facts': [['Platform', 'Windows']],
    }
    readme = {
        'markdown': '# Shared README',
        'markdown_ru': '# RU README',
        'markdown_en': '# EN README',
        'source': 'synced',
        'status': 'synced',
        'synced_at': '2025-01-01T00:00:00+00:00',
    }
    payload = project_payload(
        project_id,
        title='E2E Preserve Data',
        status='legacy-status',
        description='Legacy RU description',
        description_en='Legacy EN description',
        short_description='Legacy RU short',
        short_description_en='Legacy EN short',
        release='1.2.3',
        custom_legacy_top='keep-top-level',
        contributors=[{'name': 'Legacy Contributor', 'role': 'Legacy role'}],
        participants=[{
            'name': 'Existing Participant',
            'contribution': 'Existing contribution',
            'contribution_en': 'Existing contribution EN',
        }],
        gallery=['/assets/brand-mark.png'],
        ru=ru_content,
        en=en_content,
        readme=readme,
        downloads=[
            {
                'version': '1.0.0',
                'name': 'Build 1',
                'file': '/api/media/preserve-1.zip',
                'url': 'https://example.invalid/preserve-1.zip',
                'description': 'Legacy release description 1',
                'notes': 'Legacy release notes 1',
                'date': '2024-01-01',
                'platform': 'Windows',
                'size': '1 MB',
            },
            {
                'version': '2.0.0',
                'name': 'Build 2',
                'file': '/api/media/preserve-2.zip',
                'url': 'https://example.invalid/preserve-2.zip',
                'description': 'Legacy release description 2',
                'notes': 'Legacy release notes 2',
                'date': '2025-01-01',
                'platform': 'Linux',
                'size': '2 MB',
            },
        ],
    )
    api.call('/api/admin/projects', 'POST', payload)

    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    page = context.new_page()
    page.on('dialog', lambda dialog: dialog.accept())
    try:
        page.goto(live_site + '/admin', wait_until='domcontentloaded')
        page.fill('#password', PASSWORD)
        page.click('#login-form button')
        edit_button = page.locator(
            f'#project-list [data-edit="{project_id}"]'
        )
        expect(edit_button).to_be_visible()
        edit_button.click()

        blocks = page.locator('#downloads-list .release-block')
        expect(blocks).to_have_count(2)
        page.select_option('#release-sort', 'date')
        expect(blocks).to_have_count(2)
        page.select_option('#release-sort', 'version')
        expect(blocks).to_have_count(2)

        first_release = blocks.filter(has_text='1.0.0').first
        first_release.locator('[data-release-toggle]').click()
        expect(first_release.locator('[data-release-body]')).to_be_visible()
        first_release.locator('input[data-field="name"]').fill('Build 1 edited')
        page.fill('#title', 'E2E Preserve Data Edited')
        page.click('#editor-save')
        expect(page.locator('#editor')).to_be_hidden()

        stored = api.call(f'/api/admin/projects/{project_id}')
        assert stored['title'] == 'E2E Preserve Data Edited'
        assert stored['status'] == 'legacy-status'
        assert stored['description'] == 'Legacy RU description'
        assert stored['description_en'] == 'Legacy EN description'
        assert stored['short_description'] == 'Legacy RU short'
        assert stored['short_description_en'] == 'Legacy EN short'
        assert stored['release'] == '1.2.3'
        assert stored['custom_legacy_top'] == 'keep-top-level'
        assert stored['contributors'] == [{'name': 'Legacy Contributor', 'role': 'Legacy role'}]
        assert stored['participants'] == [{
            'name': 'Existing Participant',
            'contribution': 'Existing contribution',
            'contribution_en': 'Existing contribution EN',
        }]
        assert stored['gallery'] == ['/assets/brand-mark.png']
        assert stored['ru'] == ru_content
        assert stored['en'] == en_content
        assert stored['readme']['markdown'] == '# Shared README'
        assert stored['readme']['markdown_ru'] == '# RU README'
        assert stored['readme']['markdown_en'] == '# EN README'
        assert stored['readme']['source'] == 'synced'
        assert stored['readme']['status'] == 'synced'
        releases = {item['version']: item for item in stored['downloads']}
        assert releases['1.0.0']['name'] == 'Build 1 edited'
        assert releases['1.0.0']['url'] == 'https://example.invalid/preserve-1.zip'
        assert releases['1.0.0']['description'] == 'Legacy release description 1'
        assert releases['1.0.0']['notes'] == 'Legacy release notes 1'
        assert releases['2.0.0']['url'] == 'https://example.invalid/preserve-2.zip'
        assert releases['2.0.0']['description'] == 'Legacy release description 2'
        assert releases['2.0.0']['notes'] == 'Legacy release notes 2'

        edit_button.click()
        expect(blocks).to_have_count(2)
        second_release = blocks.filter(has_text='2.0.0').first
        second_release.locator('[data-release-toggle]').click()
        second_release.locator('[data-remove-download]').click()
        expect(blocks).to_have_count(1)
        page.click('#editor-save')
        expect(page.locator('#editor')).to_be_hidden()

        stored = api.call(f'/api/admin/projects/{project_id}')
        assert [item['version'] for item in stored['downloads']] == ['1.0.0']
        assert stored['downloads'][0]['url'] == 'https://example.invalid/preserve-1.zip'
        assert stored['downloads'][0]['description'] == 'Legacy release description 1'
        assert stored['downloads'][0]['notes'] == 'Legacy release notes 1'
    finally:
        context.close()
        try:
            api.call(f'/api/admin/projects/{project_id}', 'DELETE')
        except Exception:
            pass
