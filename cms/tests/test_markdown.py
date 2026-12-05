import json

import pytest

from conftest import auth_headers, login, project_payload
from app import main as cms


def test_markdown_renders_expected_formatting():
    source = (
        '# Heading\n\n'
        '**bold** and *italic*\n\n'
        '| A | B |\n|---|---|\n| 1 | 2 |\n\n'
        '```python\nprint(1)\n```\n\n'
        '1. first\n2. second\n\n'
        '> [!WARNING]\n> Be careful\n\n'
        'After the alert.\n'
    )
    html = cms.render_readme_html(source, 'en')
    assert '<h1>Heading</h1>' in html
    assert '<strong>bold</strong>' in html
    assert '<em>italic</em>' in html
    assert '<table>' in html and '<th>A</th>' in html
    assert '<pre>' in html and 'print(1)' in html
    assert '<ol>' in html
    assert 'markdown-alert-warning' in html
    assert 'Warning' in html
    assert 'Be careful' in html
    # The alert must not swallow whichever paragraph follows it.
    assert 'After the alert.' in html


def test_nested_fenced_code_inside_list_is_preserved():
    source = (
        '1. Step one\n\n'
        '   ```bash\n'
        '   echo hello\n'
        '   ```\n\n'
        '2. Step two\n'
    )
    html = cms.render_readme_html(source)
    assert 'echo hello' in html
    assert '<pre>' in html


@pytest.mark.parametrize('source,fragment', [
    ('<script>alert(1)</script>', '<script'),
    ('<img src="/x.png" onerror="alert(1)">', 'onerror'),
    ('<a href="javascript:alert(1)">click</a>', 'javascript:'),
    ('<iframe src="https://evil.example"></iframe>', '<iframe'),
    ('<style>body{display:none}</style>', '<style'),
    ('<div style="background:url(https://evil.example)">x</div>', 'style='),
    ('<svg onload="alert(1)"></svg>', '<svg'),
])
def test_markdown_sanitizes_dangerous_html(source, fragment):
    html = cms.render_readme_html(source)
    assert fragment not in html.lower()


def test_markdown_keeps_safe_images_and_links():
    source = '![relative](/api/media/photo.png)\n\n![remote](https://example.com/a.png)\n\n[link](https://example.com)\n'
    html = cms.render_readme_html(source)
    assert 'src="/api/media/photo.png"' in html
    assert 'src="https://example.com/a.png"' in html
    assert 'href="https://example.com"' in html
    assert 'rel="noopener noreferrer"' in html


def test_markdown_removes_data_urls():
    html = cms.render_readme_html('![x](data:image/png;base64,AAAA)')
    assert 'data:image' not in html


def test_markdown_handles_empty_input():
    assert cms.render_readme_html('') == ''


def test_markdown_preview_endpoint_sanitizes_and_requires_auth(client, admin):
    client.cookies.clear()
    assert client.post(
        '/api/admin/markdown-preview', json={'markdown': '# x', 'lang': 'ru'}
    ).status_code == 401
    csrf = login(client)

    response = client.post(
        '/api/admin/markdown-preview',
        json={'markdown': '# Preview\n\n<script>alert(1)</script>', 'lang': 'en'},
        headers=auth_headers(csrf),
    )
    assert response.status_code == 200, response.text
    html = response.json()['html']
    assert '<h1>Preview</h1>' in html
    assert '<script' not in html


def test_markdown_preview_rejects_wrong_language(client, admin):
    response = client.post(
        '/api/admin/markdown-preview',
        json={'markdown': '# x', 'lang': 'de'},
        headers=auth_headers(admin),
    )
    assert response.status_code == 400


def test_public_readme_endpoint_sanitizes_saved_markdown(client, admin):
    payload = project_payload(
        'xss-project',
        readme={
            'markdown': '# Safe\n\n<script>alert(1)</script><img src="/x" onerror="alert(2)">',
            'markdown_ru': '# Safe\n\n<script>alert(1)</script>',
            'markdown_en': '# Safe',
        },
    )
    assert client.post('/api/admin/projects', json=payload, headers=auth_headers(admin)).status_code == 200
    response = client.get('/api/projects/xss-project/readme?lang=ru')
    assert response.status_code == 200
    body = response.text
    assert '<h1>Safe</h1>' in body
    assert '<script' not in body
    assert 'onerror' not in body


def test_project_preview_renders_unsaved_draft_readme(client, admin):
    saved = project_payload(
        'preview-project',
        readme={'markdown': '# Saved version', 'markdown_ru': '# Saved version'},
    )
    assert client.post('/api/admin/projects', json=saved, headers=auth_headers(admin)).status_code == 200

    draft = project_payload(
        'preview-project',
        title='Preview title',
        readme={
            'markdown': '# Draft version\n\n> [!NOTE]\n> Draft note',
            'markdown_ru': '# Draft version\n\n> [!NOTE]\n> Draft note',
            'markdown_en': '# Draft version',
        },
    )
    response = client.post(
        '/admin/project-preview',
        data={'csrf': admin, 'project': json.dumps(draft)},
    )
    assert response.status_code == 200, response.text
    body = response.text
    assert '__CMS_PREVIEW_README__' in body
    assert 'Draft version' in body
    assert 'Draft note' in body
    assert '__CMS_PREVIEW_PROJECT__' in body
    assert '"has_content":true' in body
    # Public data must still show the saved version.
    public = client.get('/api/admin/projects/preview-project').json()
    assert public['readme']['markdown_ru'] == '# Saved version'


def test_project_preview_requires_csrf(client, admin):
    response = client.post(
        '/admin/project-preview',
        data={'csrf': 'wrong', 'project': json.dumps(project_payload('csrf-preview'))},
    )
    assert response.status_code == 403
