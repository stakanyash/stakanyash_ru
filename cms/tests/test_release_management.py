import json

import app.main as cms
from conftest import auth_headers, project_payload

PUBLICATION_KEYS = (
    'slug', 'title_ru', 'title_en', 'summary_ru', 'summary_en',
    'content_ru', 'content_en', 'category_slug', 'project_id', 'cover',
    'status', 'published_at', 'tags',
)


def release(version, **overrides):
    item = {
        'version': version,
        'name': f'Build {version}',
        'file': f'/api/media/{version}.zip',
    }
    item.update(overrides)
    return item


def create_project(client, admin, project_id='release-project', **overrides):
    payload = project_payload(project_id, **overrides)
    response = client.post(
        '/api/admin/projects', json=payload, headers=auth_headers(admin)
    )
    assert response.status_code == 200, response.text
    return response.json()['project']


def update_project(client, admin, project_id='release-project', **overrides):
    payload = project_payload(project_id, **overrides)
    response = client.put(
        f'/api/admin/projects/{project_id}', json=payload,
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    return response.json()['project']


def create_publication(client, admin, slug, *, status='published',
                       title_ru='Публикация', title_en='Publication'):
    response = client.post(
        '/api/admin/publications',
        json={
            'slug': slug,
            'title_ru': title_ru,
            'title_en': title_en,
            'summary_ru': 'Кратко',
            'summary_en': 'Summary',
            'content_ru': '# Текст\n\nОписание.',
            'content_en': '# Text\n\nDescription.',
            'category_slug': 'notes',
            'project_id': '',
            'cover': '',
            'status': status,
            'published_at': None if status == 'draft' else '2025-12-01T10:00:00+00:00',
            'tags': [],
        },
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    return response.json()


def update_publication(client, admin, publication_slug, **changes):
    detail = client.get(
        f'/api/admin/publications/{publication_slug}', headers=auth_headers(admin)
    ).json()
    payload = {key: detail.get(key) for key in PUBLICATION_KEYS}
    payload['tags'] = detail.get('tags', [])
    payload.update(changes)
    response = client.put(
        f'/api/admin/publications/{publication_slug}', json=payload,
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    return response.json()


def public_project(client, project_id='release-project'):
    projects = client.get('/api/projects').json()
    return next(item for item in projects if item['id'] == project_id)


def public_releases(client, project_id='release-project'):
    return public_project(client, project_id)['downloads']


def test_public_releases_sort_by_numeric_version_components(client, admin):
    create_project(
        client, admin,
        release_sort='version',
        downloads=[
            release('1.3.2'), release('1.3.10'), release('1.3.9'),
            release('2.0.0'), release('1.10.0'), release('v1.3.11'),
            release('1.4.0'), release('1.4.0-beta'),
            release('Beta 2'), release('Beta 10'),
        ],
    )
    assert [item['version'] for item in public_releases(client)] == [
        '2.0.0', '1.10.0', '1.4.0', '1.4.0-beta', 'v1.3.11', '1.3.10',
        '1.3.9', '1.3.2', 'Beta 10', 'Beta 2',
    ]


def test_legacy_project_without_sort_mode_uses_version_sort(client, admin):
    create_project(
        client, admin,
        downloads=[release('1.3.2'), release('1.3.10'), release('1.3.9')],
    )
    with cms.db_write() as con:
        row = con.execute(
            'SELECT payload FROM projects WHERE id=?', ('release-project',)
        ).fetchone()
        payload = json.loads(row['payload'])
        payload.pop('release_sort', None)
        con.execute(
            'UPDATE projects SET payload=? WHERE id=?',
            (json.dumps(payload, ensure_ascii=False), 'release-project'),
        )
    assert [item['version'] for item in public_releases(client)] == [
        '1.3.10', '1.3.9', '1.3.2',
    ]


def test_public_releases_sort_by_date_and_keep_stored_dates(client, admin):
    downloads = [
        release('old', date='2024-01-01'),
        release('latest', date='2025-12-31'),
        release('empty', date=''),
        release('february', date='2025-02-01'),
        release('invalid', date='not-a-date'),
        release('legacy-format', date='04.12.2025'),
    ]
    create_project(client, admin, release_sort='date', downloads=downloads)
    assert [item['version'] for item in public_releases(client)] == [
        'latest', 'legacy-format', 'february', 'old', 'empty', 'invalid',
    ]
    stored = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    assert [item['date'] for item in stored['downloads']] == [
        '2024-01-01', '2025-12-31', '', '2025-02-01', 'not-a-date',
        '04.12.2025',
    ]


def test_public_releases_sort_by_extended_date_formats(client, admin):
    create_project(
        client, admin,
        release_sort='date',
        downloads=[
            release('year', date='2024'),
            release('month', date='2025-02'),
            release('slash', date='2025/03/01'),
            release('dot', date='31.12.2025'),
            release('iso-time', date='2025-01-01T12:00:00+00:00'),
        ],
    )
    assert [item['version'] for item in public_releases(client)] == [
        'dot', 'slash', 'month', 'iso-time', 'year',
    ]


def test_manual_release_order_survives_reload_and_update(client, admin):
    create_project(
        client, admin,
        release_sort='manual',
        downloads=[
            release('one', order=2), release('two', order=0),
            release('three', order=1),
        ],
    )
    assert [item['version'] for item in public_releases(client)] == [
        'two', 'three', 'one',
    ]
    stored = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    assert [item['version'] for item in stored['downloads']] == [
        'one', 'two', 'three',
    ]
    assert [item['order'] for item in stored['downloads']] == [2, 0, 1]

    update_project(
        client, admin,
        release_sort='manual',
        downloads=[
            release('one', order=1), release('two', order=2),
            release('three', order=0),
        ],
    )
    assert [item['version'] for item in public_releases(client)] == [
        'three', 'one', 'two',
    ]


def test_sort_mode_is_preserved_when_old_client_omits_it(client, admin):
    create_project(
        client, admin, release_sort='manual',
        downloads=[release('one', order=1), release('two', order=0)],
    )
    payload = project_payload(
        'release-project',
        downloads=[release('one', order=1), release('two', order=0)],
    )
    assert 'release_sort' not in payload
    response = client.put(
        '/api/admin/projects/release-project', json=payload,
        headers=auth_headers(admin),
    )
    assert response.status_code == 200, response.text
    detail = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    assert detail['release_sort'] == 'manual'
    assert [item['version'] for item in public_releases(client)] == ['two', 'one']


def test_public_release_link_only_for_published_publication(client, admin):
    draft = create_publication(client, admin, 'release-notes-draft', status='draft')
    published = create_publication(
        client, admin, 'release-notes', status='published',
        title_ru='Заметки о релизе', title_en='Release notes',
    )
    create_project(
        client, admin,
        downloads=[
            release('1.0', publication_slug=draft['slug']),
            release('2.0', publication_slug=published['slug']),
        ],
    )
    releases = {item['version']: item for item in public_releases(client)}
    assert 'publication' not in releases['1.0']
    assert 'publication_slug' not in releases['1.0']
    assert releases['2.0']['publication'] == {
        'slug': 'release-notes',
        'title_ru': 'Заметки о релизе',
        'title_en': 'Release notes',
    }

    update_publication(client, admin, 'release-notes', status='draft')
    releases = {item['version']: item for item in public_releases(client)}
    assert 'publication' not in releases['2.0']

    update_publication(client, admin, 'release-notes-draft', status='published')
    releases = {item['version']: item for item in public_releases(client)}
    assert releases['1.0']['publication']['slug'] == 'release-notes-draft'

    stored = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    stored_by_version = {item['version']: item for item in stored['downloads']}
    assert stored_by_version['1.0']['publication_slug'] == 'release-notes-draft'
    assert stored_by_version['2.0']['publication_slug'] == 'release-notes'


def test_publication_cannot_be_linked_to_multiple_releases(client, admin):
    create_publication(client, admin, 'shared-publication')
    payload = project_payload(
        'duplicate-publication',
        downloads=[
            release('1.0', publication_slug='shared-publication'),
            release('2.0', publication_slug='shared-publication'),
        ],
    )
    response = client.post(
        '/api/admin/projects', json=payload, headers=auth_headers(admin)
    )
    assert response.status_code == 400, response.text

    create_project(
        client, admin, 'first-linked-project',
        downloads=[release('1.0', publication_slug='shared-publication')],
    )
    other = project_payload(
        'second-linked-project',
        downloads=[release('2.0', publication_slug='shared-publication')],
    )
    response = client.post(
        '/api/admin/projects', json=other, headers=auth_headers(admin)
    )
    assert response.status_code == 409, response.text

    # Re-saving the project that already owns the link stays allowed.
    update_project(
        client, admin, 'first-linked-project',
        downloads=[release('1.0', publication_slug='shared-publication')],
    )


def test_deleting_publication_clears_release_link_without_deleting_release(client, admin):
    publication = create_publication(client, admin, 'deleted-publication')
    create_project(
        client, admin,
        downloads=[
            release('1.0', publication_slug=publication['slug'],
                    notes_ru='Заметки', date='04.12.2025'),
        ],
    )
    response = client.delete(
        '/api/admin/publications/deleted-publication', headers=auth_headers(admin)
    )
    assert response.status_code == 200, response.text

    detail = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    assert len(detail['downloads']) == 1
    item = detail['downloads'][0]
    assert item['version'] == '1.0'
    assert item['notes_ru'] == 'Заметки'
    assert item['date'] == '04.12.2025'
    assert 'publication_slug' not in item
    public_item = public_releases(client)[0]
    assert 'publication' not in public_item


def test_renaming_publication_updates_release_link(client, admin):
    publication = create_publication(client, admin, 'old-publication-slug')
    create_project(
        client, admin,
        downloads=[release('1.0', publication_slug=publication['slug'])],
    )
    update_publication(client, admin, 'old-publication-slug',
                       slug='new-publication-slug')

    detail = client.get(
        '/api/admin/projects/release-project', headers=auth_headers(admin)
    ).json()
    assert detail['downloads'][0]['publication_slug'] == 'new-publication-slug'
    assert public_releases(client)[0]['publication']['slug'] == 'new-publication-slug'


def test_invalid_publication_link_is_rejected(client, admin):
    payload = project_payload(
        'bad-link',
        downloads=[release('1.0', publication_slug='missing-publication')],
    )
    response = client.post(
        '/api/admin/projects', json=payload, headers=auth_headers(admin)
    )
    assert response.status_code == 400, response.text

    payload = project_payload(
        'bad-link-format',
        downloads=[release('1.0', publication_slug='../escape')],
    )
    response = client.post(
        '/api/admin/projects', json=payload, headers=auth_headers(admin)
    )
    assert response.status_code == 400, response.text
