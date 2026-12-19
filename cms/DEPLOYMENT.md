# stakanyash CMS - deployment

This is the server-backed CMS. The only administrator signs in with one password at `https://example.com/admin`. There are no user accounts, registration, roles, or user-management screens.

## 1. Files and persistent storage

Copy the `cms/` directory from this archive into `/home/user/server/cms/`. The public website files belong in `/home/user/server/www/` and are mounted read-only into the CMS at `/www` so the backend can read the page shells and static assets. Published visual layouts are generated into `<database directory>/generated-site` (for example `/data/generated-site`) and served by the CMS. The CMS database, generated pages and uploaded files are persisted in `/home/user/server/cms/data/` through the Docker volume below.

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
example.com {
    # Old .html addresses permanently redirect to the clean URL.
    @legacy_index path /index.html
    redir @legacy_index / 301

    @legacy_ru path_regexp legacy_ru ^/(projects|links|project|publications|publication|gamedev|admin|tools)\.html$
    redir @legacy_ru /{re.legacy_ru.1}{?query} 301

    @legacy_en path_regexp legacy_en ^/en/(projects|links|project|publications|publication|gamedev)\.html$
    redir @legacy_en /en/{re.legacy_en.1}{?query} 301

    @legacy_en_index path /en/index.html
    redir @legacy_en_index /en 301

    @gamedev path /gamedev
    redir @gamedev /projects#category-game 301

    @en_gamedev path /en/gamedev
    redir @en_gamedev /en/projects#category-game 301

    # Canonical clean URLs do not use a trailing slash.
    @trailing_slash path_regexp trailing_slash ^(/en)?(/(projects|links|publications|publication|project))/$
    redir @trailing_slash {re.trailing_slash.1}{re.trailing_slash.2}{?query} 301

    @tools_trailing_slash path /tools/
    redir @tools_trailing_slash /tools 301

    @tools path /tools
    rewrite @tools /tools.html

    root * /srv
    encode zstd gzip
    header Strict-Transport-Security "max-age=31536000; includeSubDomains"

    # Single HTML/CMS/API allowlist. Everything else is served as a static file.
    @cms path_regexp cms ^/($|en/?$|admin(/.*)?$|api(/.*)?$|sitemap\.xml$|(en/)?(projects|links|publications|publication|project|gamedev)/?$)
    handle @cms {
        reverse_proxy cms:8000
    }

    # Static assets and standalone legacy pages (for example /tools).
    handle {
        header {
            X-Content-Type-Options "nosniff"
            X-Frame-Options "DENY"
            Referrer-Policy "strict-origin-when-cross-origin"
            Cross-Origin-Opener-Policy "same-origin"
            Cross-Origin-Resource-Policy "same-origin"
            Permissions-Policy "camera=(), microphone=(), geolocation=()"
            Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; img-src 'self' data: https:; font-src 'self' https://fonts.gstatic.com data:; style-src 'self' https://fonts.googleapis.com; script-src 'self'; connect-src 'self'; upgrade-insecure-requests"
        }
        file_server
    }
}
```

Public HTML routes go to FastAPI so it can serve the generated page with the published layout already embedded. Static assets, `robots.txt` and the legacy `.html` redirects stay in `/srv`. Old `.html` addresses return HTTP 301 to the clean URL, preserving the query string. Clean public URLs use no trailing slash; trailing-slash requests are redirected to the canonical URL with 301. The legacy `/gamedev` and `/en/gamedev` addresses return 301 to `/projects#category-game` and `/en/projects#category-game`. English pages use the `/en` prefix and the same templates/API; project content is not duplicated. `/tools` remains a static standalone exception and is not proxied to the CMS. If your existing Caddy block already proxies the whole site with `reverse_proxy cms:8000`, you do not need to add these path matchers.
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

Open `https://example.com/admin` (not the old local release editor). You should see a password login. After login, the project list and editor are loaded from the CMS API.

## 5. What the admin panel manages

- Projects: create, edit, delete, publish/unpublish, category, display order, featured and legacy flags.
- Project content: RU/EN short and full descriptions, GitHub owner/repository, credits text, cover and gallery.
- README: automatic synchronization at startup and every `CMS_README_SYNC_HOURS` (default 24 hours), plus manual synchronization and manual Markdown editing. Non-empty manually edited README content is excluded from automatic sync; an explicitly requested manual sync can replace it. Failed syncs preserve the last saved content.
- Releases/downloads: add and edit metadata and uploaded files. You can also paste a direct `https://github.com/<owner>/<repo>/releases/download/...` URL and download it on the server. Progress is polled from the CMS API; the finished file is checked (size/SHA-256), moved atomically into `/data/uploads`, and filled into the selected release for saving.
- Media: upload image and release files; uploads are stored in `/data/uploads` and served through `/api/media/`.
- Publications: a separate `/admin/publications` page manages RU/EN publications with Markdown, category, multiple tags, optional project link, cover, slug, publication date and draft/published status. Categories and tags have RU/EN names and can be created, renamed and deleted (system categories `update` and `misc` are protected). Default categories are `development`, `update`, `notes` and `misc`. Drafts are hidden from public APIs; autosaving drafts does not invoke CMS backup. Public pages are `/publications` and `/publication?slug=...` (English under `/en`).
- Backup: download a verified ZIP containing the SQLite database, uploaded files and a SHA-256 manifest. The CMS also creates verified automatic backups in `/data/backups` (inside the persistent volume) at startup and every `CMS_BACKUP_INTERVAL_HOURS` (default 24, `0` disables). Retention keeps the newest `CMS_BACKUP_KEEP` archives (default 7) and removes archives older than `CMS_BACKUP_MAX_AGE_DAYS` (default 30). Automatic archives are verified by a full test restore before they are kept.
- Restore: upload a CMS backup ZIP, type `RESTORE`, and the CMS validates the manifest checksums, archive paths, symlinks, file count, size limits, SQLite integrity and schema before swapping data. Previous data remains beside the active data for rollback.
- Visual builder: a separate `Конструктор визуала` section edits the real public pages in an iframe. Pages are `home`, `catalog`, `publications`, `links` and `project`, with separate `ru`/`en` documents. Drafts are isolated from the public site; publishing writes one validated document transactionally, regenerates the corresponding HTML page under `/data/generated-site` (with its CSS and layout embedded before any public script runs), and creates a version that can be restored later. The CMS serves those generated pages directly, so reloading a public URL never shows the previous layout first. Built-in dynamic blocks (project catalogue grid, social links and the publications list) reuse the existing site rendering/API instead of duplicating project or publication data.

The credits field is project content, not CMS users. There is no account creation, registration, user editor, or role management.

## 6. Security and operations

- Password hash only (`Argon2id`); no plaintext password stored by the application.
- Startup never clears existing projects or categories. A fresh database starts empty; existing records are preserved.
- Restore needs free disk space for the incoming archive, expanded staging data, and the pre-restore safety snapshot; allow at least 3 GiB plus the size of current data before starting a large restore. Limits default to a 1,400 MiB archive, 1,536 MiB total unpacked data, 10,002 ZIP entries (including the database and manifest), and 20 MiB per uploaded file. Upload storage defaults to 10,000 files / 1 GiB. Tune only when needed and keep finite limits.
- HttpOnly session cookie, CSRF token for authenticated operations, login throttling and session expiry.
- SQLite uses WAL mode with a finite busy timeout (`CMS_SQLITE_BUSY_TIMEOUT_MS`, default 15000). Writes use immediate transactions and all request connections are closed after use. Keep the database on a local filesystem; WAL is not suitable for network shares.
- Keep the CMS API behind Caddy; never expose port 8000 publicly.
- The visual builder uses the same authenticated session, CSRF token and same-origin checks as the rest of the CMS. Documents are validated server-side: fixed component types (including eyebrow/overline blocks), bounded depth/count/size, safe URL schemes, and a strict CSS property/value allowlist. Text elements may store Markdown source; sanitized HTML is generated only when rendering and is never persisted. It never stores or executes user HTML/JavaScript, and the public runtime creates only fixed DOM elements; dynamic blocks reuse the existing project/social rendering logic.
- Only the published visual document is exposed through `/api/visual/published` and `/api/visual/stylesheet`. Drafts are visible only through the authenticated `/admin/visual-preview` page. That single preview path allows same-origin framing (`frame-ancestors 'self'`, `X-Frame-Options: SAMEORIGIN`) so the builder can display it; all other CMS pages keep `frame-ancestors 'none'` / `DENY`.
- Published layouts are baked into complete HTML pages under `<database directory>/generated-site`; the CMS serves those files for public HTML routes and regenerates them at startup and after a backup restore. Keep this directory writable by UID/GID 10001. The Caddy block above must proxy the public HTML routes to the CMS; otherwise the generated pages are not used.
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
curl -I https://example.com/admin
curl -s https://example.com/health
```

`/admin` should return the CMS HTML page (200), and `/health` should return `{"status":"ok"}` when routed through the CMS only if explicitly proxied; otherwise test health from inside the Docker network.


## Security hardening (production)

- Set `CMS_COOKIE_SECURE=true` and serve the site only through HTTPS.
- Keep the Uvicorn port private; expose the app only through the trusted Caddy reverse proxy.
- Login throttling is stored per client IP. A host-local Caddy proxy is trusted through loopback automatically. For a Caddy container, set `CMS_TRUST_PROXY=true` and put only its exact stable container IP in `CMS_TRUSTED_PROXY_CIDRS` (for example `172.20.0.5/32`). Do not trust an entire shared Docker subnet. If the Caddy container IP changes, update the allowlist or assign it a stable address. Keep the Uvicorn port unpublished and do not expose it directly.
- Mutating requests require a same-origin `Origin` header. The app rejects cross-origin writes and JSON bodies larger than `CMS_MAX_JSON_MB` (default 8 MiB). Large README/project saves use the separate `CMS_MAX_README_MB` limit (default 16 MiB) so a valid 500 000-character README is not rejected. Upload filenames are content-addressed, so retrying the same upload does not create duplicate files.
- OpenAPI, Swagger UI and ReDoc are disabled. Starlette is pinned to 1.10.0, which includes fixes for known Host-header, SSRF-on-Windows-StaticFiles, and request/resource-exhaustion advisories. Responses include CSP, `X-Content-Type-Options`, frame, referrer, permissions and cross-origin resource policy headers. The CMS uses nonce-based CSP for its inline admin script/style blocks; it does not enable `unsafe-inline`. Static pages use a stricter policy that allows only same-origin scripts and styles plus the configured Google Fonts origins.
- Risky downloads are served as attachments with `nosniff`. Uploaded files are checked against extension-specific signatures where supported. SQLite databases and upload files are stored with restrictive file permissions; the upload directory itself is private to the CMS process.
- Markdown rendering uses Python-Markdown 3.11.4, including fixes for the malformed-HTML denial-of-service issue and later parser performance fixes. HTML sanitization uses `nh3` 0.3.8 (Ammonia/Rust), replacing the unmaintained Bleach project; the allowlist is restricted to basic Markdown tags and safe URL schemes. The same sanitizer is used for the public page, the admin Markdown preview and the unsaved project preview.
- Backup and restore are implemented. Restore validates ZIP paths, symlink entries, duplicate entries, manifest SHA-256 checksums, file count, total expanded size, compression ratio, SQLite integrity and schema; previous database/uploads are retained for rollback/recovery. Always test restore on a separate copy before production.
- Automatic backups are verified by extracting them into an isolated directory and running the same SQLite/schema validation as a restore; a corrupt or unrestorable archive is never promoted to a retained backup.


## Backup restore

The admin panel supports restoring a ZIP produced by the CMS backup endpoint. Restore requires an authenticated administrator session, CSRF token, a ZIP containing `cms.sqlite3`, and typing `RESTORE`. The application validates archive paths, symlink entries, duplicate entries, manifest SHA-256 checksums, file count, compressed/uncompressed limits, SQLite integrity and required schema before replacement. It clears restored sessions before activation. Previous database and uploads are retained beside the active data; remove these snapshots manually only after confirming the restored site is healthy, and monitor disk usage. During activation, new requests receive HTTP 503; shared-data operations are serialized. A durable recovery marker is written before the swap; if the process or host stops mid-restore, startup rolls the database and uploads back to the pre-restore state before serving requests. Test restores on a separate local copy before production use.

Automatic backups live in `/data/backups` by default. Each archive is built with the SQLite online backup API and then fully extracted into an isolated temporary directory and validated before it is moved into the backup directory. Check free space routinely: retention keeps at most `CMS_BACKUP_KEEP` archives and removes archives older than `CMS_BACKUP_MAX_AGE_DAYS`, but a large database and uploads still require enough room for an extra copy. To prove restore works, copy `/home/user/server/cms/data` to a separate directory, run the CMS against that copy with a separate `CMS_DB`/`CMS_UPLOAD_DIR`, and restore the archive there before touching production.

Executable and packaged files are intentionally not antivirus-scanned by this private single-admin CMS. Extension/signature checks, upload size limits, randomized storage names, `nosniff`, and attachment disposition remain enabled. This is an explicit owner decision; uploaded files must be trusted by the administrator.

## Visual site builder

The `Конструктор визуала` button in the CMS header opens a full-screen editor over the real site. It loads `/admin/visual-preview?...` in an iframe; that page is the normal public template with the saved draft injected, so the editor always works with the actual rendering rather than a mock.

- Pages: home (`/`, `/en`), catalog (`/projects`, `/en/projects`), publications (`/publications`, `/en/publications`), links (`/links`, `/en/links`) and project template (`/project`, `/en/project`). The project template previews the first published project and can switch projects from the toolbar. RU and EN documents are independent.
- Elements: the existing templates expose stable `data-visual-id` anchors. Clicking any anchor selects it; the tree on the left and the inspector on the right edit plain text, links, images/alt text, typography, colours, borders, shadows, spacing, sizes, flex/grid settings, visibility and order. New sections/containers/headings/text/buttons/images/spacers/dividers/catalogue/social blocks can be added. Drag and drop moves and nests elements. Undo/redo (buttons or `Ctrl+Z`) covers edits.
- Publications: the list page exposes anchors for the intro, category/tag filters, publication grid, empty state, pagination and each publication card (card-level anchors use a stable hash of the CMS slug, so the content itself is never copied into the layout). Cards, categories, tags, filtering, pagination and links to individual publications are still rendered from `/api/publications`; the visual document only changes their presentation.
- Dynamic text: social cards, footer social names, site brand names, the home hero and the project-template hero expose separate text fields. These are visual overrides only: project/site data, URLs and API responses are not modified. On the project template a text override applies to every project using that template; project-specific content remains in the normal project editor.
- Responsive values: style values are stored separately for `desktop`, `tablet` and `mobile`. Tablet/mobile inherit the base value when no override exists. The toolbar resizes the iframe to 820 px or 390 px so the real CSS media queries are used.
- Draft/publish: `Сохранить черновик` writes only `visual_documents.draft_json`; it does not rebuild the public page and does not trigger any backup/archive operation. The public site continues to use the published version. `Опубликовать` validates the document and in one SQLite transaction stores `published_json`, increments `published_version` and inserts a `visual_versions` row; it also regenerates the corresponding generated public page. `История` lists retained published versions and can restore one into the draft or publish it as a new version. `Сбросить черновик` returns to the last published state.
- Safety: text is plain text, links/images are limited to safe schemes, CSS is allowlisted, custom elements are a fixed set, and nesting/size/count are bounded. A `beforeunload` warning protects unsaved edits; the visual builder does not create local browser snapshots or CMS backups.
- Storage: visual documents and versions live in SQLite tables `visual_documents` and `visual_versions`, so the normal database backup/restore includes them. Restore validation also revalidates visual documents. Existing pages and data are unaffected when a page has no visual document.

## SPA navigation

The public site is a hybrid SPA. Every public URL is still served by FastAPI as a real HTML document (with server-side meta, canonical/Open Graph data and the baked visual layout), so direct links, search engines and F5 keep working. After the document loads, `www/scripts/app.js` takes over internal navigation:

- A client router uses `history.pushState`/`popstate`, keeps the header, footer and modal mounted, swaps only `<main>`, restores scroll positions and moves focus to the new main content.
- Each route only loads the data it needs (`/api/projects`, `/api/categories`, `/api/site`, `/api/publications`, `/api/publications/{slug}`, project READMEs). Stale requests are aborted; projects/categories/site have a short in-memory TTL, while publications and visual documents stay `no-store`.
- On client transitions the runtime loads `/api/visual/published?page=…&lang=…` and `/api/visual/stylesheet?page=…&lang=…`, waits for the stylesheet, then applies the document, header/footer overrides and custom elements before swapping the view. The baked entry document still provides the first paint.
- View Transitions API is used when available; otherwise a short CSS fade/slide fallback is used. `prefers-reduced-motion` disables the animation.
- `/admin/visual-preview`, the builder iframe, CMS previews and the edit mode always stay on the classic full-render path (`data-spa="0"`), so `visual:ready`, `visual:apply`, `visual:select`, `visual:move`, `#cms-visual-style` and `#cms-visual-published-style` keep working exactly as before.

SPA is enabled by default. To return to classic MPA navigation, open any public URL with `?spa=0`; the preference is stored in `localStorage` under `stakanyash-spa` for that browser. `?spa=1` re-enables it. The flag only changes client navigation; server routes, generated pages, APIs, the database and the visual builder are untouched.

After deploying a new `www/` asset set, restart the CMS (or otherwise trigger the normal startup path) so `_regenerate_published_pages` rebuilds existing pages in `generated-site` against the new HTML shells and asset versions. No Caddy, Docker Compose, database or `.env` change is required for this migration.

## Tests

The automated suite runs against a temporary database and a temporary upload/backup
directory; it never touches production data. From the `cms/` directory:

```bash
python -m pip install -r requirements-dev.txt
python -m playwright install chromium   # once, for browser e2e
python -m pytest
```

Browser tests are marked `e2e` and start a temporary uvicorn instance; they use
Playwright/Chromium and are skipped automatically when the package or browser is
unavailable.

Coverage includes authentication and CSRF, project validation, Markdown/HTML
sanitization, upload signature and path handling, backup/restore round trips,
archive traversal/symlink rejection, the automatic backup retention helper,
visual document validation/versioning, safe CSS/URLs, draft/public isolation,
existing-page compatibility, SPA navigation/history/deep links and the visual
builder in a real browser.
