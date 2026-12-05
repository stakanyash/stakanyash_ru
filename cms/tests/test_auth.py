import pytest

from conftest import auth_headers, project_payload


def test_health_is_public(client):
    response = client.get('/health')
    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}


def test_admin_api_requires_session(client):
    for path in ('/api/admin/projects', '/api/admin/settings', '/api/admin/session'):
        response = client.get(path)
        assert response.status_code == 200 if path.endswith('/session') else 401
    assert client.get('/api/admin/projects').json()['detail'] == 'Authentication required'


def test_login_sets_httponly_session_cookie(client):
    response = client.post('/api/admin/login', json={'password': 'correct-horse-battery-staple-2026'})
    assert response.status_code == 200
    assert response.json()['authenticated'] is True
    cookie = response.headers['set-cookie'].lower()
    assert 'httponly' in cookie
    assert 'samesite=lax' in cookie
    assert 'path=/' in cookie

    session = client.get('/api/admin/session')
    assert session.status_code == 200
    data = session.json()
    assert data['authenticated'] is True
    assert data['csrf']


def test_wrong_password_is_rejected(client):
    response = client.post('/api/admin/login', json={'password': 'wrong-password'})
    assert response.status_code == 401
    assert 'set-cookie' not in response.headers
    assert client.get('/api/admin/session').json() == {'authenticated': False}


def test_csrf_token_is_required_for_mutations(client, admin):
    payload = project_payload('csrf-project')
    response = client.post('/api/admin/projects', json=payload)
    assert response.status_code == 403
    assert 'CSRF' in response.json()['detail']

    response = client.post(
        '/api/admin/projects', json=payload,
        headers={'X-CSRF-Token': 'not-' + admin},
    )
    assert response.status_code == 403


def test_cross_origin_mutation_is_rejected(client, admin):
    payload = project_payload('origin-project')
    response = client.post(
        '/api/admin/projects', json=payload,
        headers={**auth_headers(admin), 'Origin': 'https://evil.example'},
    )
    assert response.status_code == 403
    assert 'Cross-origin' in response.json()['detail']


def test_missing_origin_is_rejected(client, admin):
    response = client.post(
        '/api/admin/projects', json=project_payload('no-origin'),
        headers={**auth_headers(admin), 'Origin': ''},
    )
    assert response.status_code == 403
    assert 'Origin header' in response.json()['detail']


def test_untrusted_host_is_rejected(client):
    response = client.get('/health', headers={'Host': 'evil.example'})
    assert response.status_code == 400


def test_login_throttling_locks_client_ip(client):
    for _ in range(5):
        assert client.post('/api/admin/login', json={'password': 'wrong'}).status_code == 401
    locked = client.post('/api/admin/login', json={'password': 'wrong'})
    assert locked.status_code == 429
    # The correct password must not bypass an active lock either.
    blocked = client.post(
        '/api/admin/login', json={'password': 'correct-horse-battery-staple-2026'}
    )
    assert blocked.status_code == 429


def test_logout_invalidates_session(client, admin):
    response = client.post('/api/admin/logout', headers=auth_headers(admin))
    assert response.status_code == 200
    assert client.get('/api/admin/projects').status_code == 401


def test_expired_session_is_rejected(client, admin):
    import time

    from app import main as cms

    with cms.db_write() as con:
        con.execute('UPDATE sessions SET expires_at=?', (int(time.time()) - 1,))
    assert client.get('/api/admin/projects').status_code == 401
    assert client.get('/api/admin/session').json() == {'authenticated': False}


def test_login_body_limits(client):
    response = client.post(
        '/api/admin/login',
        content=b'{"password":"' + b'x' * (20 * 1024) + b'"}',
        headers={'Content-Type': 'application/json'},
    )
    assert response.status_code == 413
