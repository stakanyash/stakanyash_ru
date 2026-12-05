import asyncio
import time

import httpx
import pytest
from fastapi import HTTPException

from conftest import auth_headers, project_payload
from app import main as cms

RELEASE_URL = (
    'https://github.com/stakanyash/demo/releases/download/v1.2.3/'
    'stakanyash-demo-1.2.3.bin'
)


class SlowStream(httpx.AsyncByteStream):
    def __init__(self, parts, delay=0.05):
        self.parts = parts
        self.delay = delay

    async def __aiter__(self):
        for part in self.parts:
            yield part
            await asyncio.sleep(self.delay)


def install_transport(monkeypatch, handler):
    async def public_host(host):
        return None

    monkeypatch.setattr(cms, '_assert_public_release_host', public_host)
    monkeypatch.setattr(cms, 'RELEASE_DOWNLOAD_TRANSPORT', httpx.MockTransport(handler))


def wait_for_job(client, csrf, job_id, timeout=15):
    deadline = time.time() + timeout
    observed = []
    while time.time() < deadline:
        response = client.get(
            f'/api/admin/releases/download/{job_id}', headers=auth_headers(csrf)
        )
        assert response.status_code == 200, response.text
        job = response.json()
        observed.append(job)
        if job['state'] in ('done', 'error'):
            return job, observed
        time.sleep(0.02)
    raise AssertionError(f'Download job did not finish: {observed[-3:]}')


@pytest.mark.parametrize('url', [
    'http://github.com/stakanyash/demo/releases/download/v1/file.zip',
    'https://localhost/stakanyash/demo/releases/download/v1/file.zip',
    'https://127.0.0.1/stakanyash/demo/releases/download/v1/file.zip',
    'https://github.com/stakanyash/demo/releases/tag/v1',
    'https://github.com/stakanyash/demo/releases/download/v1/../file.zip',
    'https://objects.githubusercontent.com/some/file.zip',
    'https://github.com/stakanyash/demo/releases/download/v1/file.html',
    'not-a-url',
])
def test_release_url_rejects_unsafe_or_non_github_sources(url):
    with pytest.raises(HTTPException) as raised:
        cms.validate_release_download_url(url)
    assert raised.value.status_code in (400, 415)


def test_release_url_accepts_direct_github_release_file():
    assert cms.validate_release_download_url(RELEASE_URL) == RELEASE_URL


def test_admin_has_release_download_controls(client, admin):
    page = client.get('/admin').text
    assert 'data-release-url' in page
    assert 'data-release-start' in page
    assert 'data-release-progress' in page
    assert 'release-indeterminate' in page
    assert '/api/admin/releases/download' in page


def test_release_download_rejects_loopback_resolution():
    with pytest.raises(cms.ReleaseDownloadError):
        asyncio.run(cms._assert_public_release_host('127.0.0.1'))


def test_release_download_requires_auth_csrf_and_origin(client, admin):
    client.cookies.clear()
    assert client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL}
    ).status_code == 401
    client.cookies.clear()
    from conftest import login

    csrf = login(client)
    assert client.post(
        '/api/admin/releases/download',
        json={'url': RELEASE_URL},
        headers={**auth_headers(csrf), 'Origin': 'https://evil.example'},
    ).status_code == 403
    assert client.get(
        '/api/admin/releases/download/' + '0' * 32, headers=auth_headers(csrf)
    ).status_code == 404


def test_server_side_download_reports_real_progress_and_is_atomic(client, admin, monkeypatch):
    data = b'0123456789' * 100
    parts = [data[index:index + 100] for index in range(0, len(data), 100)]
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={'Content-Length': str(len(data))},
            stream=SlowStream(parts, delay=0.08),
        ),
    )

    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    job_id = response.json()['job_id']

    job, observed = wait_for_job(client, admin, job_id)
    assert job['state'] == 'done', job
    assert job['percent'] == 100
    assert job['bytes_received'] == len(data)
    assert job['total_bytes'] == len(data)
    assert job['sha256'] == cms.hashlib.sha256(data).hexdigest()
    assert job['file_url'].startswith('/api/media/')
    assert any(
        item['state'] == 'downloading' and 0 < item['bytes_received'] < len(data)
        for item in observed
    ), observed
    assert any(
        item['state'] == 'downloading' and item['percent'] is not None
        and 0 < item['percent'] < 100
        for item in observed
    ), observed

    downloaded = client.get(job['file_url'])
    assert downloaded.status_code == 200
    assert downloaded.content == data
    temp_dir = cms._release_temp_dir(create=False)
    assert not list(temp_dir.glob('*.part'))
    final_path = cms.UPLOAD_DIR / job['file_url'].rsplit('/', 1)[-1]
    assert final_path.is_file() and final_path.stat().st_size == len(data)


def test_server_side_download_with_unknown_size_has_no_fake_percent(client, admin, monkeypatch):
    data = b'x' * 600
    parts = [data[index:index + 100] for index in range(0, len(data), 100)]
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(200, stream=SlowStream(parts, delay=0.08)),
    )
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    job, observed = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'done', job
    assert job['total_bytes'] is None
    assert job['percent'] == 100
    assert job['bytes_received'] == len(data)
    assert all(
        item['percent'] is None for item in observed if item['state'] != 'finalizing'
        and item['state'] != 'done'
    ), observed


def test_download_http_error_leaves_no_partial_file(client, admin, monkeypatch):
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(404, json={'message': 'not found'}),
    )
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'error'
    assert '404' in job['error']
    assert job['file_url'] is None
    temp_dir = cms._release_temp_dir(create=False)
    assert not list(temp_dir.glob('*.part'))


def test_truncated_download_is_rejected(client, admin, monkeypatch):
    data = b'y' * 300
    total = len(data) + 50
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={'Content-Length': str(total)},
            stream=SlowStream([data], delay=0.01),
        ),
    )
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'error'
    assert 'не полностью' in job['error']
    temp_dir = cms._release_temp_dir(create=False)
    assert not list(temp_dir.glob('*.part'))


class BrokenStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'partial '
        raise httpx.ReadError('connection reset by peer')


def test_interrupted_connection_leaves_no_partial_file(client, admin, monkeypatch):
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={'Content-Length': '500'},
            stream=BrokenStream(),
        ),
    )
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'error'
    assert 'Соединение' in job['error']
    assert job['file_url'] is None
    temp_dir = cms._release_temp_dir(create=False)
    assert not list(temp_dir.glob('*.part'))


def test_github_asset_redirect_is_followed(client, admin, monkeypatch):
    data = b'redirected payload'
    asset_url = 'https://release-assets.githubusercontent.com/github-production-release-asset/x/file.bin'
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if str(request.url) == RELEASE_URL:
            return httpx.Response(302, headers={'Location': asset_url})
        return httpx.Response(
            200,
            headers={'Content-Length': str(len(data))},
            stream=SlowStream([data], delay=0.01),
        )

    install_transport(monkeypatch, handler)
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'done', job
    assert requests == [RELEASE_URL, asset_url]
    assert client.get(job['file_url']).content == data


def test_redirect_to_untrusted_host_is_rejected(client, admin, monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={'Location': 'https://evil.example/file.zip'})

    install_transport(monkeypatch, handler)
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'error'
    assert 'недопустимый' in job['error']
    assert job['file_url'] is None


def test_repeated_download_does_not_overwrite_existing_file(client, admin, monkeypatch):
    data = b'z' * 400
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={'Content-Length': str(len(data))},
            stream=SlowStream([data], delay=0.01),
        ),
    )
    results = []
    for _ in range(2):
        response = client.post(
            '/api/admin/releases/download', json={'url': RELEASE_URL},
            headers=auth_headers(admin),
        )
        assert response.status_code == 200, response.text
        job, _ = wait_for_job(client, admin, response.json()['job_id'])
        assert job['state'] == 'done', job
        results.append(job)
    assert results[0]['file_url'] == results[1]['file_url']
    final_name = results[0]['file_url'].rsplit('/', 1)[-1]
    matching = list(cms.UPLOAD_DIR.glob('*' + final_name.split('-', 1)[-1]))
    assert len(matching) == 1
    assert client.get(results[0]['file_url']).content == data


def test_downloaded_file_can_be_attached_to_release_and_is_public(client, admin, monkeypatch):
    data = b'release payload'
    install_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            headers={'Content-Length': str(len(data))},
            stream=SlowStream([data], delay=0.01),
        ),
    )
    response = client.post(
        '/api/admin/releases/download', json={'url': RELEASE_URL},
        headers=auth_headers(admin),
    )
    job, _ = wait_for_job(client, admin, response.json()['job_id'])
    assert job['state'] == 'done'
    payload = project_payload(
        'release-project',
        downloads=[{
            'version': '1.2.3',
            'name': 'Demo release',
            'platform': 'Windows',
            'size': '16 B',
            'date': '2026-11-29',
            'file': job['file_url'],
            'notes_ru': 'Заметки',
            'notes_en': 'Notes',
        }],
    )
    assert client.post(
        '/api/admin/projects', json=payload, headers=auth_headers(admin)
    ).status_code == 200
    projects = client.get('/api/projects').json()
    project = next(item for item in projects if item['id'] == 'release-project')
    assert project['downloads'][0]['file'] == job['file_url']
    assert client.get(job['file_url']).content == data
