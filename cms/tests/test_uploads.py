import os

import pytest

from conftest import auth_headers
from app import main as cms


def upload(client, csrf, data, filename='cover.png', content_type='image/png'):
    return client.post(
        '/api/admin/upload',
        files={'file': (filename, data, content_type)},
        headers=auth_headers(csrf),
    )


def upload_bytes(client, csrf, marker, filename='file.png'):
    data = b'\x89PNG\r\n\x1a\n' + marker.encode('utf-8')
    response = upload(client, csrf, data, filename=filename)
    assert response.status_code == 200, response.text
    return response.json()


def create_publication(client, csrf, slug, **overrides):
    payload = {
        'slug': slug,
        'title_ru': 'Публикация для проверки загрузок',
        'title_en': 'Publication upload scan test',
        'summary_ru': '',
        'summary_en': '',
        'content_ru': 'Текст публикации.',
        'content_en': 'Publication text.',
        'category_slug': 'notes',
        'project_id': '',
        'cover': '',
        'status': 'published',
        'published_at': '2026-12-01T10:00:00+00:00',
        'tags': [],
    }
    payload.update(overrides)
    response = client.post(
        '/api/admin/publications', json=payload, headers=auth_headers(csrf)
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_upload_requires_authentication(client, sample_png):
    response = client.post(
        '/api/admin/upload', files={'file': ('cover.png', sample_png, 'image/png')}
    )
    assert response.status_code == 401


def test_api_validation_errors_have_string_detail(client, admin):
    response = client.post('/api/admin/upload', data={}, headers=auth_headers(admin))
    assert response.status_code == 422
    assert isinstance(response.json()['detail'], str)


def test_upload_and_serve_png(client, admin, sample_png):
    response = upload(client, admin, sample_png)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data['ok'] is True
    assert data['sha256']
    stored = cms.UPLOAD_DIR / data['filename']
    assert stored.is_file()
    assert stored.read_bytes() == sample_png

    served = client.get(data['url'])
    assert served.status_code == 200
    assert served.content == sample_png
    assert served.headers['x-content-type-options'] == 'nosniff'


def test_repeated_upload_is_deduplicated(client, admin, sample_png):
    first = upload(client, admin, sample_png)
    second = upload(client, admin, sample_png)
    assert first.status_code == second.status_code == 200
    assert first.json()['filename'] == second.json()['filename']
    assert second.json()['deduplicated'] is True
    files = [item for item in cms.UPLOAD_DIR.iterdir() if item.is_file()]
    assert len(files) == 1


def test_upload_rejects_wrong_signature(client, admin):
    response = upload(client, admin, b'this is not a png', filename='fake.png')
    assert response.status_code == 415


def test_upload_rejects_unknown_extension(client, admin, sample_png):
    response = upload(client, admin, sample_png, filename='payload.html', content_type='text/html')
    assert response.status_code == 415


def test_upload_sanitizes_path_traversal_filename(client, admin):
    data = b'\x89PNG\r\n\x1a\n' + b'path-test'
    response = upload(client, admin, data, filename='../../evil.png')
    assert response.status_code == 200, response.text
    name = response.json()['filename']
    assert '/' not in name and '\\' not in name and '..' not in name
    assert (cms.UPLOAD_DIR / name).is_file()
    assert not (cms.UPLOAD_DIR.parent / 'evil.png').exists()
    assert not (cms.UPLOAD_DIR / 'evil.png').exists()


@pytest.mark.parametrize('path', [
    '/api/media/..%2Fcms.sqlite3',
    '/api/media/%2e%2e%2f%2e%2e%2fetc%2fpasswd',
])
def test_media_rejects_path_traversal(client, path):
    assert client.get(path).status_code in (400, 404)


def test_media_missing_file_is_404(client):
    assert client.get('/api/media/does-not-exist.png').status_code == 404


def test_symlink_in_upload_directory_is_not_served(client, admin):
    link = cms.UPLOAD_DIR / 'database-link.png'
    try:
        os.symlink(cms.DB_PATH, link)
    except (OSError, NotImplementedError):
        pytest.skip('symbolic links are not available on this host')
    try:
        assert client.get('/api/media/database-link.png').status_code == 404
        scan = client.get('/api/admin/uploads/unused', headers=auth_headers(admin))
        assert scan.status_code == 200
        warnings = '\n'.join(scan.json()['warnings'])
        assert 'символическая' in warnings.lower()
    finally:
        link.unlink(missing_ok=True)


def test_upload_appears_as_unused_and_can_be_deleted(client, admin, sample_png):
    uploaded = upload(client, admin, sample_png).json()
    scan = client.get('/api/admin/uploads/unused', headers=auth_headers(admin))
    assert scan.status_code == 200
    files = [item['filename'] for item in scan.json()['files']]
    assert uploaded['filename'] in files

    response = client.post(
        '/api/admin/uploads/delete',
        json={'confirmation': 'DELETE', 'filenames': [uploaded['filename']]},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    assert response.json()['deleted_count'] == 1
    assert not (cms.UPLOAD_DIR / uploaded['filename']).exists()


def test_publication_uploads_are_scanned_as_used(client, admin):
    cover = upload_bytes(client, admin, 'publication-cover', 'publication-cover.png')
    content_ru = upload_bytes(client, admin, 'publication-ru', 'publication-ru.png')
    content_en = upload_bytes(client, admin, 'publication-en', 'publication-en.png')
    summary_ru = upload_bytes(
        client, admin, 'publication-summary-ru', 'publication-summary-ru.png'
    )
    summary_en = upload_bytes(
        client, admin, 'publication-summary-en', 'publication-summary-en.png'
    )
    draft = upload_bytes(client, admin, 'publication-draft', 'publication-draft.png')
    unused = upload_bytes(client, admin, 'publication-unused', 'publication-unused.png')

    create_publication(
        client, admin, 'publication-upload-scan',
        cover=cover['url'],
        content_ru=f'![RU-изображение]({content_ru["url"]})',
        content_en=f'![EN image]({content_en["url"]})',
        summary_ru=f'Ссылка на файл: {summary_ru["url"]}',
        summary_en=f'File link: {summary_en["url"]}',
    )
    create_publication(
        client, admin, 'publication-upload-scan-draft',
        status='draft',
        published_at=None,
        content_ru=f'![Черновик]({draft["url"]})',
    )

    scan = client.get('/api/admin/uploads/unused', headers=auth_headers(admin))
    assert scan.status_code == 200
    unused_names = {item['filename'] for item in scan.json()['files']}
    used_names = {
        cover['filename'], content_ru['filename'], content_en['filename'],
        summary_ru['filename'], summary_en['filename'], draft['filename'],
    }
    assert used_names.isdisjoint(unused_names)
    assert unused['filename'] in unused_names


def test_shared_publication_upload_stays_used_after_one_publication_deleted(client, admin):
    shared = upload_bytes(client, admin, 'publication-shared', 'publication-shared.png')
    create_publication(
        client, admin, 'publication-shared-one',
        content_ru=f'![Изображение]({shared["url"]})',
    )
    create_publication(
        client, admin, 'publication-shared-two',
        content_en=f'![Image]({shared["url"]})',
    )

    response = client.delete(
        '/api/admin/publications/publication-shared-one', headers=auth_headers(admin)
    )
    assert response.status_code == 200

    scan = client.get('/api/admin/uploads/unused', headers=auth_headers(admin))
    assert scan.status_code == 200
    unused_names = {item['filename'] for item in scan.json()['files']}
    assert shared['filename'] not in unused_names


def test_publication_used_upload_cannot_be_deleted(client, admin):
    cover = upload_bytes(client, admin, 'publication-protected', 'publication-protected.png')
    create_publication(
        client, admin, 'publication-protected-cover', cover=cover['url']
    )

    response = client.post(
        '/api/admin/uploads/delete',
        json={'confirmation': 'DELETE', 'filenames': [cover['filename']]},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200
    body = response.json()
    assert body['deleted_count'] == 0
    assert body['results'][0]['status'] == 'used'
    assert (cms.UPLOAD_DIR / cover['filename']).is_file()
