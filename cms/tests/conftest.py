import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from argon2 import PasswordHasher

CMS_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = CMS_ROOT.parent
TEST_PASSWORD = 'correct-horse-battery-staple-2026'

_DATA_ROOT = Path(tempfile.mkdtemp(prefix='stakanyash-cms-tests-'))
atexit.register(shutil.rmtree, _DATA_ROOT, ignore_errors=True)

os.environ.update({
    'CMS_DB': str(_DATA_ROOT / 'cms.sqlite3'),
    'CMS_UPLOAD_DIR': str(_DATA_ROOT / 'uploads'),
    'CMS_BACKUP_DIR': str(_DATA_ROOT / 'backups'),
    'CMS_SITE_DIR': str(PROJECT_ROOT / 'www'),
    'CMS_ALLOWED_HOSTS': 'testserver,localhost,127.0.0.1',
    'CMS_COOKIE_SECURE': 'false',
    'CMS_ADMIN_PASSWORD_HASH': PasswordHasher(
        time_cost=3, memory_cost=65536, parallelism=1
    ).hash(TEST_PASSWORD),
    'CMS_README_SYNC_HOURS': '8760',
    'CMS_BACKUP_INTERVAL_HOURS': '0',
    'CMS_MAX_JSON_MB': '8',
    'CMS_MAX_README_MB': '8',
    'CMS_TRUST_PROXY': 'false',
})

sys.path.insert(0, str(CMS_ROOT))
import app.main as cms  # noqa: E402


def _remove_children(directory: Path):
    if not directory.exists():
        return
    for child in list(directory.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass


@pytest.fixture(scope='session')
def client():
    from fastapi.testclient import TestClient

    with TestClient(cms.app, base_url='http://testserver') as test_client:
        test_client.headers.update({'Origin': 'http://testserver'})
        yield test_client


@pytest.fixture(autouse=True)
def reset_state(client):
    cms.RESTORE_IN_PROGRESS.clear()
    with cms._RELEASE_JOB_LOCK:
        cms._RELEASE_JOBS.clear()
    with cms.db_write() as con:
        for table in ('projects', 'sessions', 'login_attempts', 'idempotency',
                      'visual_documents', 'visual_versions', 'publication_tag_links',
                      'publications', 'publication_tags', 'publication_categories'):
            con.execute(f'DELETE FROM {table}')
        con.execute('DELETE FROM categories')
        default_categories = [
            ('tool', 'Инструмент', 'Tool', 10),
            ('software', 'Программа', 'Software', 20),
            ('mod', 'Модификация', 'Mod', 30),
            ('game', 'Игра', 'Game', 40),
        ]
        con.executemany(
            'INSERT INTO categories(tag,name_ru,name_en,sort_order) VALUES(?,?,?,?)',
            default_categories,
        )
        con.executemany(
            'INSERT INTO publication_categories(slug,name_ru,name_en,sort_order,created_at) '
            'VALUES(?,?,?,?,?)',
            [(slug, name_ru, name_en, order, '2026-01-01T00:00:00+00:00')
             for slug, name_ru, name_en, order in cms.DEFAULT_PUBLICATION_CATEGORIES],
        )
        con.execute('DELETE FROM app_meta')
        con.execute("INSERT INTO app_meta(key,value) VALUES('maintenance_enabled','0')")
        con.execute("INSERT INTO app_meta(key,value) VALUES('maintenance_message','Maintenance')")
        con.execute('UPDATE login_guard SET failures=0, locked_until=0')
    _remove_children(cms.UPLOAD_DIR)
    _remove_children(cms.BACKUP_DIR)
    _remove_children(cms.GENERATED_SITE_DIR)
    cms.RESTORE_MARKER.unlink(missing_ok=True)
    for pattern in ('*.pre-restore-*', 'cms-restore-*', 'cms-backup-*'):
        for item in cms.DB_PATH.parent.glob(pattern):
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
    for item in (cms.UPLOAD_DIR.parent.glob('uploads.pre-restore-*')
                 if cms.UPLOAD_DIR.parent.exists() else []):
        shutil.rmtree(item, ignore_errors=True)
    yield


def login(client, password=TEST_PASSWORD):
    response = client.post('/api/admin/login', json={'password': password})
    assert response.status_code == 200, response.text
    return response.json()['csrf']


@pytest.fixture
def admin(client):
    return login(client)


def auth_headers(csrf):
    return {'X-CSRF-Token': csrf}


def project_payload(project_id='demo-project', **overrides):
    payload = {
        'id': project_id,
        'title': 'Demo project',
        'kind': 'tool',
        'owner': 'octocat',
        'repo': 'hello-world',
        'published': True,
        'rank': 10,
        'ru': {'short': 'Кратко', 'body': 'Описание'},
        'en': {'short': 'Short', 'body': 'Description'},
        'gallery': [],
        'downloads': [],
        'participants': [],
        'developers': [],
        'readme': {
            'markdown': '# Demo\n',
            'markdown_ru': '# Демо\n',
            'markdown_en': '# Demo\n',
            'source': 'manual',
            'status': 'manual',
        },
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def create_project(client, admin):
    def _create(project_id='demo-project', **overrides):
        payload = project_payload(project_id, **overrides)
        response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
        assert response.status_code == 200, response.text
        return payload
    return _create


@pytest.fixture
def sample_png():
    # Signature is enough for the CMS upload signature check; the bytes are not decoded.
    return b'\x89PNG\r\n\x1a\n' + b'0' * 32
