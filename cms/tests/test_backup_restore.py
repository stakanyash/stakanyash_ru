import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import warnings
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from conftest import auth_headers, project_payload
from app import main as cms


def seed(client, csrf, sample_png, project_id='backup-project'):
    payload = project_payload(project_id)
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(csrf))
    assert response.status_code == 200, response.text
    uploaded = client.post(
        '/api/admin/upload',
        files={'file': ('cover.png', sample_png, 'image/png')},
        headers=auth_headers(csrf),
    )
    assert uploaded.status_code == 200, uploaded.text
    return payload, uploaded.json()


def download_backup(client, csrf):
    response = client.get('/api/admin/backup', headers=auth_headers(csrf))
    assert response.status_code == 200, response.text
    assert response.headers['content-type'] == 'application/zip'
    return response.content


def restore(client, csrf, archive_bytes, confirmation='RESTORE'):
    return client.post(
        '/api/admin/restore',
        files={'file': ('backup.zip', archive_bytes, 'application/zip')},
        data={'confirmation': confirmation},
        headers=auth_headers(csrf),
    )


def build_zip(members, symlinks=(), duplicates=()):
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in members:
                archive.writestr(name, data)
            for name in symlinks:
                info = zipfile.ZipInfo(name)
                info.external_attr = 0o120777 << 16
                archive.writestr(info, b'target')
            for name, data in duplicates:
                archive.writestr(name, data)
    return buffer.getvalue()


def members_of(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_backup_contains_manifest_checksums_and_uploads(client, admin, sample_png):
    _, uploaded = seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert {'cms.sqlite3', 'manifest.json'} <= names
        assert f'uploads/{uploaded["filename"]}' in names
        manifest = json.loads(archive.read('manifest.json'))
        import hashlib
        assert manifest['database']['sha256'] == hashlib.sha256(archive.read('cms.sqlite3')).hexdigest()
        upload_meta = {item['name']: item for item in manifest['uploads']}
        assert upload_meta[uploaded['filename']]['sha256'] == uploaded['sha256']


def test_backup_restore_round_trip(client, admin, sample_png):
    _, uploaded = seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)

    assert client.post(
        '/api/admin/projects',
        json=project_payload('temporary-project'),
        headers=auth_headers(admin),
    ).status_code == 200
    assert len(client.get('/api/admin/projects').json()) == 2

    response = restore(client, admin, archive_bytes)
    assert response.status_code == 200, response.text
    assert response.json()['ok'] is True
    # Restore revokes every session.
    assert client.get('/api/admin/projects').status_code == 401

    from conftest import login
    csrf = login(client)
    listed = client.get('/api/admin/projects').json()
    assert [item['id'] for item in listed] == ['backup-project']
    assert client.get(uploaded['url']).status_code == 200
    assert list(cms.DB_PATH.parent.glob('*.pre-restore-*'))


def test_restore_test_copy_is_isolated(client, admin, sample_png):
    seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    work = Path(tempfile.mkdtemp(prefix='cms-test-copy-', dir=str(cms.DB_PATH.parent)))
    try:
        copy = work / 'backup.zip'
        copy.write_bytes(archive_bytes)
        staging = work / 'staging'
        staging.mkdir()
        staged_db, staged_uploads = cms._restore_archive_to_staging(copy, staging)
        cms._validate_restore_database(staged_db)
        with sqlite3.connect(staged_db) as con:
            count = con.execute('SELECT COUNT(*) FROM projects').fetchone()[0]
        assert count == 1
        assert any(item.is_file() for item in staged_uploads.iterdir())
        # The live database is untouched by the test restore.
        with cms.db_conn() as con:
            live_count = con.execute('SELECT COUNT(*) FROM projects').fetchone()[0]
        assert live_count == 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize('member', ['../evil.txt', '/tmp/evil.txt', 'uploads/../../evil.txt'])
def test_restore_rejects_path_traversal(client, admin, sample_png, member):
    seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    db_bytes = members_of(archive_bytes)['cms.sqlite3']
    malicious = build_zip([('cms.sqlite3', db_bytes), (member, b'evil')])
    response = restore(client, admin, malicious)
    assert response.status_code == 400, response.text
    assert not (cms.DB_PATH.parent / 'evil.txt').exists()
    assert not (cms.UPLOAD_DIR.parent / 'evil.txt').exists()
    assert not cms.RESTORE_IN_PROGRESS.is_set()


def test_restore_rejects_symlink_entries(client, admin, sample_png):
    seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    db_bytes = members_of(archive_bytes)['cms.sqlite3']
    malicious = build_zip([('cms.sqlite3', db_bytes)], symlinks=['uploads/link'])
    response = restore(client, admin, malicious)
    assert response.status_code == 400
    assert 'Символические' in response.json()['detail'] or 'символические' in response.json()['detail'].lower()


def test_restore_rejects_duplicate_entries(client, admin, sample_png):
    seed(client, admin, sample_png)
    db_bytes = members_of(download_backup(client, admin))['cms.sqlite3']
    malicious = build_zip([('cms.sqlite3', db_bytes)], duplicates=[('cms.sqlite3', db_bytes)])
    response = restore(client, admin, malicious)
    assert response.status_code == 400


def test_restore_rejects_unknown_entries(client, admin, sample_png):
    seed(client, admin, sample_png)
    db_bytes = members_of(download_backup(client, admin))['cms.sqlite3']
    malicious = build_zip([('cms.sqlite3', db_bytes), ('payload.bin', b'x')])
    response = restore(client, admin, malicious)
    assert response.status_code == 400


def test_restore_rejects_manifest_checksum_mismatch(client, admin, sample_png):
    seed(client, admin, sample_png)
    members = members_of(download_backup(client, admin))
    manifest = json.loads(members.pop('manifest.json'))
    manifest['database']['sha256'] = '0' * 64
    members['manifest.json'] = json.dumps(manifest).encode()
    response = restore(client, admin, build_zip(list(members.items())))
    assert response.status_code == 400
    assert 'Контрольная сумма' in response.json()['detail']


def test_restore_rejects_corrupt_database(client, admin):
    response = restore(
        client, admin,
        build_zip([('cms.sqlite3', b'this is not a sqlite database')]),
    )
    assert response.status_code == 400
    assert 'повреждена' in response.json()['detail'].lower()


def test_restore_requires_confirmation_and_csrf(client, admin, sample_png):
    seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    response = restore(client, admin, archive_bytes, confirmation='nope')
    assert response.status_code == 400
    response = client.post(
        '/api/admin/restore',
        files={'file': ('backup.zip', archive_bytes, 'application/zip')},
        data={'confirmation': 'RESTORE'},
    )
    assert response.status_code == 403


def test_restore_rejects_concurrent_request(client, admin, sample_png):
    seed(client, admin, sample_png)
    archive_bytes = download_backup(client, admin)
    assert cms.RESTORE_REQUEST_LOCK.acquire(blocking=False)
    try:
        response = restore(client, admin, archive_bytes)
        assert response.status_code == 409
        assert 'уже выполняется' in response.json()['detail']
    finally:
        cms.RESTORE_REQUEST_LOCK.release()


def test_automatic_backup_creates_verified_archive(client, admin, sample_png):
    seed(client, admin, sample_png)
    created = cms.create_automatic_backup()
    assert created is not None and created.is_file()
    assert created.parent == cms.BACKUP_DIR
    assert cms._backup_files()[0] == created
    with zipfile.ZipFile(created) as archive:
        assert archive.testzip() is None
        assert 'manifest.json' in archive.namelist()
    work = Path(tempfile.mkdtemp(prefix='cms-verify-', dir=str(cms.DB_PATH.parent)))
    try:
        cms._verify_backup_archive(created, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_automatic_backup_skips_during_restore(client, admin, sample_png):
    seed(client, admin, sample_png)
    cms.RESTORE_IN_PROGRESS.set()
    try:
        assert cms.create_automatic_backup() is None
    finally:
        cms.RESTORE_IN_PROGRESS.clear()


def test_backup_retention_limits_count_and_age(client, admin, sample_png):
    seed(client, admin, sample_png)
    cms.create_automatic_backup()
    now = time.time()
    for index in range(10):
        item = cms.BACKUP_DIR / f'cms-backup-2026010{index}T00000{index}Z-{index:08x}.zip'
        item.write_bytes(b'fake')
        os.utime(item, (now - 86400 * (index + 1),) * 2)
    cms._prune_backups()
    remaining = cms._backup_files()
    assert len(remaining) <= cms.BACKUP_KEEP

    old = cms.BACKUP_DIR / 'cms-backup-20250101T000000Z-deadbeef.zip'
    old.write_bytes(b'old')
    os.utime(old, (now - (cms.BACKUP_MAX_AGE_DAYS + 1) * 86400,) * 2)
    cms._prune_backups()
    assert not old.exists()


def test_verify_rejects_non_zip(client):
    work = Path(tempfile.mkdtemp(prefix='cms-verify-', dir=str(cms.DB_PATH.parent)))
    try:
        bad = Path(work) / 'bad.zip'
        bad.write_bytes(b'not a zip')
        with pytest.raises(HTTPException) as error:
            cms._verify_backup_archive(bad, Path(work) / 'verify')
        assert error.value.status_code == 400
    finally:
        shutil.rmtree(work, ignore_errors=True)
