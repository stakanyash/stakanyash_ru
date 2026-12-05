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

from conftest import TEST_PASSWORD  # noqa: E402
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
