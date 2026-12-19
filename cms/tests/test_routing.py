import re
from pathlib import Path

import pytest

from conftest import auth_headers

CMS_ROOT = Path(__file__).resolve().parents[1]
CADDY_SNIPPET = CMS_ROOT / 'Caddyfile.snippet'
DEPLOYMENT = CMS_ROOT / 'DEPLOYMENT.md'


def _create_publication(client, csrf, slug='routing-publication'):
    response = client.post(
        '/api/admin/publications',
        json={
            'slug': slug,
            'title_ru': 'Публикация для маршрутизации',
            'title_en': 'Routing publication',
            'summary_ru': 'Краткое описание',
            'summary_en': 'Short summary',
            'content_ru': '# Заголовок\n\nТекст публикации.',
            'content_en': '# Heading\n\nPublication text.',
            'category_slug': 'notes',
            'project_id': '',
            'cover': '',
            'status': 'published',
            'published_at': '2026-12-01T10:00:00+00:00',
            'tags': [],
        },
        headers=auth_headers(csrf),
    )
    assert response.status_code == 200, response.text
    return slug


@pytest.fixture
def routing_publication(client, admin):
    return _create_publication(client, admin)


@pytest.mark.parametrize('path', [
    '/', '/en', '/en/', '/projects', '/links', '/publications',
    '/en/projects', '/en/links', '/en/publications', '/project',
    '/en/project', '/tools',
])
def test_main_public_routes_are_served(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 200, (path, response.status_code, response.text[:200])


def test_public_detail_routes_are_served(client, create_project, routing_publication):
    create_project('routing-project')
    for path in (
        '/project?id=routing-project',
        '/en/project?id=routing-project',
        '/publication?slug=routing-publication',
        '/en/publication?slug=routing-publication',
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 200, (path, response.status_code, response.text[:200])


@pytest.mark.parametrize('path', [
    '/does-not-exist', '/en/does-not-exist', '/projects/unknown-page',
    '/api/does-not-exist',
])
def test_unknown_routes_return_404(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 404, (path, response.status_code)


@pytest.mark.parametrize('path,target', [
    ('/index.html', '/'),
    ('/projects.html', '/projects'),
    ('/links.html', '/links'),
    ('/project.html?id=routing-project', '/project?id=routing-project'),
    ('/publications.html', '/publications'),
    ('/publication.html', '/publication'),
    ('/publication.html?slug=routing-publication',
     '/publication?slug=routing-publication'),
    ('/gamedev.html', '/gamedev'),
    ('/admin.html', '/admin'),
    ('/tools.html', '/tools'),
    ('/en/index.html', '/en'),
    ('/en/projects.html', '/en/projects'),
    ('/en/links.html', '/en/links'),
    ('/en/project.html?id=routing-project', '/en/project?id=routing-project'),
    ('/en/publications.html', '/en/publications'),
    ('/en/publication.html', '/en/publication'),
    ('/en/publication.html?slug=routing-publication',
     '/en/publication?slug=routing-publication'),
    ('/en/gamedev.html', '/en/gamedev'),
])
def test_legacy_html_redirects(client, path, target):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 301, (path, response.status_code, response.text[:200])
    assert response.headers['location'] == target


def test_legacy_redirects_do_not_loop(client, create_project, routing_publication):
    create_project('routing-project')
    paths = [
        '/index.html', '/projects.html', '/links.html',
        '/project.html?id=routing-project', '/publications.html',
        '/publication.html?slug=routing-publication', '/gamedev.html',
        '/admin.html', '/tools.html', '/en/index.html',
        '/en/projects.html', '/en/links.html',
        '/en/project.html?id=routing-project', '/en/publications.html',
        '/en/publication.html?slug=routing-publication', '/en/gamedev.html',
    ]
    for path in paths:
        response = client.get(path, follow_redirects=True)
        assert response.status_code == 200, (path, response.status_code)


@pytest.mark.parametrize('path,target', [
    ('/projects/', '/projects'),
    ('/links/', '/links'),
    ('/publications/', '/publications'),
    ('/publication/', '/publication'),
    ('/project/', '/project'),
    ('/en/projects/', '/en/projects'),
    ('/en/links/', '/en/links'),
    ('/en/publications/', '/en/publications'),
    ('/en/publication/', '/en/publication'),
    ('/en/project/', '/en/project'),
    ('/tools/', '/tools'),
    ('/project/?id=routing-project', '/project?id=routing-project'),
    ('/publication/?slug=routing-publication',
     '/publication?slug=routing-publication'),
])
def test_trailing_slash_redirects(client, path, target):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 301, (path, response.status_code, response.text[:200])
    assert response.headers['location'] == target


def test_trailing_slash_redirects_do_not_loop(client, create_project, routing_publication):
    create_project('routing-project')
    for path in (
        '/projects/', '/links/', '/publications/', '/publication/',
        '/project/', '/en/projects/', '/en/links/', '/en/publications/',
        '/en/publication/', '/en/project/', '/tools/',
        '/project/?id=routing-project',
        '/publication/?slug=routing-publication',
    ):
        response = client.get(path, follow_redirects=True)
        assert response.status_code in (200, 404), (path, response.status_code)


def test_gamedev_routes_redirect_to_category_anchor(client):
    for path, target in (
        ('/gamedev', '/projects#category-game'),
        ('/en/gamedev', '/en/projects#category-game'),
    ):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 301
        assert response.headers['location'] == target
        followed = client.get(path, follow_redirects=True)
        assert followed.status_code == 200


def test_tools_remains_a_separate_static_page(client):
    response = client.get('/tools', follow_redirects=False)
    assert response.status_code == 200
    assert 'data-page="tools"' in response.text
    response = client.get('/tools.html', follow_redirects=False)
    assert response.status_code == 301
    assert response.headers['location'] == '/tools'


def _caddy_regex(name):
    text = CADDY_SNIPPET.read_text(encoding='utf-8')
    match = re.search(
        rf'^\s*@{re.escape(name)}\s+path_regexp\s+\S+\s+(\S+)\s*$',
        text,
        re.M,
    )
    assert match, f'Caddy matcher @{name} not found'
    return match.group(1)


def test_caddy_legacy_matchers_cover_all_old_html_routes():
    legacy_ru = _caddy_regex('legacy_ru')
    legacy_en = _caddy_regex('legacy_en')
    for path, group in (
        ('/projects.html', 'projects'),
        ('/links.html', 'links'),
        ('/project.html', 'project'),
        ('/publications.html', 'publications'),
        ('/publication.html', 'publication'),
        ('/gamedev.html', 'gamedev'),
        ('/admin.html', 'admin'),
        ('/tools.html', 'tools'),
    ):
        match = re.match(legacy_ru, path)
        assert match and match.group(1) == group, path
        target = f'/{match.group(1)}'
        assert target != path
        assert not re.match(legacy_ru, target)
    for path, group in (
        ('/en/projects.html', 'projects'),
        ('/en/links.html', 'links'),
        ('/en/project.html', 'project'),
        ('/en/publications.html', 'publications'),
        ('/en/publication.html', 'publication'),
        ('/en/gamedev.html', 'gamedev'),
    ):
        match = re.match(legacy_en, path)
        assert match and match.group(1) == group, path
        target = f'/en/{match.group(1)}'
        assert target != path
        assert not re.match(legacy_en, target)


def test_caddy_trailing_slash_matcher_uses_canonical_targets():
    pattern = _caddy_regex('trailing_slash')
    for path, target in (
        ('/projects/', '/projects'),
        ('/links/', '/links'),
        ('/publications/', '/publications'),
        ('/publication/', '/publication'),
        ('/project/', '/project'),
        ('/en/projects/', '/en/projects'),
        ('/en/links/', '/en/links'),
        ('/en/publications/', '/en/publications'),
        ('/en/publication/', '/en/publication'),
        ('/en/project/', '/en/project'),
    ):
        match = re.match(pattern, path)
        assert match, path
        target_from_groups = f'{match.group(1) or ""}{match.group(2)}'
        assert target_from_groups == target
        assert not re.match(pattern, target)


def test_caddy_cms_matcher_matches_pages_and_excludes_static_paths():
    pattern = _caddy_regex('cms')
    for path in (
        '/', '/en', '/en/', '/projects', '/projects/', '/links',
        '/publications', '/publication', '/publication/', '/project',
        '/en/projects', '/en/publications', '/en/publication',
        '/en/project', '/gamedev', '/gamedev/', '/admin',
        '/admin/publications', '/api/projects', '/api/admin/session',
        '/sitemap.xml',
    ):
        assert re.match(pattern, path), path
    for path in (
        '/styles/main.css', '/scripts/app.js', '/assets/favicon.ico',
        '/robots.txt', '/tools', '/tools/', '/tools.html', '/favicon.ico',
        '/health', '/projects.html', '/publications.html',
    ):
        assert not re.match(pattern, path), path


def test_caddy_snippet_and_deployment_document_match():
    snippet = CADDY_SNIPPET.read_text(encoding='utf-8')
    docs = DEPLOYMENT.read_text(encoding='utf-8')
    assert snippet.count('{') == snippet.count('}')
    assert 'handle @cms' in snippet
    assert 'reverse_proxy cms:8000' in snippet
    assert 'file_server' in snippet
    assert 'redir @legacy_ru /{re.legacy_ru.1}{?query} 301' in snippet
    assert 'redir @legacy_en /en/{re.legacy_en.1}{?query} 301' in snippet
    assert '@gamedev path /gamedev' in snippet
    assert 'redir @gamedev /projects#category-game 301' in snippet
    assert '@en_gamedev path /en/gamedev' in snippet
    assert 'redir @en_gamedev /en/projects#category-game 301' in snippet
    assert '@tools_trailing_slash path /tools/' in snippet
    assert 'redir @tools_trailing_slash /tools 301' in snippet
    assert '@tools path /tools' in snippet
    assert 'rewrite @tools /tools.html' in snippet
    assert '@tools path /tools' in docs
    assert 'rewrite @tools /tools.html' in docs
    assert '@gamedev path /gamedev' in docs
    assert 'redir @gamedev /projects#category-game 301' in docs
    assert 'redir @en_gamedev /en/projects#category-game 301' in docs
    for matcher in ('legacy_ru', 'legacy_en', 'trailing_slash', 'cms'):
        assert _caddy_regex(matcher) in docs, matcher
