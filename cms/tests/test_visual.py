import json
import re

import pytest

from conftest import auth_headers, login
from app import main as cms


def document(overrides=None, custom=None, page='home', lang='ru'):
    return {
        'schema': 1,
        'page': page,
        'lang': lang,
        'overrides': overrides or {},
        'custom': custom or [],
    }


def save_draft(client, csrf, doc, page='home', lang='ru'):
    return client.put(
        f'/api/admin/visual/pages/{page}/{lang}/draft',
        json={'document': doc},
        headers=auth_headers(csrf),
    )


def publish(client, csrf, doc, page='home', lang='ru'):
    return client.post(
        f'/api/admin/visual/pages/{page}/{lang}/publish',
        json={'document': doc},
        headers=auth_headers(csrf),
    )


def public_published(client, page='home', lang='ru'):
    return client.get(f'/api/visual/published?page={page}&lang={lang}')


def test_visual_api_requires_authentication(client):
    assert client.get('/api/admin/visual/pages').status_code == 401
    assert client.get('/api/admin/visual/pages/home/ru').status_code == 401
    assert client.put(
        '/api/admin/visual/pages/home/ru/draft', json={'document': document()}
    ).status_code == 401


def test_visual_mutations_require_csrf_and_same_origin(client, admin):
    doc = document()
    response = client.put(
        '/api/admin/visual/pages/home/ru/draft', json={'document': doc}
    )
    assert response.status_code == 403
    response = client.put(
        '/api/admin/visual/pages/home/ru/draft',
        json={'document': doc},
        headers={**auth_headers(admin), 'Origin': 'https://evil.example'},
    )
    assert response.status_code == 403


def test_visual_pages_registry(client, admin):
    response = client.get('/api/admin/visual/pages', headers=auth_headers(admin))
    assert response.status_code == 200
    data = response.json()
    keys = [page['key'] for page in data['pages']]
    assert keys == ['home', 'catalog', 'publications', 'links', 'project']
    assert data['languages'] == ['ru', 'en']
    assert all('label' in page and 'paths' in page for page in data['pages'])
    publications = next(page for page in data['pages'] if page['key'] == 'publications')
    assert publications['label'] == 'Публикации'
    assert publications['paths'] == {'ru': '/publications', 'en': '/en/publications'}
    assert publications['needs_project'] is False
    assert publications['configs']['ru']['published_version'] == 0


def test_draft_is_isolated_until_publish(client, admin):
    empty = public_published(client)
    assert empty.status_code == 200
    assert empty.json()['published'] is None

    doc = document({
        'home.intro.title': {
            'content': {'text': 'Draft title'},
            'styles': {'desktop': {'color': '#ff0000'}},
        }
    })
    saved = save_draft(client, admin, doc)
    assert saved.status_code == 200, saved.text
    assert saved.json()['draft']['overrides']['home.intro.title']['content']['text'] == 'Draft title'

    assert public_published(client).json()['published'] is None
    stylesheet = client.get('/api/visual/stylesheet?page=home&lang=ru')
    assert stylesheet.status_code == 200
    assert 'ff0000' not in stylesheet.text

    published = publish(client, admin, doc)
    assert published.status_code == 200, published.text
    assert published.json()['published_version'] == 1
    public = public_published(client).json()
    assert public['version'] == 1
    assert public['published']['overrides']['home.intro.title']['content']['text'] == 'Draft title'
    stylesheet = client.get('/api/visual/stylesheet?page=home&lang=ru')
    assert 'html body [data-visual-id="home.intro.title"]' in stylesheet.text
    assert 'color:#ff0000!important' in stylesheet.text


def test_draft_changes_do_not_leak_after_publish(client, admin):
    first = document({'home.intro.title': {'content': {'text': 'v1'}}})
    assert publish(client, admin, first).status_code == 200
    second = document({'home.intro.title': {'content': {'text': 'v2 draft'}}})
    assert save_draft(client, admin, second).status_code == 200
    public = public_published(client).json()
    assert public['published']['overrides']['home.intro.title']['content']['text'] == 'v1'


def test_versions_and_restore_previous_published_version(client, admin):
    red = document({'home.intro.title': {'styles': {'desktop': {'color': '#ff0000'}}}})
    blue = document({'home.intro.title': {'styles': {'desktop': {'color': '#0000ff'}}}})
    assert publish(client, admin, red).status_code == 200
    assert publish(client, admin, blue).status_code == 200
    assert public_published(client).json()['published']['overrides']['home.intro.title']['styles']['desktop']['color'] == '#0000ff'

    versions = client.get('/api/admin/visual/pages/home/ru/versions', headers=auth_headers(admin))
    assert versions.status_code == 200
    assert [item['version'] for item in versions.json()['versions']] == [2, 1]

    restored = client.post(
        '/api/admin/visual/pages/home/ru/restore',
        json={'version': 1, 'publish': False},
        headers=auth_headers(admin),
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()['draft']['overrides']['home.intro.title']['styles']['desktop']['color'] == '#ff0000'
    assert restored.json()['dirty'] is True
    # Draft restore must not change the public site.
    assert public_published(client).json()['published']['overrides']['home.intro.title']['styles']['desktop']['color'] == '#0000ff'

    promoted = client.post(
        '/api/admin/visual/pages/home/ru/restore',
        json={'version': 1, 'publish': True},
        headers=auth_headers(admin),
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()['published_version'] == 3
    assert public_published(client).json()['published']['overrides']['home.intro.title']['styles']['desktop']['color'] == '#ff0000'


def test_dynamic_blocks_accept_text_field_overrides(client, admin):
    doc = document(
        overrides={
            'links.social.vk': {
                'content': {
                    'fields': {
                        'name': 'VK Custom',
                        'handle': '@custom',
                        'description': 'Custom description',
                    }
                }
            }
        },
        page='links',
    )
    response = save_draft(client, admin, doc, page='links')
    assert response.status_code == 200, response.text
    assert response.json()['draft']['overrides']['links.social.vk']['content']['fields']['name'] == 'VK Custom'
    published = publish(client, admin, doc, page='links')
    assert published.status_code == 200, published.text
    public = public_published(client, page='links').json()['published']
    assert public['overrides']['links.social.vk']['content']['fields']['description'] == 'Custom description'


@pytest.mark.parametrize('fields', [
    ['not', 'an', 'object'],
    {'Bad Key': 'x'},
    {'name': 'x' * 5001},
])
def test_dynamic_text_field_validation(client, admin, fields):
    doc = document({'links.social.vk': {'content': {'fields': fields}}}, page='links')
    response = save_draft(client, admin, doc, page='links')
    assert response.status_code == 400


def test_visual_version_retention_keeps_latest(client, admin):
    for index in range(32):
        doc = document({'home.intro.title': {'content': {'text': f'version {index}'}}})
        assert publish(client, admin, doc).status_code == 200
    versions = client.get(
        '/api/admin/visual/pages/home/ru/versions', headers=auth_headers(admin)
    ).json()['versions']
    assert len(versions) == 30
    assert versions[0]['version'] == 32
    assert versions[-1]['version'] == 3


def test_discard_draft_returns_to_published(client, admin):
    doc = document({'home.intro.title': {'content': {'text': 'published'}}})
    assert publish(client, admin, doc).status_code == 200
    changed = document({'home.intro.title': {'content': {'text': 'draft'}}})
    assert save_draft(client, admin, changed).status_code == 200
    response = client.post(
        '/api/admin/visual/pages/home/ru/discard',
        json={},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    assert response.json()['draft']['overrides']['home.intro.title']['content']['text'] == 'published'


def test_responsive_styles_are_stored_and_emitted(client, admin):
    doc = document({
        'home.intro.title': {
            'styles': {
                'desktop': {'font-size': '44px', 'color': '#ffffff'},
                'tablet': {'font-size': '32px'},
                'mobile': {'font-size': '24px', 'padding-top': '4px'},
            }
        }
    })
    assert publish(client, admin, doc).status_code == 200
    draft = client.get('/api/admin/visual/pages/home/ru', headers=auth_headers(admin)).json()['draft']
    assert draft['overrides']['home.intro.title']['styles']['tablet']['font-size'] == '32px'
    css = client.get('/api/visual/stylesheet?page=home&lang=ru').text
    assert '@media (max-width: 900px)' in css
    assert '@media (max-width: 640px)' in css
    assert 'font-size:44px!important' in css
    assert 'font-size:32px!important' in css
    assert 'font-size:24px!important' in css


def test_custom_sections_and_dynamic_blocks_are_valid(client, admin):
    custom = [
        {'id': 'custom-0123456789ab', 'type': 'section', 'parent': 'page.main', 'order': 0},
        {'id': 'custom-0123456789ac', 'type': 'heading', 'parent': 'custom-0123456789ab', 'order': 0,
         'content': {'text': 'New heading'}},
        {'id': 'custom-0123456789ad', 'type': 'project-grid', 'parent': 'custom-0123456789ab', 'order': 1,
         'content': {'limit': 4, 'featured': True, 'category': 'game'}},
    ]
    response = save_draft(client, admin, document(custom=custom))
    assert response.status_code == 200, response.text
    assert len(response.json()['draft']['custom']) == 3


@pytest.mark.parametrize('doc', [
    {'schema': 2, 'page': 'home', 'lang': 'ru', 'overrides': {}, 'custom': []},
    {'schema': 1, 'page': 'catalog', 'lang': 'ru', 'overrides': {}, 'custom': []},
    {'schema': 1, 'page': 'home', 'lang': 'de', 'overrides': {}, 'custom': []},
])
def test_visual_document_schema_mismatch_is_rejected(client, admin, doc):
    response = save_draft(client, admin, doc)
    assert response.status_code == 400


@pytest.mark.parametrize('override', [
    {'styles': {'desktop': {'position': 'fixed'}}},
    {'styles': {'desktop': {'z-index': '99999'}}},
    {'styles': {'desktop': {'background': 'url(https://evil.example/x)'}}},
    {'styles': {'desktop': {'color': '#fff; } body { display:none'}}},
    {'content': {'href': 'javascript:alert(1)'}},
    {'content': {'src': 'data:image/png;base64,AAAA'}},
    {'content': {'text': '<script>alert(1)</script>', 'unknown': 'x'}},
    {'styles': {'desktop': {'font-family': 'Comic Sans MS; }'}}},
])
def test_unsafe_visual_content_is_rejected(client, admin, override):
    response = save_draft(client, admin, document({'home.intro.title': override}))
    assert response.status_code == 400, response.text


def test_safe_text_and_relative_links_are_accepted(client, admin):
    doc = document({
        'home.intro.title': {'content': {'text': 'Hello <world> & all'}},
        'home.intro.catalog': {
            'content': {'text': 'Каталог', 'href': '/projects'},
            'styles': {'desktop': {'color': 'rgba(255, 255, 255, .8)', 'padding-top': '10px',
                                   'border-radius': '12px'}},
        },
    })
    response = save_draft(client, admin, doc)
    assert response.status_code == 200, response.text
    assert response.json()['draft']['overrides']['home.intro.title']['content']['text'] == 'Hello <world> & all'


def test_element_nesting_limit_is_enforced(client, admin):
    custom = []
    parent = 'page.main'
    for index in range(10):
        element_id = f'custom-{index:012x}'
        custom.append({'id': element_id, 'type': 'container', 'parent': parent, 'order': 0})
        parent = element_id
    response = save_draft(client, admin, document(custom=custom))
    assert response.status_code == 400
    assert 'deep' in response.json()['detail'].lower()


def test_element_nesting_cycle_is_rejected(client, admin):
    custom = [
        {'id': 'custom-000000000001', 'type': 'container', 'parent': 'custom-000000000002'},
        {'id': 'custom-000000000002', 'type': 'container', 'parent': 'custom-000000000001'},
    ]
    response = save_draft(client, admin, document(custom=custom))
    assert response.status_code == 400


def test_too_many_nodes_are_rejected(client, admin):
    overrides = {
        f'home.node-{index}': {'content': {'text': 'x'}}
        for index in range(501)
    }
    response = save_draft(client, admin, document(overrides))
    assert response.status_code == 400


def test_oversized_visual_document_is_rejected(client, admin):
    overrides = {
        f'home.node-{index}': {'content': {'text': 'x' * 5000}}
        for index in range(450)
    }
    response = save_draft(client, admin, document(overrides))
    assert response.status_code in (400, 413)


def test_unknown_page_and_language_return_404(client, admin):
    assert client.get('/api/admin/visual/pages/nope/ru', headers=auth_headers(admin)).status_code == 404
    assert client.get('/api/admin/visual/pages/home/de', headers=auth_headers(admin)).status_code == 404
    assert client.get('/api/visual/published?page=nope&lang=ru').status_code == 404


def test_public_stylesheet_is_empty_without_configuration(client):
    response = client.get('/api/visual/stylesheet?page=home&lang=ru')
    assert response.status_code == 200
    assert response.text.strip() == ''


def test_visual_preview_requires_auth_and_uses_draft(client, admin):
    client.cookies.clear()
    assert client.get('/admin/visual-preview?page=home&lang=ru').status_code == 401
    csrf = login(client)
    draft = document({
        'home.intro.title': {'content': {'text': 'Draft </script><script>alert(1)</script>'}},
    })
    assert save_draft(client, csrf, draft).status_code == 200
    response = client.get('/admin/visual-preview?page=home&lang=ru', headers=auth_headers(csrf))
    assert response.status_code == 200, response.text
    assert 'frame-ancestors \'self\'' in response.headers['content-security-policy']
    assert response.headers['x-frame-options'] == 'SAMEORIGIN'
    assert '__VISUAL_PREVIEW_DOCUMENT__' in response.text
    assert 'Draft \\u003c/script\\u003e\\u003cscript\\u003e' in response.text
    assert 'Draft </script><script>alert(1)</script>' not in response.text


def test_visual_preview_project_defaults_to_first_published_project(client, admin):
    from conftest import project_payload
    assert client.post(
        '/api/admin/projects',
        json=project_payload('preview-first'),
        headers=auth_headers(admin),
    ).status_code == 200
    response = client.get(
        '/admin/visual-preview?page=project&lang=en',
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    assert '__VISUAL_PREVIEW_PROJECT_ID__="preview-first"' in response.text
    assert '__VISUAL_PREVIEW_LANG__="en"' in response.text


def test_existing_public_pages_and_builder_assets_are_intact(client, admin):
    for path in ('/', '/projects', '/publications', '/links', '/project'):
        response = client.get(path)
        assert response.status_code == 200
    runtime = client.get('/scripts/visual-runtime.js')
    assert runtime.status_code == 200
    assert b'data-visual-id' in runtime.content
    app_js = client.get('/scripts/app.js')
    assert app_js.status_code == 200
    assert b'data-visual-id' in app_js.content
    page = client.get('/')
    assert b'visual-runtime.js' in page.content
    admin_page = client.get('/admin')
    assert b'/admin/builder.js' in admin_page.content
    assert b'open-visual-builder' in admin_page.content
    assert client.get('/admin/builder.js').status_code == 200
    assert client.get('/admin/builder.css').status_code == 200


def test_public_page_data_still_works(client, admin):
    from conftest import project_payload
    response = client.post(
        '/api/admin/projects',
        json=project_payload('visual-compat'),
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    assert client.get('/api/projects').status_code == 200
    assert client.get('/api/projects').json()[0]['id'] == 'visual-compat'
    assert client.get('/api/projects/visual-compat/readme?lang=ru').status_code == 200

def test_markdown_source_is_stored_and_html_rendered_at_publish(client, admin):
    source = (
        '# Big heading\n\n'
        '**bold** and *italic* and ~~deleted~~\n\n'
        '1. first\n2. second\n\n'
        '- item one\n- item two\n\n'
        '> quoted line\n\n'
        '[safe link](https://example.com/page)\n\n'
        'line one\nline two\n\n'
        '---\n\n'
        '<script>alert(1)</script><img src="/x" onerror="alert(2)">'
    )
    custom = [{
        'id': 'custom-00000000abcd', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': source, 'markdown': True},
    }]
    doc = document(custom=custom)
    saved = save_draft(client, admin, doc)
    assert saved.status_code == 200, saved.text
    stored = saved.json()['draft']['custom'][0]['content']
    # The Markdown source is stored verbatim; no generated HTML is persisted.
    assert stored['text'] == source
    assert stored['markdown'] is True
    assert 'html' not in stored

    published = publish(client, admin, doc)
    assert published.status_code == 200, published.text
    public = public_published(client).json()['published']
    assert public['custom'][0]['content']['text'] == source
    assert 'html' not in public['custom'][0]['content']
    html = public['rendered']['custom-00000000abcd']
    assert '<h1>Big heading</h1>' in html
    assert '<strong>bold</strong>' in html and '<em>italic</em>' in html
    assert '<del>deleted</del>' in html
    assert '<ol>' in html and '<ul>' in html
    assert '<blockquote>' in html
    assert 'href="https://example.com/page"' in html
    assert 'line one<br>' in html
    assert '<hr' in html
    assert '<script' not in html.lower()
    assert 'onerror' not in html.lower()


def test_markdown_rendering_is_available_for_page_text_anchors(client, admin):
    source = '**Strong** introduction\n\n- one\n- two'
    doc = document({'home.intro.lead': {
        'content': {'text': source, 'markdown': True},
    }})
    assert publish(client, admin, doc).status_code == 200
    public = public_published(client).json()['published']
    assert public['overrides']['home.intro.lead']['content']['text'] == source
    html = public['rendered']['home.intro.lead']
    assert '<strong>Strong</strong>' in html
    assert '<ul>' in html


def test_plain_text_elements_keep_old_behaviour(client, admin):
    source = '**not bold** and # not a heading'
    doc = document(custom=[{
        'id': 'custom-00000000abce', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': source},
    }])
    assert publish(client, admin, doc).status_code == 200
    public = public_published(client).json()['published']
    assert public['custom'][0]['content']['text'] == source
    assert public['rendered'] == {}


def test_unsafe_markdown_is_sanitized_at_render_time(client, admin):
    source = '<script>alert(1)</script><iframe src="https://evil.example"></iframe><a href="javascript:alert(1)">bad</a>'
    doc = document(custom=[{
        'id': 'custom-00000000abcf', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': source, 'markdown': True},
    }])
    assert publish(client, admin, doc).status_code == 200
    html = public_published(client).json()['published']['rendered']['custom-00000000abcf']
    assert '<script' not in html.lower()
    assert '<iframe' not in html.lower()
    assert 'javascript:' not in html.lower()


def test_visual_markdown_preview_endpoint(client, admin):
    client.cookies.clear()
    assert client.post(
        '/api/admin/visual/pages/home/ru/render',
        json={'document': document()},
    ).status_code == 401
    csrf = login(client)
    payload = document(custom=[{
        'id': 'custom-00000000abd0', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': '**Bold**\n~~gone~~', 'markdown': True},
    }])
    response = client.post(
        '/api/admin/visual/pages/home/ru/render',
        json={'document': payload},
        headers=auth_headers(csrf),
    )
    assert response.status_code == 200, response.text
    html = response.json()['rendered']['custom-00000000abd0']
    assert '<strong>Bold</strong>' in html
    assert '<del>gone</del>' in html


def test_visual_markdown_preview_requires_origin_and_valid_document(client, admin):
    payload = document(custom=[{
        'id': 'custom-00000000abd1', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': '# draft', 'markdown': True},
    }])
    response = client.post(
        '/api/admin/visual/pages/home/ru/render',
        json={'document': payload},
        headers={**auth_headers(admin), 'Origin': 'https://evil.example'},
    )
    assert response.status_code == 403
    bad = document(custom=[{
        'id': 'custom-00000000abd2', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': 'x', 'markdown': 'yes'},
    }])
    response = client.post(
        '/api/admin/visual/pages/home/ru/render',
        json={'document': bad},
        headers=auth_headers(admin),
    )
    assert response.status_code == 400


def test_markdown_preview_endpoint_visual_renderer(client, admin):
    response = client.post(
        '/api/admin/markdown-preview',
        json={'markdown': '~~gone~~\nnext line', 'lang': 'ru', 'renderer': 'visual'},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    html = response.json()['html']
    assert '<del>gone</del>' in html
    assert 'next line' in html
    assert '<br>' in html
    assert '<script' not in client.post(
        '/api/admin/markdown-preview',
        json={'markdown': '<script>alert(1)</script>', 'lang': 'ru', 'renderer': 'visual'},
        headers=auth_headers(admin),
    ).json()['html'].lower()
    assert client.post(
        '/api/admin/markdown-preview',
        json={'markdown': 'x', 'lang': 'ru', 'renderer': 'nope'},
        headers=auth_headers(admin),
    ).status_code == 400


def test_visual_preview_contains_rendered_markdown_and_stays_sanitized(client, admin):
    source = '# Draft heading\n\n<script>alert(1)</script>'
    doc = document(custom=[{
        'id': 'custom-00000000abd3', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': source, 'markdown': True},
    }])
    assert save_draft(client, admin, doc).status_code == 200
    response = client.get('/admin/visual-preview?page=home&lang=ru', headers=auth_headers(admin))
    assert response.status_code == 200
    assert 'rendered' in response.text
    assert 'Draft heading' in response.text
    assert '<script>alert(1)</script>' not in response.text


def test_eyebrow_element_can_be_created_reloaded_and_published(client, admin):
    custom = [{
        'id': 'custom-00000000abd4', 'type': 'eyebrow', 'parent': 'page.main', 'order': 0,
        'content': {'text': 'SMOKE EYEBROW'},
        'styles': {
            'desktop': {
                'color': '#efa68e', 'background-color': '#202528',
                'font-size': '12px', 'font-family': 'Manrope, system-ui, sans-serif',
                'font-weight': '700', 'letter-spacing': '0.12em',
                'text-transform': 'uppercase', 'border-width': '1px',
                'border-style': 'solid', 'border-color': '#343c40',
                'border-radius': '999px', 'padding-top': '4px',
                'padding-right': '10px', 'padding-bottom': '4px',
                'padding-left': '10px', 'text-align': 'center',
                'display': 'inline-block', 'margin-bottom': '8px',
            },
            'tablet': {'font-size': '11px'},
            'mobile': {'font-size': '10px', 'letter-spacing': '0.08em'},
        },
    }]
    doc = document(custom=custom)
    saved = save_draft(client, admin, doc)
    assert saved.status_code == 200, saved.text
    reloaded = client.get('/api/admin/visual/pages/home/ru', headers=auth_headers(admin)).json()
    eyebrow = reloaded['draft']['custom'][0]
    assert eyebrow['type'] == 'eyebrow'
    assert eyebrow['content']['text'] == 'SMOKE EYEBROW'
    assert eyebrow['styles']['tablet']['font-size'] == '11px'
    assert eyebrow['styles']['mobile']['letter-spacing'] == '0.08em'

    assert publish(client, admin, doc).status_code == 200
    public = public_published(client).json()['published']
    assert public['custom'][0]['type'] == 'eyebrow'
    css = client.get('/api/visual/stylesheet?page=home&lang=ru').text
    assert 'html body [data-visual-id="custom-00000000abd4"]' in css
    assert 'color:#efa68e!important' in css
    assert 'text-transform:uppercase!important' in css
    assert 'font-size:11px!important' in css
    assert 'letter-spacing:0.08em!important' in css


def test_eyebrow_rejects_markdown_and_unknown_fields(client, admin):
    for content in ({'text': 'X', 'markdown': True}, {'text': 'X', 'href': '/'}):
        doc = document(custom=[{
            'id': 'custom-00000000abd5', 'type': 'eyebrow', 'parent': 'page.main', 'order': 0,
            'content': content,
        }])
        assert save_draft(client, admin, doc).status_code == 400


def test_builder_assets_expose_markdown_and_eyebrow_controls(client, admin):
    builder = client.get('/admin/builder.js').text
    assert 'data-vb-markdown' in builder
    assert 'renderer: \'visual\'' in builder
    assert 'eyebrow' in builder
    assert 'Надзаголовок' in builder
    runtime = client.get('/scripts/visual-runtime.js').text
    assert "'eyebrow'" in runtime
    assert 'cms-visual-markdown' in runtime
    assert '__CMS_VISUAL_PUBLISHED__' in runtime
    assert '/api/visual/published' not in runtime


def test_public_sticky_footer_layout_is_global(client, admin):
    css = client.get('/styles/main.css').text
    assert '#app{display:flex;flex-direction:column;min-height:100vh;min-height:100dvh}' in css
    assert '#app>main{flex:1 0 auto}' in css
    assert '#app>.footer{flex:0 0 auto;margin-top:auto}' in css
    assert 'position:fixed' not in css.split('#app{', 1)[1].split('body.light', 1)[0]


def test_legacy_document_without_markdown_loads_unchanged(client, admin):
    legacy = document({'home.intro.title': {'content': {'text': 'Legacy title'}}})
    assert save_draft(client, admin, legacy).status_code == 200
    reloaded = client.get('/api/admin/visual/pages/home/ru', headers=auth_headers(admin)).json()
    assert reloaded['draft']['overrides']['home.intro.title']['content']['text'] == 'Legacy title'
    assert reloaded['rendered'] == {}

def _published_document_from_html(html):
    match = re.search(r'window\.__CMS_VISUAL_PUBLISHED__=(\{.*\});</script>', html, re.S)
    assert match, 'published layout document is not embedded in the page'
    return json.loads(match.group(1))


def test_published_layout_is_baked_into_served_html(client, admin):
    doc = document({
        'home.intro.title': {
            'content': {'text': 'Baked title'},
            'styles': {
                'desktop': {'color': '#ff0000'},
                'tablet': {'font-size': '20px'},
                'mobile': {'font-size': '16px'},
            },
        }
    })
    assert publish(client, admin, doc).status_code == 200
    response = client.get('/')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-cache'
    assert 'cms-visual-published-style' in response.text
    assert 'window.__CMS_VISUAL_PUBLISHED__' in response.text
    assert response.text.index('window.__CMS_VISUAL_PUBLISHED__') < response.text.index('bootstrap.js')
    assert response.text.index('cms-visual-published-style') < response.text.index('</head>')
    assert 'color:#ff0000!important' in response.text
    assert '@media (max-width: 900px)' in response.text
    assert 'font-size:20px!important' in response.text
    assert '@media (max-width: 640px)' in response.text
    assert 'font-size:16px!important' in response.text
    assert '__CMS_VISUAL_NONCE__' not in response.text
    assert 'fetch(/api/visual/published' not in response.text
    published = _published_document_from_html(response.text)
    assert published['overrides']['home.intro.title']['content']['text'] == 'Baked title'
    nonce_match = re.search(r"'nonce-([A-Za-z0-9_-]+)'", response.headers['content-security-policy'])
    assert nonce_match
    assert f'nonce="{nonce_match.group(1)}"' in response.text
    path = cms._generated_page_path('home', 'ru')
    assert path.is_file()
    assert not list(path.parent.glob('*.tmp'))


def test_other_language_is_not_affected_by_ru_publish(client, admin):
    doc = document({'home.intro.title': {'content': {'text': 'Only RU'}}})
    assert publish(client, admin, doc).status_code == 200
    ru = client.get('/')
    en = client.get('/en')
    assert 'Only RU' in ru.text
    assert 'Only RU' not in en.text
    assert 'cms-visual-published-style' not in en.text


def test_draft_changes_do_not_change_baked_public_page(client, admin):
    first = document({'home.intro.title': {'content': {'text': 'published version'}}})
    assert publish(client, admin, first).status_code == 200
    second = document({'home.intro.title': {'content': {'text': 'draft only'}}})
    assert save_draft(client, admin, second).status_code == 200
    page = client.get('/')
    assert 'published version' in page.text
    assert 'draft only' not in page.text


def test_restoring_previous_version_rebakes_public_page(client, admin):
    first = document({'home.intro.title': {'content': {'text': 'version one'}}})
    second = document({'home.intro.title': {'content': {'text': 'version two'}}})
    assert publish(client, admin, first).status_code == 200
    assert publish(client, admin, second).status_code == 200
    assert 'version two' in client.get('/').text
    restored = client.post(
        '/api/admin/visual/pages/home/ru/restore',
        json={'version': 1, 'publish': True},
        headers=auth_headers(admin),
    )
    assert restored.status_code == 200, restored.text
    page = client.get('/')
    assert 'version one' in page.text
    assert 'version two' not in page.text
    assert _published_document_from_html(page.text)['overrides']['home.intro.title']['content']['text'] == 'version one'


def test_startup_regeneration_restores_baked_pages(client, admin):
    doc = document({'home.intro.title': {'content': {'text': 'survives regeneration'}}})
    assert publish(client, admin, doc).status_code == 200
    path = cms._generated_page_path('home', 'ru')
    assert path.is_file()
    path.unlink()
    assert 'survives regeneration' not in client.get('/').text
    cms._regenerate_published_pages()
    page = client.get('/')
    assert 'survives regeneration' in page.text
    assert path.is_file()


@pytest.mark.parametrize('page,path,lang,element_id', [
    ('catalog', '/projects', 'ru', 'catalog.intro.title'),
    ('publications', '/publications', 'ru', 'publications.intro.title'),
    ('links', '/links', 'ru', 'links.intro.title'),
    ('project', '/project', 'ru', 'project.hero.title'),
    ('catalog', '/en/projects', 'en', 'catalog.intro.title'),
    ('publications', '/en/publications', 'en', 'publications.intro.title'),
    ('links', '/en/links', 'en', 'links.intro.title'),
    ('project', '/en/project', 'en', 'project.hero.title'),
])
def test_all_public_pages_serve_baked_layout(client, admin, page, path, lang, element_id):
    marker = f'Baked {page}'
    doc = document({element_id: {'content': {'text': marker}}}, page=page, lang=lang)
    assert publish(client, admin, doc, page=page, lang=lang).status_code == 200
    response = client.get(path)
    assert response.status_code == 200
    assert marker in response.text
    published = _published_document_from_html(response.text)
    assert published['overrides'][element_id]['content']['text'] == marker


def _publication_payload(**overrides):
    payload = {
        'slug': 'visual-publication',
        'title_ru': 'Тестовая публикация',
        'title_en': 'Test publication',
        'summary_ru': 'Краткое описание',
        'summary_en': 'Short summary',
        'content_ru': '# Заголовок\n\nТекст **публикации**.',
        'content_en': '# Heading\n\nPublication **text**.',
        'category_slug': 'notes',
        'project_id': '',
        'cover': '',
        'status': 'published',
        'published_at': '2026-11-29T10:00:00+00:00',
        'tags': [],
    }
    payload.update(overrides)
    return payload


def test_publications_visual_layout_keeps_dynamic_content(client, admin):
    tag = client.post(
        '/api/admin/publication-tags',
        json={'name_ru': 'Движок', 'name_en': 'Engine'},
        headers=auth_headers(admin),
    )
    assert tag.status_code == 200, tag.text
    tag_slug = tag.json()['slug']
    created = client.post(
        '/api/admin/publications',
        json=_publication_payload(tags=[tag_slug]),
        headers=auth_headers(admin),
    )
    assert created.status_code == 200, created.text
    assert created.json()['status'] == 'published'

    before = client.get('/api/publications?lang=ru').json()
    assert before['total'] == 1
    assert before['items'][0]['slug'] == 'visual-publication'
    assert tag_slug in [item['slug'] for item in before['tags']]

    doc = document({
        'publications.intro.title': {
            'content': {'text': 'Оформленный заголовок'},
            'styles': {
                'desktop': {'color': '#ff0000'},
                'mobile': {'font-size': '22px'},
            },
        },
        'publications.grid': {
            'styles': {'desktop': {'grid-template-columns': 'repeat(3, minmax(0, 1fr))'}},
        },
        'publications.filters.categories': {
            'styles': {'desktop': {'gap': '18px'}},
        },
    }, page='publications')
    saved = save_draft(client, admin, doc, page='publications')
    assert saved.status_code == 200, saved.text
    published = publish(client, admin, doc, page='publications')
    assert published.status_code == 200, published.text
    assert published.json()['published_version'] == 1

    page = client.get('/publications')
    assert page.status_code == 200
    assert 'Оформленный заголовок' in page.text
    assert 'color:#ff0000!important' in page.text
    assert '@media (max-width: 640px)' in page.text
    assert 'grid-template-columns:repeat(3, minmax(0, 1fr))!important' in page.text
    assert 'gap:18px!important' in page.text
    assert cms._generated_page_path('publications', 'ru').is_file()

    after = client.get('/api/publications?lang=ru').json()
    assert after['total'] == 1
    item = after['items'][0]
    assert item['slug'] == 'visual-publication'
    assert item['title'] == 'Тестовая публикация'
    assert item['category']['slug'] == 'notes'
    assert item['tags'][0]['slug'] == tag_slug
    assert tag_slug in [tag['slug'] for tag in after['tags']]
    assert 'notes' in [category['slug'] for category in after['categories']]

    detail = client.get('/api/publications/visual-publication?lang=ru')
    assert detail.status_code == 200
    assert '<h1>Заголовок</h1>' in detail.json()['content_html']

    stored = client.get(
        '/api/admin/publications/visual-publication', headers=auth_headers(admin)
    )
    assert stored.status_code == 200
    assert stored.json()['status'] == 'published'
    assert stored.json()['tags'] == [tag_slug]


def test_publications_visual_layout_does_not_affect_other_pages(client, admin):
    doc = document(
        {'publications.intro.title': {'content': {'text': 'Only publications'}}},
        page='publications',
    )
    assert publish(client, admin, doc, page='publications').status_code == 200
    assert 'Only publications' in client.get('/publications').text
    for path in ('/', '/projects', '/links', '/en/publications'):
        assert 'Only publications' not in client.get(path).text


def test_publications_visual_preview_uses_draft(client, admin):
    doc = document(
        {'publications.intro.lead': {'content': {'text': 'Черновой вводный текст'}}},
        page='publications',
    )
    assert save_draft(client, admin, doc, page='publications').status_code == 200
    response = client.get(
        '/admin/visual-preview?page=publications&lang=ru', headers=auth_headers(admin)
    )
    assert response.status_code == 200, response.text
    assert '__VISUAL_PREVIEW_DOCUMENT__' in response.text
    assert '__VISUAL_PREVIEW_PAGE__="publications"' in response.text
    assert 'Черновой вводный текст' in response.text
    # A draft preview stays private and never reaches the public page.
    assert 'Черновой вводный текст' not in client.get('/publications').text


def test_publications_builder_exposes_page_and_anchors(client, admin):
    builder = client.get('/admin/builder.js').text
    assert "key: 'publications'" in builder
    app_js = client.get('/scripts/app.js').text
    for anchor in (
        'publications.intro',
        'publications.intro.title',
        'publications.intro.lead',
        'publications.filters.categories',
        'publications.filters.tags',
        'publications.grid',
        'publications.card.',
        'publications.empty',
        'publications.pagination',
        'page.main',
    ):
        assert anchor in app_js
    runtime = client.get('/scripts/visual-runtime.js').text
    assert "'publications'" in runtime
    assert 'PAGE_KEYS' in runtime


def test_markdown_and_eyebrow_are_baked_into_public_html(client, admin):
    custom = [{
        'id': 'custom-00000000abf0', 'type': 'text', 'parent': 'page.main', 'order': 0,
        'content': {'text': '**Bold** and ~~gone~~', 'markdown': True},
    }, {
        'id': 'custom-00000000abf1', 'type': 'eyebrow', 'parent': 'page.main', 'order': 1,
        'content': {'text': 'EYEBROW'},
        'styles': {'desktop': {'color': '#efa68e'}},
    }]
    doc = document(custom=custom)
    assert publish(client, admin, doc).status_code == 200
    page = client.get('/')
    published = _published_document_from_html(page.text)
    assert published['custom'][1]['content']['text'] == 'EYEBROW'
    assert '<strong>Bold</strong>' in published['rendered']['custom-00000000abf0']
    assert '<del>gone</del>' in published['rendered']['custom-00000000abf0']
    assert 'html body [data-visual-id="custom-00000000abf1"]' in page.text
    assert 'color:#efa68e!important' in page.text

def test_english_public_page_uses_english_generated_layout(client, admin):
    doc = document({'home.intro.title': {'content': {'text': 'English baked'}}}, lang='en')
    assert publish(client, admin, doc, lang='en').status_code == 200
    page = client.get('/en')
    assert 'English baked' in page.text
    assert 'cms-visual-published-style' in page.text
    assert 'English baked' not in client.get('/').text
    assert cms._generated_page_path('home', 'en').is_file()

def test_failed_publish_rolls_back_generated_file(client, admin, monkeypatch):
    first = document({'home.intro.title': {'content': {'text': 'atomic one'}}})
    assert publish(client, admin, first).status_code == 200
    path = cms._generated_page_path('home', 'ru')
    before = path.read_bytes()
    assert 'atomic one' in client.get('/').text

    def fail_prune(*args, **kwargs):
        raise RuntimeError('simulated database failure')

    monkeypatch.setattr(cms, '_visual_prune_versions', fail_prune)
    second = document({'home.intro.title': {'content': {'text': 'atomic two'}}})
    with pytest.raises(RuntimeError):
        publish(client, admin, second)
    assert path.read_bytes() == before
    page = client.get('/')
    assert 'atomic one' in page.text
    assert 'atomic two' not in page.text
    saved = client.get('/api/admin/visual/pages/home/ru', headers=auth_headers(admin)).json()
    assert saved['published']['overrides']['home.intro.title']['content']['text'] == 'atomic one'

def test_project_preview_still_applies_published_visual_layout(client, admin):
    from conftest import project_payload
    doc = document({'project.hero.title': {'content': {'text': 'Preview layout title'}}}, page='project')
    assert publish(client, admin, doc, page='project').status_code == 200
    payload = project_payload('visual-preview-project')
    response = client.post(
        '/admin/project-preview',
        data={'csrf': admin, 'project': json.dumps(payload)},
    )
    assert response.status_code == 200, response.text
    assert '__VISUAL_PREVIEW_DOCUMENT__' in response.text
    assert 'Preview layout title' in response.text

def test_visual_builder_has_no_backup_or_local_snapshot_code(client, admin):
    builder = client.get('/admin/builder.js').text
    for forbidden in (
        'localStorage',
        'scheduleLocalBackup',
        'clearLocalBackup',
        'cms-visual-draft',
        '/api/admin/backup',
    ):
        assert forbidden not in builder


def test_visual_operations_never_invoke_cms_backup(client, admin, monkeypatch):
    def forbidden_backup(*args, **kwargs):
        raise AssertionError('visual builder must not trigger CMS backup')

    monkeypatch.setattr(cms, 'create_automatic_backup', forbidden_backup)
    monkeypatch.setattr(cms, '_build_backup_archive', forbidden_backup)
    backups_before = set(cms.BACKUP_DIR.glob('*.zip')) if cms.BACKUP_DIR.exists() else set()

    doc = document({
        'home.intro.title': {'content': {'text': 'No backup on draft'}},
        'home.intro.lead': {'content': {'text': '**No backup**', 'markdown': True}},
    })
    saved = save_draft(client, admin, doc)
    assert saved.status_code == 200, saved.text
    assert client.get('/api/admin/visual/pages/home/ru', headers=auth_headers(admin)).status_code == 200
    assert client.get('/api/visual/published?page=home&lang=ru').status_code == 200
    assert client.get('/api/visual/stylesheet?page=home&lang=ru').status_code == 200
    assert client.get('/admin/visual-preview?page=home&lang=ru', headers=auth_headers(admin)).status_code == 200
    assert client.post(
        '/api/admin/visual/pages/home/ru/render',
        json={'document': doc},
        headers=auth_headers(admin),
    ).status_code == 200

    published = publish(client, admin, doc)
    assert published.status_code == 200, published.text
    assert client.get('/').status_code == 200

    versions = client.get(
        '/api/admin/visual/pages/home/ru/versions', headers=auth_headers(admin)
    ).json()['versions']
    assert versions and versions[0]['version'] == 1
    restored = client.post(
        '/api/admin/visual/pages/home/ru/restore',
        json={'version': 1, 'publish': False},
        headers=auth_headers(admin),
    )
    assert restored.status_code == 200, restored.text
    promoted = client.post(
        '/api/admin/visual/pages/home/ru/restore',
        json={'version': 1, 'publish': True},
        headers=auth_headers(admin),
    )
    assert promoted.status_code == 200, promoted.text
    assert client.post(
        '/api/admin/visual/pages/home/ru/discard',
        json={},
        headers=auth_headers(admin),
    ).status_code == 200
    backups_after = set(cms.BACKUP_DIR.glob('*.zip')) if cms.BACKUP_DIR.exists() else set()
    assert backups_after == backups_before
