# stakanyash CMS - deployment

This is the server-backed CMS. The only administrator signs in with one password at `https://stakanyash.ru/admin`. There are no user accounts, registration, roles, or user-management screens.

## 1. Files and persistent storage

Copy the `cms/` directory from this archive into `/home/user/server/cms/`. The public website files belong in `/home/user/server/www/` and are mounted read-only into the CMS at `/www` so the backend can validate and serve the project-page template. The CMS database and uploaded files are persisted in `/home/user/server/cms/data/` through the Docker volume below.

Create the persistent directory:

```bash
mkdir -p /home/user/server/cms/data/tmp
# The CMS container runs as UID/GID 10001; grant it access to persistent data.
sudo chown -R 10001:10001 /home/user/server/cms/data
sudo chmod 700 /home/user/server/cms/data /home/user/server/cms/data/tmp
```

Create the environment file:

```bash
cp /home/user/server/cms/.env.example /home/user/server/cms/.env
chmod 600 /home/user/server/cms/.env
```

Generate an Argon2id hash interactively (the plaintext password is not placed in shell history):

```bash
docker compose run --rm --no-deps cms python -c "from getpass import getpass; from argon2 import PasswordHasher; p=getpass('Admin password: '); print(PasswordHasher().hash(p))"
```

Put the resulting hash in `CMS_ADMIN_PASSWORD_HASH` in `cms/.env`, surrounded by single quotes. Set a unique password of at least 16 characters. Keep `.env` private.

## 2. Docker Compose

Merge this service under your existing `services:` section. Do not replace your existing services or volumes:

```yaml
  cms:
    build: ./cms
    container_name: stakanyash-cms
    restart: unless-stopped
    env_file:
      - ./cms/.env
    environment:
      CMS_DB: /data/cms.sqlite3
      CMS_UPLOAD_DIR: /data/uploads
      CMS_SITE_DIR: /www
    volumes:
      - ./cms/data:/data
      - ./www:/www:ro
    expose:
      - "8000"
    user: "10001:10001"
    read_only: true
    tmpfs:
      - /tmp:rw,noexec,nosuid,size=64m
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    pids_limit: 128
```

Do not publish port 8000 to the host. Caddy is the only public entry point.

## 3. Caddy - required routing

The root domain block in `/home/user/server/caddy/Caddyfile` must look like this. Keep all your other subdomain blocks unchanged:

```caddyfile
stakanyash.ru {
    # Old .html addresses permanently redirect to the clean URL.
    @legacy_index path /index.html
    redir @legacy_index / 301

    @legacy_ru path_regexp legacy_ru ^/(projects|links|project|gamedev|admin)\.html$
    redir @legacy_ru /{re.legacy_ru.1}{?query} 301

    @legacy_en path_regexp legacy_en ^/en/(projects|links|project|gamedev)\.html$
    redir @legacy_en /en/{re.legacy_en.1}{?query} 301

    @legacy_en_index path /en/index.html
    redir @legacy_en_index /en 301

    @en_gamedev path /en/gamedev
    redir @en_gamedev /en/projects#games 301

    @cms path /admin /admin/* /api/* /sitemap.xml /project /en/project
    reverse_proxy @cms cms:8000

    @static not path /admin /admin/* /api/* /sitemap.xml /project /en/project
    header @static {
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "strict-origin-when-cross-origin"
        Cross-Origin-Opener-Policy "same-origin"
        Cross-Origin-Resource-Policy "same-origin"
        Permissions-Policy "camera=(), microphone=(), geolocation=()"
        Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; img-src 'self' data: https:; font-src 'self' https://fonts.gstatic.com data:; style-src 'self' https://fonts.googleapis.com; script-src 'self'; connect-src 'self'; upgrade-insecure-requests"
    }
    header Strict-Transport-Security "max-age=31536000; includeSubDomains"

    root * /srv
    encode zstd gzip

    @en path /en /en/
    rewrite @en /index.html
    @en_projects path /en/projects
    rewrite @en_projects /projects.html
    @en_links path /en/links
    rewrite @en_links /links.html
    @ru_projects path /projects
    rewrite @ru_projects /projects.html
    @ru_links path /links
    rewrite @ru_links /links.html
    @ru_gamedev path /gamedev
    rewrite @ru_gamedev /gamedev.html

    file_server
}
```

The clean URLs are served from the existing `.html` files by `rewrite`. `/admin`, `/api/*`, `/project`, `/en/project` and `/sitemap.xml` go to FastAPI; everything else, including `robots.txt`, stays static in `/srv`. Old `.html` addresses return HTTP 301 to the clean URL, preserving the query string. English pages use the `/en` prefix and the same templates/API; project content is not duplicated.
## 4. Build and start

Run from `/home/user/server`:

```bash
docker compose config -q
docker compose build cms
docker compose up -d cms
docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile
docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile
```

If Caddy's configuration was changed and the container is not running the updated mount, recreate only Caddy:

```bash
docker compose up -d --force-recreate caddy
```

Open `https://stakanyash.ru/admin` (not the old local release editor). You should see a password login. After login, the project list and editor are loaded from the CMS API.

## 5. What the admin panel manages

- Projects: create, edit, delete, publish/unpublish, category, display order, featured and legacy flags.
- Project content: RU/EN short and full descriptions, GitHub owner/repository, credits text, cover and gallery.
- README: automatic synchronization at startup and every `CMS_README_SYNC_HOURS` (default 24 hours), plus manual synchronization and manual Markdown editing. Non-empty manually edited README content is excluded from automatic sync; an explicitly requested manual sync can replace it. Failed syncs preserve the last saved content.
- Releases/downloads: add and edit metadata and uploaded files.
- Media: upload image and release files; uploads are stored in `/data/uploads` and served through `/api/media/`.
- Backup: download a ZIP containing the SQLite database and uploaded files.

The credits field is project content, not CMS users. There is no account creation, registration, user editor, or role management.

## 6. Security and operations

- Password hash only (`Argon2id`); no plaintext password stored by the application.
- Startup never clears existing projects or categories. A fresh database starts empty; existing records are preserved.
- Restore needs free disk space for the incoming archive, expanded staging data, and the pre-restore safety snapshot; allow at least 3 GiB plus the size of current data before starting a large restore. Limits default to a 1,400 MiB archive, 1,536 MiB total unpacked data, 10,001 ZIP entries (including the database), and 20 MiB per uploaded file. Upload storage defaults to 10,000 files / 1 GiB. Tune only when needed and keep finite limits.
- HttpOnly session cookie, CSRF token for authenticated operations, login throttling and session expiry.
- Keep the CMS API behind Caddy; never expose port 8000 publicly.
- The CMS container runs as unprivileged UID/GID 10001, with a read-only root filesystem, a restricted `/tmp`, no Linux capabilities, and `no-new-privileges`. Ensure the persistent data directory (including `data/tmp`) is owned by UID/GID 10001 before startup. Multipart uploads are spooled to this disk-backed temporary directory, not the small `/tmp` tmpfs.
- `CMS_ALLOWED_HOSTS` must contain the public host; the default also permits `localhost` and `127.0.0.1` for local access and the container health check. Add any intentional aliases explicitly. Do not use `*` in production.
- Back up `cms/data/` and `www/`. Backup ZIPs contain private site content and must be stored securely.
- Before switching production, back up the existing `www/` and Compose/Caddy files.

## 7. Troubleshooting

Check the backend:

```bash
docker compose ps cms
docker compose logs --tail=100 cms
docker compose exec cms python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health').read().decode())"
```

Check Caddy routing:

```bash
curl -I https://stakanyash.ru/admin
curl -s https://stakanyash.ru/health
```

`/admin` should return the CMS HTML page (200), and `/health` should return `{"status":"ok"}` when routed through the CMS only if explicitly proxied; otherwise test health from inside the Docker network.


## Security hardening (production)

- Set `CMS_COOKIE_SECURE=true` and serve the site only through HTTPS.
- Keep the Uvicorn port private; expose the app only through the trusted Caddy reverse proxy.
- Login throttling is stored per client IP. A host-local Caddy proxy is trusted through loopback automatically. For a Caddy container, set `CMS_TRUST_PROXY=true` and put only its exact stable container IP in `CMS_TRUSTED_PROXY_CIDRS` (for example `172.20.0.5/32`). Do not trust an entire shared Docker subnet. If the Caddy container IP changes, update the allowlist or assign it a stable address. Keep the Uvicorn port unpublished and do not expose it directly.
- Mutating requests require a same-origin `Origin` header. The app rejects cross-origin writes and JSON bodies larger than `CMS_MAX_JSON_MB`.
- OpenAPI, Swagger UI and ReDoc are disabled. Starlette is pinned to 1.10.0, which includes fixes for known Host-header, SSRF-on-Windows-StaticFiles, and request/resource-exhaustion advisories. Responses include CSP, `X-Content-Type-Options`, frame, referrer, permissions and cross-origin resource policy headers. The CMS uses nonce-based CSP for its inline admin script/style blocks; it does not enable `unsafe-inline`. Static pages use a stricter policy that allows only same-origin scripts and styles plus the configured Google Fonts origins.
- Risky downloads are served as attachments with `nosniff`. Uploaded files are checked against extension-specific signatures where supported. SQLite databases and upload files are stored with restrictive file permissions; the upload directory itself is private to the CMS process.
- Markdown rendering uses Python-Markdown 3.11.4, including fixes for the malformed-HTML denial-of-service issue and later parser performance fixes. HTML sanitization uses `nh3` 0.3.8 (Ammonia/Rust), replacing the unmaintained Bleach project; the allowlist is restricted to basic Markdown tags and safe URL schemes.
- Backup and restore are implemented. Restore validates ZIP paths, file count, total expanded size, compression ratio, SQLite integrity and schema; previous database/uploads are retained for rollback/recovery. Always test restore on a separate copy before production.


## Backup restore

The admin panel supports restoring a ZIP produced by the CMS backup endpoint. Restore requires an authenticated administrator session, CSRF token, a ZIP containing `cms.sqlite3`, and typing `RESTORE`. The application validates archive paths, duplicate entries, file count, compressed/uncompressed limits, SQLite integrity and required schema before replacement. It clears restored sessions before activation. Previous database and uploads are retained beside the active data; remove these snapshots manually only after confirming the restored site is healthy, and monitor disk usage. During activation, new requests receive HTTP 503; shared-data operations are serialized. A durable recovery marker is written before the swap; if the process or host stops mid-restore, startup rolls the database and uploads back to the pre-restore state before serving requests. Test restores on a separate local copy before production use.

Executable and packaged files are intentionally not antivirus-scanned by this private single-admin CMS. Extension/signature checks, upload size limits, randomized storage names, `nosniff`, and attachment disposition remain enabled. This is an explicit owner decision; uploaded files must be trusted by the administrator.
