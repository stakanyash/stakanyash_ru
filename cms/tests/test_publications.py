import json

import pytest

from conftest import auth_headers, login, project_payload
from app import main as cms


def publication_payload(**overrides):
    payload = {
        'slug': 'test-publication',
        'title_ru': 'Тестовая публикация',
        'title_en': 'Test publication',
        'summary_ru': 'Краткое описание',
        'summary_en': 'Short summary',
        'content_ru': '# Заголовок\n\nТекст **публикации**.',
        'content_en': '# Heading\n\nPublication **text**.',
        'category_slug': 'notes',
        'project_id': '',
        'cover': '',
        'status': 'draft',
        'published_at': '2026-11-29T10:00:00+00:00',
        'tags': [],
    }
    payload.update(overrides)
    return payload


def create_publication(client, csrf, **overrides):
    response = client.post(
        '/api/admin/publications',
        json=publication_payload(**overrides),
        headers=auth_headers(csrf),
    )
    assert response.status_code == 200, response.text
    return response.json()


def create_tag(client, csrf, name_ru, name_en=''):
    response = client.post(
        '/api/admin/publication-tags',
        json={'name_ru': name_ru, 'name_en': name_en or name_ru},
        headers=auth_headers(csrf),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_hero_caption_stays_light_in_light_theme(client):
    css = client.get('/styles/main.css').text
    assert '.hero-project .hero-caption strong' in css
    assert 'color:#fff' in css
    assert 'body.light .hero-project .hero-caption strong' in css
    assert '.hero-project:after' in css
    assert 'rgba(10,14,15,.9)' in css


def test_publication_admin_api_requires_auth_and_csrf(client, admin):
    client.cookies.clear()
    assert client.get('/api/admin/publications').status_code == 401
    csrf = login(client)
    assert client.post(
        '/api/admin/publications', json=publication_payload()
    ).status_code == 403
    assert client.post(
        '/api/admin/publications',
        json=publication_payload(),
        headers={**auth_headers(csrf), 'Origin': 'https://evil.example'},
    ).status_code == 403


def test_default_publication_categories_exist(client):
    response = client.get('/api/publication-categories?lang=ru')
    assert response.status_code == 200
    slugs = {item['slug'] for item in response.json()['items']}
    assert {'development', 'update', 'notes', 'misc'}.issubset(slugs)
    english = client.get('/api/publication-categories?lang=en').json()['items']
    assert next(item for item in english if item['slug'] == 'update')['name'] == 'Update'


def test_draft_is_private_and_publication_can_be_published(client, admin):
    created = create_publication(client, admin)
    assert created['status'] == 'draft'
    assert client.get('/api/publications').json()['total'] == 0
    assert client.get('/api/publications/test-publication').status_code == 404

    payload = publication_payload(status='published')
    response = client.put(
        '/api/admin/publications/test-publication',
        json=payload,
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'published'

    listing = client.get('/api/publications?lang=ru').json()
    assert listing['total'] == 1
    detail = client.get('/api/publications/test-publication?lang=ru')
    assert detail.status_code == 200
    body = detail.json()
    assert body['title'] == 'Тестовая публикация'
    assert '<h1>Заголовок</h1>' in body['content_html']
    assert '<strong>публикации</strong>' in body['content_html']
    assert body['canonical_path'] == '/publication?slug=test-publication'


def test_markdown_is_sanitized_and_strikethrough_works(client, admin):
    content = (
        '# Heading\n\n**bold** *italic* ~~deleted~~\n\n'
        '- one\n- two\n\n> quote\n\n---\n\n'
        '<script>alert(1)</script><img src="/x" onerror="alert(2)">\n\n'
        '[bad](javascript:alert(1))'
    )
    create_publication(client, admin, content_ru=content, status='published')
    body = client.get('/api/publications/test-publication?lang=ru').json()
    html = body['content_html']
    assert '<h1>Heading</h1>' in html
    assert '<strong>bold</strong>' in html and '<em>italic</em>' in html
    assert '<del>deleted</del>' in html
    assert '<ul>' in html and '<blockquote>' in html and '<hr' in html
    assert '<script' not in html.lower()
    assert 'onerror' not in html.lower()
    assert 'javascript:' not in html.lower()


def test_english_falls_back_to_russian_when_empty(client, admin):
    create_publication(
        client, admin, title_en='', summary_en='', content_en='', status='published'
    )
    body = client.get('/api/publications/test-publication?lang=en').json()
    assert body['title'] == 'Тестовая публикация'
    assert 'Заголовок' in body['content_html']
    assert body['summary'] == 'Краткое описание'


def test_categories_can_be_created_renamed_and_deleted_with_reassignment(client, admin):
    response = client.post(
        '/api/admin/publication-categories',
        json={'name_ru': 'Разработка 2', 'name_en': 'Development 2'},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    slug = response.json()['slug']
    updated = client.put(
        f'/api/admin/publication-categories/{slug}',
        json={'name_ru': 'Разработка 3', 'name_en': 'Development 3', 'sort_order': 5},
        headers=auth_headers(admin),
    )
    assert updated.status_code == 200
    assert updated.json()['name_ru'] == 'Разработка 3'

    create_publication(client, admin, slug='category-project', category_slug=slug, status='published')
    deleted = client.delete(
        f'/api/admin/publication-categories/{slug}', headers=auth_headers(admin)
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()['reassigned'] == 1
    detail = client.get('/api/publications/category-project?lang=ru').json()
    assert detail['category']['slug'] == 'misc'

    protected = client.delete(
        '/api/admin/publication-categories/update', headers=auth_headers(admin)
    )
    assert protected.status_code == 409


def test_tags_are_deduplicated_and_deleted_links_are_removed(client, admin):
    tag = create_tag(client, admin, 'Dev Notes')
    assert tag['slug'] == 'dev-notes'
    duplicate = client.post(
        '/api/admin/publication-tags',
        json={'name_ru': '  dev   NOTES ', 'name_en': 'DEV NOTES'},
        headers=auth_headers(admin),
    )
    assert duplicate.status_code == 409

    second = create_tag(client, admin, 'Release')
    rename = client.put(
        f"/api/admin/publication-tags/{second['slug']}",
        json={'name_ru': 'Dev Notes', 'name_en': 'Dev Notes'},
        headers=auth_headers(admin),
    )
    assert rename.status_code == 409

    create_publication(
        client, admin, slug='tagged-publication', status='published', tags=[tag['slug']]
    )
    detail = client.get('/api/publications/tagged-publication?lang=ru').json()
    assert detail['tags'][0]['slug'] == tag['slug']

    deleted = client.delete(
        f"/api/admin/publication-tags/{tag['slug']}", headers=auth_headers(admin)
    )
    assert deleted.status_code == 200
    assert deleted.json()['removed_from'] == 1
    after = client.get('/api/publications/tagged-publication?lang=ru').json()
    assert after['tags'] == []


def test_update_category_requires_project_only_for_publication(client, admin):
    draft = create_publication(
        client, admin, category_slug='update', status='draft', project_id=''
    )
    assert draft['status'] == 'draft'
    publish_without_project = client.put(
        '/api/admin/publications/test-publication',
        json=publication_payload(category_slug='update', status='published', project_id=''),
        headers=auth_headers(admin),
    )
    assert publish_without_project.status_code == 400

    project = project_payload('linked-project')
    assert client.post(
        '/api/admin/projects', json=project, headers=auth_headers(admin)
    ).status_code == 200
    published = client.put(
        '/api/admin/publications/test-publication',
        json=publication_payload(
            category_slug='update', status='published', project_id='linked-project'
        ),
        headers=auth_headers(admin),
    )
    assert published.status_code == 200, published.text
    detail = client.get('/api/publications/test-publication?lang=ru').json()
    assert detail['is_update'] is True
    assert detail['project']['id'] == 'linked-project'
    assert detail['project']['title'] == 'Demo project'


@pytest.mark.parametrize('category', ['notes', 'development', 'misc'])
def test_project_button_metadata_is_only_for_update_category(client, admin, category):
    project = project_payload('project-button-project')
    assert client.post('/api/admin/projects', json=project, headers=auth_headers(admin)).status_code == 200
    create_publication(
        client, admin, category_slug=category, project_id='project-button-project',
        status='published',
    )
    detail = client.get('/api/publications/test-publication?lang=ru').json()
    assert detail['is_update'] is False
    assert detail['project']['id'] == 'project-button-project'


def test_publication_list_filters_and_pagination(client, admin):
    tag = create_tag(client, admin, 'Pagination')
    for index in range(12):
        create_publication(
            client, admin,
            slug=f'publication-{index}',
            title_ru=f'Публикация {index}',
            category_slug='notes' if index % 2 else 'development',
            tags=[tag['slug']] if index < 3 else [],
            status='published',
            published_at=f'2026-11-{index + 1:02d}T10:00:00+00:00',
        )
    first = client.get('/api/publications?page=1').json()
    assert first['total'] == 12
    assert first['pages'] == 2
    assert len(first['items']) == 9
    second = client.get('/api/publications?page=2').json()
    assert len(second['items']) == 3
    assert second['items'][0]['slug'] == 'publication-2'

    filtered = client.get('/api/publications?category=notes').json()
    assert filtered['total'] == 6
    assert all(item['category']['slug'] == 'notes' for item in filtered['items'])

    tagged = client.get(f'/api/publications?tag={tag["slug"]}').json()
    assert tagged['total'] == 3
    assert all(
        any(item_tag['slug'] == tag['slug'] for item_tag in item['tags'])
        for item in tagged['items']
    )


def test_slug_can_be_generated_and_changed(client, admin):
    response = client.post(
        '/api/admin/publications',
        json=publication_payload(slug='', title_ru='Привет мир', title_en='Hello world'),
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    slug = response.json()['slug']
    assert slug == 'privet-mir'
    changed = client.put(
        f'/api/admin/publications/{slug}',
        json=publication_payload(slug='custom-slug'),
        headers=auth_headers(admin),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()['slug'] == 'custom-slug'
    assert client.get(f'/api/admin/publications/{slug}').status_code == 404


def test_publication_delete_removes_public_record(client, admin):
    create_publication(client, admin, status='published')
    assert client.delete(
        '/api/admin/publications/test-publication', headers=auth_headers(admin)
    ).status_code == 200
    assert client.get('/api/publications/test-publication').status_code == 404


def test_publication_preview_renders_unsaved_markdown(client, admin):
    payload = publication_payload(
        title_ru='Черновик публикации',
        content_ru='**Жирный** текст\n\n<script>alert(1)</script>',
        status='draft',
    )
    response = client.post(
        '/admin/publication-preview',
        data={'csrf': admin, 'publication': json.dumps(payload), 'lang': 'ru'},
    )
    assert response.status_code == 200, response.text
    assert '__CMS_PREVIEW_PUBLICATION__' in response.text
    assert 'Черновик публикации' in response.text
    assert '<script>alert(1)</script>' not in response.text


def test_publication_pages_and_static_assets(client, admin):
    create_publication(client, admin, status='published')
    russian = client.get('/publication?slug=test-publication')
    assert russian.status_code == 200
    assert 'Тестовая публикация - stakanyash' in russian.text
    assert 'https://stakanyash.ru/publication?slug=test-publication' in russian.text
    english = client.get('/en/publication?slug=test-publication')
    assert english.status_code == 200
    assert 'Test publication - stakanyash' in english.text
    assert 'https://stakanyash.ru/en/publication?slug=test-publication' in english.text
    assert client.get('/publication?slug=missing').status_code == 404
    for path in ('/', '/publications', '/en/publications'):
        response = client.get(path)
        assert response.status_code == 200
        assert b'publications1' in response.content
    assert client.get('/publications.html', follow_redirects=False).status_code == 301
    runtime = client.get('/scripts/app.js').text
    assert '/api/publications' in runtime
    assert 'Публикации' in runtime
    assert client.get('/admin/publications').status_code == 200
    assert client.get('/admin/publications.js').status_code == 200
    assert client.get('/admin/publications.css').status_code == 200
    admin_js = client.get('/admin/publications.js').text
    assert '/api/admin/backup' not in admin_js
    assert 'localStorage' not in admin_js


def test_publication_operations_do_not_trigger_backup(client, admin, monkeypatch):
    def forbidden_backup(*args, **kwargs):
        raise AssertionError('publications must not trigger CMS backup')

    monkeypatch.setattr(cms, 'create_automatic_backup', forbidden_backup)
    monkeypatch.setattr(cms, '_build_backup_archive', forbidden_backup)
    backups_before = set(cms.BACKUP_DIR.glob('*.zip')) if cms.BACKUP_DIR.exists() else set()

    created = create_publication(client, admin, title_ru='Без backup')
    slug = created['slug']
    assert client.get(
        f'/api/admin/publications/{slug}', headers=auth_headers(admin)
    ).status_code == 200
    assert client.put(
        f'/api/admin/publications/{slug}',
        json=publication_payload(slug=slug, title_ru='Без backup 2'),
        headers=auth_headers(admin),
    ).status_code == 200
    assert client.post(
        '/admin/publication-preview',
        data={'csrf': admin, 'publication': json.dumps(publication_payload()), 'lang': 'ru'},
    ).status_code == 200
    assert client.delete(
        f'/api/admin/publications/{slug}', headers=auth_headers(admin)
    ).status_code == 200
    backups_after = set(cms.BACKUP_DIR.glob('*.zip')) if cms.BACKUP_DIR.exists() else set()
    assert backups_after == backups_before

def test_multiple_tags_and_tag_filtering(client, admin):
    first = create_tag(client, admin, 'Первый тег')
    second = create_tag(client, admin, 'Второй тег')
    create_publication(
        client, admin, slug='two-tags', status='published',
        tags=[first['slug'], second['slug']],
    )
    detail = client.get('/api/publications/two-tags?lang=ru').json()
    assert {tag['slug'] for tag in detail['tags']} == {first['slug'], second['slug']}
    for tag in (first, second):
        listing = client.get(f'/api/publications?tag={tag["slug"]}').json()
        assert listing['total'] == 1
        assert listing['items'][0]['slug'] == 'two-tags'


def test_cover_is_stored_and_returned(client, admin):
    create_publication(
        client, admin, slug='covering', status='published',
        cover='/api/media/cover.png',
    )
    detail = client.get('/api/publications/covering?lang=ru').json()
    assert detail['cover'] == '/api/media/cover.png'
    invalid = client.post(
        '/api/admin/publications',
        json=publication_payload(slug='bad-cover', cover='javascript:alert(1)'),
        headers=auth_headers(admin),
    )
    assert invalid.status_code == 400


def test_admin_publication_filters_and_search(client, admin):
    create_publication(client, admin, slug='draft-one', title_ru='Черновик один', status='draft')
    create_publication(
        client, admin, slug='published-one', title_ru='Опубликованная', status='published'
    )
    drafts = client.get(
        '/api/admin/publications?status=draft', headers=auth_headers(admin)
    ).json()
    assert [item['slug'] for item in drafts['items']] == ['draft-one']
    search = client.get(
        '/api/admin/publications?q=Опубликованная', headers=auth_headers(admin)
    ).json()
    assert [item['slug'] for item in search['items']] == ['published-one']


def test_deleted_project_is_reported_as_missing_not_as_error(client, admin):
    project = project_payload('deleted-project')
    assert client.post('/api/admin/projects', json=project, headers=auth_headers(admin)).status_code == 200
    create_publication(
        client, admin, slug='orphan-publication', status='published',
        project_id='deleted-project',
    )
    assert client.delete(
        '/api/admin/projects/deleted-project', headers=auth_headers(admin)
    ).status_code == 200
    public = client.get('/api/publications/orphan-publication?lang=ru')
    assert public.status_code == 200
    assert public.json()['project'] is None
    admin_list = client.get('/api/admin/publications', headers=auth_headers(admin))
    assert admin_list.status_code == 200
    assert admin_list.json()['items'][0]['project_id'] == 'deleted-project'


def test_update_project_button_markup_is_frontend_conditional(client, admin):
    app = client.get('/scripts/app.js').text
    assert 'Перейти к проекту' in app
    assert 'item.is_update' in app
    css = client.get('/styles/main.css').text
    assert '.publication-grid' in css
    assert '.publication-tag' in css
