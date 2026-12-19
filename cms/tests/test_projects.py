import pytest

from conftest import auth_headers, project_payload


def test_create_and_list_project(client, admin):
    payload = project_payload('first-project')
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == 200, response.text
    assert response.json()['project']['id'] == 'first-project'

    listed = client.get('/api/admin/projects').json()
    assert [item['id'] for item in listed] == ['first-project']
    public = client.get('/api/projects').json()
    assert [item['id'] for item in public] == ['first-project']
    assert public[0]['readme'] == {'has_content': True}


def test_project_id_is_normalized_to_lowercase(client, admin):
    payload = project_payload('Mixed-Case')
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == 200
    assert response.json()['project']['id'] == 'mixed-case'


def test_project_list_order_preserves_rank_and_admin_order(client, admin):
    for project_id, rank in (
        ('project-b', 20),
        ('project-a', 10),
        ('project-c', 10),
    ):
        response = client.post(
            '/api/admin/projects',
            json=project_payload(project_id, rank=rank),
            headers=auth_headers(admin),
        )
        assert response.status_code == 200, response.text
    expected = ['project-a', 'project-c', 'project-b']
    public = client.get('/api/projects').json()
    admin_list = client.get('/api/admin/projects', headers=auth_headers(admin)).json()
    assert [item['id'] for item in public] == expected
    assert [item['id'] for item in admin_list] == expected


@pytest.mark.parametrize('overrides,status', [
    ({'id': 'a'}, 400),
    ({'id': '../escape'}, 400),
    ({'id': 'ok-id', 'title': ''}, 400),
    ({'id': 'ok-id', 'kind': 'missing-category'}, 400),
    ({'id': 'ok-id', 'owner': 'bad/owner'}, 400),
    ({'id': 'ok-id', 'repo': 'bad repo'}, 400),
    ({'id': 'ok-id', 'ru': 'not-an-object'}, 400),
    ({'id': 'ok-id', 'ru': {'facts': ['not-a-pair']}}, 400),
    ({'id': 'ok-id', 'title': 'T' * 301}, 413),
    ({'id': 'ok-id', 'readme': {'markdown': 'x' * 500_001}}, 413),
])
def test_project_validation_rejects_invalid_input(client, admin, overrides, status):
    payload = project_payload('valid-id')
    payload.update(overrides)
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == status, response.text


def test_duplicate_project_id_is_rejected_without_idempotency_key(client, admin):
    payload = project_payload('duplicate-id')
    headers = auth_headers(admin)
    assert client.post('/api/admin/projects', json=payload, headers=headers).status_code == 200
    response = client.post('/api/admin/projects', json=payload, headers=headers)
    assert response.status_code == 409
    assert len(client.get('/api/admin/projects').json()) == 1


def test_idempotency_key_prevents_duplicate_creation(client, admin):
    payload = project_payload('idempotent-project')
    headers = {**auth_headers(admin), 'Idempotency-Key': 'create-0123456789abcdef'}
    first = client.post('/api/admin/projects', json=payload, headers=headers)
    second = client.post('/api/admin/projects', json=payload, headers=headers)
    assert first.status_code == second.status_code == 200
    assert second.json()['project']['id'] == 'idempotent-project'
    assert len(client.get('/api/admin/projects').json()) == 1


def test_idempotency_key_reuse_with_different_body_is_rejected(client, admin):
    headers = {**auth_headers(admin), 'Idempotency-Key': 'create-fedcba9876543210'}
    assert client.post(
        '/api/admin/projects', json=project_payload('key-one'), headers=headers
    ).status_code == 200
    response = client.post(
        '/api/admin/projects', json=project_payload('key-two'), headers=headers
    )
    assert response.status_code == 409
    assert len(client.get('/api/admin/projects').json()) == 1


def test_idempotency_key_is_validated(client, admin):
    response = client.post(
        '/api/admin/projects', json=project_payload('bad-key'),
        headers={**auth_headers(admin), 'Idempotency-Key': '../bad key'},
    )
    assert response.status_code == 400


def test_large_readme_saves_above_old_one_megabyte_limit(client, admin):
    # Cyrillic characters are two bytes in UTF-8. Three 200k-character fields
    # produce a JSON body well above the old 1 MiB limit but below the new one.
    text = ('# Большой README\n\n' + 'я' * 200_000)
    payload = project_payload(
        'large-readme',
        readme={
            'markdown': text,
            'markdown_ru': text,
            'markdown_en': text,
            'source': 'manual',
            'status': 'manual',
        },
    )
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == 200, response.text
    detail = client.get('/api/admin/projects/large-readme').json()
    assert detail['readme']['markdown_ru'] == text
    assert len(detail['readme']['markdown_ru']) > 200_000


def test_readme_whitespace_is_preserved_exactly(client, admin):
    text = '\n\n# Title\n\n```\ncode\n```\n\n'
    payload = project_payload(
        'readme-whitespace',
        readme={'markdown': text, 'markdown_ru': text, 'markdown_en': text},
    )
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == 200, response.text
    detail = client.get('/api/admin/projects/readme-whitespace').json()
    assert detail['readme']['markdown'] == text
    assert detail['readme']['markdown_ru'] == text


def test_large_release_notes_are_saved(client, admin):
    notes = '\n\n' + ('Примечание к релизу. ' * 2_000) + '\n\n'  # ~40k characters
    payload = project_payload(
        'release-notes',
        downloads=[{
            'name': 'build.zip',
            'version': '1.0',
            'file': '/api/media/abc-build.zip',
            'notes_ru': notes,
            'notes_en': notes,
        }],
    )
    response = client.post('/api/admin/projects', json=payload, headers=auth_headers(admin))
    assert response.status_code == 200, response.text
    detail = client.get('/api/admin/projects/release-notes').json()
    assert detail['downloads'][0]['notes_ru'] == notes
    assert len(detail['downloads'][0]['notes_ru']) > 30_000


def test_save_project_keeps_readme_when_omitted(client, admin):
    payload = project_payload('keep-readme')
    assert client.post('/api/admin/projects', json=payload, headers=auth_headers(admin)).status_code == 200
    updated = project_payload('keep-readme', title='Updated title')
    updated.pop('readme')
    response = client.put(
        '/api/admin/projects/keep-readme', json=updated, headers=auth_headers(admin)
    )
    assert response.status_code == 200, response.text
    detail = client.get('/api/admin/projects/keep-readme').json()
    assert detail['title'] == 'Updated title'
    assert detail['readme']['markdown_ru'] == '# Демо\n'


def test_readme_endpoint_saves_large_text_and_preserves_whitespace(client, admin):
    assert client.post(
        '/api/admin/projects', json=project_payload('readme-endpoint'), headers=auth_headers(admin)
    ).status_code == 200
    text = '\n# Endpoint README\n\n' + 'я' * 250_000 + '\n'
    response = client.put(
        '/api/admin/projects/readme-endpoint/readme',
        json={'markdown_ru': text, 'markdown_en': '# EN'},
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    detail = client.get('/api/admin/projects/readme-endpoint').json()
    assert detail['readme']['markdown_ru'] == text
    # The shared markdown field follows the supplied RU text when omitted.
    assert detail['readme']['markdown'] == text
    assert detail['readme']['source'] == 'manual'


def test_project_id_mismatch_is_rejected(client, admin):
    payload = project_payload('correct-id')
    response = client.put(
        '/api/admin/projects/other-id', json=payload, headers=auth_headers(admin)
    )
    assert response.status_code == 400
    assert 'mismatch' in response.json()['detail'].lower()


def test_public_project_does_not_expose_readme_markdown(client, admin):
    client.post(
        '/api/admin/projects',
        json=project_payload('private-readme', readme={'markdown': '# secret'}),
        headers=auth_headers(admin),
    )
    public = client.get('/api/projects').json()
    assert public[0]['readme'] == {'has_content': True}
    assert 'markdown' not in public[0]['readme']
