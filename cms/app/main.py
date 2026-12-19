import os, json, sqlite3, secrets, hashlib, hmac, time, re, asyncio, zipfile, mimetypes, ipaddress, shutil, tempfile, html, threading, stat, logging, socket, unicodedata
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit
from starlette.background import BackgroundTask
from datetime import datetime, timezone
from typing import Any
from functools import wraps, cmp_to_key
from contextlib import asynccontextmanager, contextmanager
import httpx, markdown, nh3
from markdown.extensions import Extension
from markdown.inlinepatterns import SimpleTagInlineProcessor
from argon2 import PasswordHasher, Type as Argon2Type, extract_parameters, exceptions as argon2_exceptions
from fastapi import FastAPI, Request, HTTPException, Response, Depends, UploadFile, File, Form
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.visual_config import (
    MAX_VISUAL_JSON_BYTES,
    VISUAL_LANGS,
    VISUAL_PAGES,
    VISUAL_SCHEMA_VERSION,
    VISUAL_VERSION_KEEP,
    VisualValidationError,
    canonical_json as visual_canonical_json,
    document_css as visual_document_css,
    empty_document as visual_empty_document,
    validate_document as validate_visual_document,
)

ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger('stakanyash-cms')
DB_PATH = Path(os.getenv('CMS_DB', '/data/cms.sqlite3'))
GENERATED_SITE_DIR = Path(os.getenv(
    'CMS_GENERATED_SITE_DIR', str(DB_PATH.parent / 'generated-site')
))
ADMIN_PASSWORD_HASH = os.getenv('CMS_ADMIN_PASSWORD_HASH', '')
PASSWORD_HASHER = PasswordHasher()
LOGIN_MAX_FAILURES = int(os.getenv('CMS_LOGIN_MAX_FAILURES', '5'))
LOGIN_LOCK_SECONDS = int(os.getenv('CMS_LOGIN_LOCK_SECONDS', '900'))
COOKIE_SECURE = os.getenv('CMS_COOKIE_SECURE', 'true').lower() == 'true'
SESSION_DAYS = int(os.getenv('CMS_SESSION_DAYS', '7'))
UPLOAD_DIR = Path(os.getenv('CMS_UPLOAD_DIR', '/data/uploads'))
RESTORE_MARKER = DB_PATH.with_name(DB_PATH.name + '.restore-state.json')
MAX_UPLOAD_BYTES = int(os.getenv('CMS_MAX_UPLOAD_MB', '20')) * 1024 * 1024
MAX_RESTORE_ARCHIVE_BYTES = int(os.getenv('CMS_MAX_RESTORE_MB', '1400')) * 1024 * 1024
MAX_RESTORE_TOTAL_BYTES = int(os.getenv('CMS_MAX_RESTORE_UNPACKED_MB', '1536')) * 1024 * 1024
MAX_RESTORE_FILES = int(os.getenv('CMS_MAX_RESTORE_FILES', '10002'))
MAX_LOGIN_IPS = int(os.getenv('CMS_MAX_LOGIN_IPS', '10000'))
MAX_UPLOAD_FILES = int(os.getenv('CMS_MAX_UPLOAD_FILES', '10000'))
MAX_UPLOAD_TOTAL_BYTES = int(os.getenv('CMS_MAX_UPLOAD_TOTAL_MB', '1024')) * 1024 * 1024
MAX_JSON_BODY = int(os.getenv('CMS_MAX_JSON_MB', '8')) * 1024 * 1024
MAX_README_CHARS = 500_000
# README fields are stored three times (markdown, RU, EN) and UTF-8 may use up
# to four bytes per character. Keep a separate, still bounded body limit so a
# valid large README is not rejected by the generic JSON limit.
MAX_README_BYTES = int(os.getenv('CMS_MAX_README_MB', '16')) * 1024 * 1024
MAX_PROJECT_JSON_BODY = max(MAX_JSON_BODY, MAX_README_BYTES)
MAX_RELEASE_NOTES = 50_000
MAX_PUBLICATION_TITLE = 300
MAX_PUBLICATION_SUMMARY = 3_000
MAX_PUBLICATION_CONTENT = 200_000
MAX_PUBLICATION_TAGS = 30
PUBLICATIONS_PER_PAGE = 9
MAX_RELEASE_DOWNLOAD_BYTES = int(os.getenv('CMS_MAX_RELEASE_DOWNLOAD_MB', '1024')) * 1024 * 1024
RELEASE_DOWNLOAD_TIMEOUT_SECONDS = int(os.getenv('CMS_RELEASE_DOWNLOAD_TIMEOUT_SECONDS', '3600'))
RELEASE_JOB_TTL_SECONDS = 60 * 60
RELEASE_MAX_REDIRECTS = 5
SQLITE_BUSY_TIMEOUT_MS = int(os.getenv('CMS_SQLITE_BUSY_TIMEOUT_MS', '15000'))
BACKUP_DIR = Path(os.getenv('CMS_BACKUP_DIR', str(DB_PATH.parent / 'backups')))
BACKUP_INTERVAL_HOURS = int(os.getenv('CMS_BACKUP_INTERVAL_HOURS', '24'))
BACKUP_KEEP = int(os.getenv('CMS_BACKUP_KEEP', '7'))
BACKUP_MAX_AGE_DAYS = int(os.getenv('CMS_BACKUP_MAX_AGE_DAYS', '30'))
_PROTECTED_UPLOAD_NAMES = {
    DB_PATH.name, DB_PATH.name + '-wal', DB_PATH.name + '-shm', DB_PATH.name + '-journal',
    RESTORE_MARKER.name, '.env',
}
_PROTECTED_UPLOAD_PREFIXES = ('cms-backup-', 'cms-restore-', 'cms-release-', DB_PATH.stem + '.pre-restore-')
DATA_LOCK = threading.Lock()
RESTORE_IN_PROGRESS = threading.Event()
README_SYNC_HOURS = int(os.getenv('CMS_README_SYNC_HOURS', '24'))
PUBLIC_BASE_URL = os.getenv('CMS_PUBLIC_BASE_URL', 'https://stakanyash.ru').rstrip('/')
app = FastAPI(title='stakanyash CMS', docs_url=None, redoc_url=None, openapi_url=None)
ALLOWED_HOSTS = [host.strip() for host in os.getenv(
    'CMS_ALLOWED_HOSTS', 'stakanyash.ru,localhost,127.0.0.1'
).split(',') if host.strip()]
if not ALLOWED_HOSTS:
    raise RuntimeError('CMS_ALLOWED_HOSTS must contain at least one host')

_PUBLIC_TRAILING_SLASH_REDIRECTS = {
    '/projects/': '/projects',
    '/links/': '/links',
    '/publications/': '/publications',
    '/publication/': '/publication',
    '/project/': '/project',
    '/en/projects/': '/en/projects',
    '/en/links/': '/en/links',
    '/en/publications/': '/en/publications',
    '/en/publication/': '/en/publication',
    '/en/project/': '/en/project',
    '/tools/': '/tools',
}

def normalize_nested_fenced_code(source: str) -> str:
    """Make fenced code blocks inside Markdown lists work with Python-Markdown."""
    lines = str(source or '').splitlines()
    result = []
    i = 0
    list_item_re = re.compile(r'^(\s*)(?:[-+*]|\d+[.)])\s+')
    fence_re = re.compile(r'^(\s*)(`{3,}|~{3,})(.*)$')
    while i < len(lines):
        item = list_item_re.match(lines[i])
        if item:
            result.append(lines[i])
            i += 1
            # Only normalize a fenced block belonging to this list item.
            while i < len(lines):
                if not lines[i].strip():
                    result.append(lines[i]); i += 1
                    continue
                fence = fence_re.match(lines[i])
                if fence and len(fence.group(1)) >= len(item.group(1)) + 2:
                    indent = len(item.group(0)) + 4
                    marker = fence.group(2)
                    i += 1
                    while i < len(lines):
                        closing = fence_re.match(lines[i])
                        if closing and closing.group(2)[0] == marker[0] and len(closing.group(2)) >= len(marker):
                            i += 1
                            break
                        content = lines[i]
                        base = len(item.group(1)) + 2
                        if content.startswith(' ' * base):
                            content = content[base:]
                        result.append(' ' * indent + content)
                        i += 1
                    break
                # Continue through indented continuation lines only.
                if len(lines[i]) - len(lines[i].lstrip(' ')) >= len(item.group(1)) + 2:
                    result.append(lines[i]); i += 1
                    continue
                break
            continue
        result.append(lines[i]); i += 1
    return '\n'.join(result)


GITHUB_ALERT_TYPES = {
    'NOTE': ('Примечание', 'Note'),
    'TIP': ('Совет', 'Tip'),
    'IMPORTANT': ('Важно', 'Important'),
    'WARNING': ('Предупреждение', 'Warning'),
    'CAUTION': ('Осторожно', 'Caution'),
}


MARKDOWN_EXTENSIONS = ['fenced_code', 'tables', 'sane_lists', 'md_in_html']
README_ALLOWED_TAGS = {
    'div', 'span', 'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'strong', 'em', 'del', 'blockquote', 'ul', 'ol', 'li', 'pre', 'code',
    'table', 'thead', 'tbody', 'tr', 'th', 'td', 'a', 'img',
}
README_ALLOWED_ATTRIBUTES = {
    'div': {'class'}, 'p': {'class'}, 'span': {'class'},
    'a': {'href', 'title'}, 'img': {'src', 'alt', 'title'},
    'code': {'class'}, 'th': {'align'}, 'td': {'align'},
}


def sanitize_readme_html(rendered_html: str) -> str:
    """Allow only the HTML that Markdown may produce.

    Raw HTML from a README is passed through Python-Markdown, so every output
    path (public page, admin preview, project preview) must be sanitized here.
    Scripts, event handlers, inline styles and non-http(s)/mailto URLs are
    removed by nh3.
    """
    return nh3.clean(
        rendered_html,
        tags=set(README_ALLOWED_TAGS),
        attributes=README_ALLOWED_ATTRIBUTES,
        clean_content_tags={'script', 'style'},
        url_schemes={'http', 'https', 'mailto'},
        strip_comments=True,
        link_rel='noopener noreferrer',
    )


def render_readme_markdown(source: str, lang: str = 'ru') -> str:
    """Render Markdown including GitHub-style blockquote alerts."""
    lines = normalize_nested_fenced_code(source).splitlines()
    output = []
    alerts: dict[str, str] = {}
    index = 0
    while index < len(lines):
        match = re.match(r'^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$', lines[index].strip(), re.I)
        if not match:
            output.append(lines[index])
            index += 1
            continue
        alert_type = match.group(1).upper()
        index += 1
        body_lines = []
        while index < len(lines) and (lines[index].startswith('>') or not lines[index].strip()):
            line = lines[index]
            if line.startswith('>'):
                line = re.sub(r'^> ?', '', line, count=1)
            body_lines.append(line)
            index += 1
        while body_lines and not body_lines[0].strip(): body_lines.pop(0)
        while body_lines and not body_lines[-1].strip(): body_lines.pop()
        body_html = markdown.markdown('\n'.join(body_lines), extensions=MARKDOWN_EXTENSIONS)
        label = GITHUB_ALERT_TYPES[alert_type][1 if lang == 'en' else 0]
        # Render alerts through placeholders so the outer Markdown pass cannot
        # re-parse the generated HTML or swallow text that follows it.
        token = 'CMSALERT' + secrets.token_hex(12)
        alerts[token] = (
            f'<div class="markdown-alert markdown-alert-{alert_type.lower()}">'
            f'<p class="markdown-alert-title">{label}</p>{body_html}</div>'
        )
        output.append('')
        output.append(token)
        output.append('')
    rendered = markdown.markdown('\n'.join(output), extensions=MARKDOWN_EXTENSIONS)
    for token, block in alerts.items():
        rendered = rendered.replace(f'<p>{token}</p>', block).replace(token, block)
    return rendered


def render_readme_html(source: str, lang: str = 'ru') -> str:
    return sanitize_readme_html(render_readme_markdown(source, lang))


class _StrikethroughExtension(Extension):
    """Python-Markdown does not ship GFM ``~~strikethrough~~`` support."""

    def extendMarkdown(self, md):
        md.inlinePatterns.register(
            SimpleTagInlineProcessor(r'(~~)(.+?)~~', 'del'),
            'cms-strikethrough',
            175,
        )


# Visual-builder text is rendered with the same sanitizer as READMEs but with
# two GFM-friendly additions: explicit line breaks and strikethrough.
VISUAL_MARKDOWN_EXTENSIONS = [*MARKDOWN_EXTENSIONS, 'nl2br']


def render_visual_markdown(source: str) -> str:
    """Render builder Markdown to sanitized HTML at display time."""
    text = normalize_nested_fenced_code(str(source or ''))
    if not text.strip():
        return ''
    return sanitize_readme_html(
        markdown.markdown(
            text,
            extensions=[*VISUAL_MARKDOWN_EXTENSIONS, _StrikethroughExtension()],
        )
    )


def render_visual_markdown_document(document: Any) -> dict[str, str]:
    """Return ``element id -> sanitized HTML`` for a visual document.

    The Markdown source stays untouched in the document (and therefore in the
    database). HTML exists only in responses, never in the stored payload.
    """
    rendered: dict[str, str] = {}
    if not isinstance(document, dict):
        return rendered

    def collect(element_id: Any, content: Any):
        if not isinstance(element_id, str) or not isinstance(content, dict):
            return
        if not content.get('markdown'):
            return
        source = content.get('text')
        if isinstance(source, str):
            rendered[element_id] = render_visual_markdown(source)

    custom = document.get('custom')
    if isinstance(custom, list):
        for item in custom:
            if not isinstance(item, dict) or item.get('type') not in ('text', 'heading'):
                continue
            collect(item.get('id'), item.get('content'))

    overrides = document.get('overrides')
    if isinstance(overrides, dict):
        for element_id, override in overrides.items():
            if isinstance(override, dict):
                collect(element_id, override.get('content'))
    return rendered


SCHEMA_VERSION = 4
SCHEMA = '''CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, payload TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires_at INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS login_guard (id INTEGER PRIMARY KEY CHECK(id=1), failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS login_attempts (ip TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL); CREATE TABLE IF NOT EXISTS categories (tag TEXT PRIMARY KEY, name_ru TEXT NOT NULL, name_en TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS idempotency (key TEXT PRIMARY KEY, scope TEXT NOT NULL, request_hash TEXT NOT NULL, status INTEGER NOT NULL, response TEXT NOT NULL, created_at INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS visual_documents (page TEXT NOT NULL, lang TEXT NOT NULL, draft_json TEXT NOT NULL, draft_updated_at TEXT, published_json TEXT, published_at TEXT, published_version INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(page,lang)); CREATE TABLE IF NOT EXISTS visual_versions (id INTEGER PRIMARY KEY AUTOINCREMENT, page TEXT NOT NULL, lang TEXT NOT NULL, version INTEGER NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(page,lang,version)); CREATE INDEX IF NOT EXISTS idx_projects_published ON projects(published); CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at); CREATE INDEX IF NOT EXISTS idx_visual_versions_page ON visual_versions(page,lang,version DESC); INSERT OR IGNORE INTO login_guard(id, failures, locked_until) VALUES(1,0,0);'''
PUBLICATION_SCHEMA = '''CREATE TABLE IF NOT EXISTS publication_categories (slug TEXT PRIMARY KEY, name_ru TEXT NOT NULL, name_en TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS publication_tags (slug TEXT PRIMARY KEY, name_ru TEXT NOT NULL, name_en TEXT NOT NULL, created_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS publications (slug TEXT PRIMARY KEY, title_ru TEXT NOT NULL DEFAULT '', title_en TEXT NOT NULL DEFAULT '', summary_ru TEXT NOT NULL DEFAULT '', summary_en TEXT NOT NULL DEFAULT '', content_ru TEXT NOT NULL DEFAULT '', content_en TEXT NOT NULL DEFAULT '', category_slug TEXT NOT NULL, project_id TEXT, cover TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'draft', published_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS publication_tag_links (publication_slug TEXT NOT NULL, tag_slug TEXT NOT NULL, PRIMARY KEY(publication_slug, tag_slug)); CREATE INDEX IF NOT EXISTS idx_publications_status_date ON publications(status,published_at DESC,created_at DESC); CREATE INDEX IF NOT EXISTS idx_publications_category ON publications(category_slug); CREATE INDEX IF NOT EXISTS idx_publication_tag_links_tag ON publication_tag_links(tag_slug);'''
DEFAULT_PUBLICATION_CATEGORIES = (
    ('development', 'Разработка', 'Development', 10),
    ('update', 'Обновление', 'Update', 20),
    ('notes', 'Заметки', 'Notes', 30),
    ('misc', 'Разное', 'Other', 40),
)

@asynccontextmanager
async def async_data_lock():
    # Poll non-blockingly so waiting requests never block the event loop.
    while not DATA_LOCK.acquire(blocking=False):
        await asyncio.sleep(0.01)
    try:
        yield
    finally:
        DATA_LOCK.release()


def serialized_sync(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        with DATA_LOCK:
            return func(*args, **kwargs)
    return wrapper


def _db_sidecars() -> list[Path]:
    return [Path(str(DB_PATH) + suffix) for suffix in ('-wal', '-shm', '-journal')]


def _remove_db_sidecars():
    """Remove stale SQLite sidecars before swapping/removing the database file."""
    for path in _db_sidecars():
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _configure_connection(con: sqlite3.Connection):
    con.row_factory = sqlite3.Row
    con.execute(f'PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}')
    con.execute('PRAGMA foreign_keys=ON')
    con.execute('PRAGMA synchronous=FULL')
    try:
        # WAL is persistent per database file. On a filesystem that does not
        # support shared memory SQLite falls back to the previous mode.
        con.execute('PRAGMA journal_mode=WAL')
    except sqlite3.OperationalError:
        pass


def _ensure_schema(con: sqlite3.Connection):
    version = int(con.execute('PRAGMA user_version').fetchone()[0])
    if version >= SCHEMA_VERSION:
        return
    con.executescript(SCHEMA)
    con.executescript(PUBLICATION_SCHEMA)
    con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    con.commit()


def db() -> sqlite3.Connection:
    """Open a configured connection. Callers must close it (or use db_conn)."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(
        DB_PATH,
        timeout=SQLITE_BUSY_TIMEOUT_MS / 1000,
        isolation_level=None,
        check_same_thread=False,
    )
    try:
        _configure_connection(con)
        _ensure_schema(con)
        try:
            os.chmod(DB_PATH, 0o600)
        except OSError:
            pass
        return con
    except BaseException:
        con.close()
        raise


@contextmanager
def db_conn():
    """Read/query connection context manager that always closes the connection."""
    con = db()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def db_write():
    """Serialized write transaction: BEGIN IMMEDIATE, commit, rollback on error.

    Using an immediate transaction avoids a deferred read-to-write upgrade
    race between concurrent writers. The application-level DATA_LOCK keeps
    related read/modify/write sequences consistent; SQLite protects the file.
    """
    con = db()
    try:
        con.execute('BEGIN IMMEDIATE')
        yield con
        con.execute('COMMIT')
    except BaseException:
        try:
            con.execute('ROLLBACK')
        except sqlite3.Error:
            pass
        raise
    finally:
        con.close()


MAX_TEXT = 20_000
MAX_LOCALIZED_TEXT = 100_000
MAX_FACTS = 50
MAX_LIST_ITEMS = 100
GITHUB_OWNER_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z')
GITHUB_REPO_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z')
if (MAX_JSON_BODY < 1 or MAX_README_BYTES < MAX_README_CHARS
        or MAX_UPLOAD_BYTES < 1 or MAX_RESTORE_ARCHIVE_BYTES < 1
        or MAX_RESTORE_TOTAL_BYTES < MAX_UPLOAD_BYTES or MAX_RESTORE_FILES < 1
        or MAX_LOGIN_IPS < 100 or MAX_UPLOAD_FILES < 1
        or MAX_UPLOAD_TOTAL_BYTES < MAX_UPLOAD_BYTES
        or SQLITE_BUSY_TIMEOUT_MS < 1000 or SQLITE_BUSY_TIMEOUT_MS > 120_000
        or BACKUP_INTERVAL_HOURS < 0 or BACKUP_KEEP < 1 or BACKUP_MAX_AGE_DAYS < 1):
    raise RuntimeError('Invalid request/upload/restore/backup configuration')

async def read_json(request: Request, limit: int | None = None):
    limit = MAX_JSON_BODY if limit is None else limit
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(413, 'Request body too large')
    if not raw:
        raise HTTPException(400, 'JSON body required')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, 'Invalid JSON')
    if not isinstance(value, dict):
        raise HTTPException(400, 'JSON object required')
    return value


IDEMPOTENCY_TTL_SECONDS = 24 * 3600
_IDEMPOTENCY_KEY_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{7,199}\Z')


def idempotency_key(request: Request) -> str | None:
    key = (request.headers.get('idempotency-key') or '').strip()
    if not key:
        return None
    if not _IDEMPOTENCY_KEY_RE.fullmatch(key):
        raise HTTPException(400, 'Invalid Idempotency-Key header')
    return key


def idempotency_fingerprint(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def replay_idempotent(key: str | None, scope: str, fingerprint: str):
    """Return the stored response for a repeated request, if it exists."""
    if not key:
        return None
    with db_conn() as con:
        row = con.execute(
            'SELECT scope,request_hash,status,response,created_at FROM idempotency WHERE key=?', (key,)
        ).fetchone()
    if not row:
        return None
    if int(row['created_at']) < int(time.time()) - IDEMPOTENCY_TTL_SECONDS:
        with db_write() as con:
            con.execute('DELETE FROM idempotency WHERE key=?', (key,))
        return None
    if row['scope'] != scope or not hmac.compare_digest(
            str(row['request_hash']).encode('utf-8'), fingerprint.encode('utf-8')):
        raise HTTPException(409, 'Idempotency-Key was already used for a different request')
    try:
        payload = json.loads(row['response'])
    except (TypeError, ValueError):
        raise HTTPException(409, 'Stored idempotent response is invalid')
    return JSONResponse(payload, status_code=int(row['status']))


def remember_idempotent(con: sqlite3.Connection, key: str | None, scope: str,
                       fingerprint: str, status: int, payload: Any):
    """Store a completed mutation result in the current write transaction."""
    if not key:
        return
    now = int(time.time())
    con.execute(
        'INSERT OR IGNORE INTO idempotency(key,scope,request_hash,status,response,created_at) '
        'VALUES(?,?,?,?,?,?)',
        (key, scope, fingerprint, int(status), json.dumps(payload, ensure_ascii=False), now),
    )


def prune_idempotency(con: sqlite3.Connection):
    con.execute('DELETE FROM idempotency WHERE created_at < ?', (int(time.time()) - IDEMPOTENCY_TTL_SECONDS,))


TRUST_PROXY = os.getenv('CMS_TRUST_PROXY', 'false').lower() == 'true'
try:
    TRUSTED_PROXY_CIDRS = [ipaddress.ip_network(value.strip(), strict=False)
                           for value in os.getenv('CMS_TRUSTED_PROXY_CIDRS', '').split(',') if value.strip()]
except ValueError as exc:
    raise RuntimeError('CMS_TRUSTED_PROXY_CIDRS must contain valid IP/CIDR values') from exc


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else 'unknown'
    # Loopback is trusted for local reverse proxies; container proxies require an explicit CIDR allowlist.
    try:
        peer_ip = ipaddress.ip_address(peer)
        trusted_proxy = peer_ip.is_loopback or (
            TRUST_PROXY and any(peer_ip in network for network in TRUSTED_PROXY_CIDRS)
        )
        if trusted_proxy:
            forwarded = request.headers.get('x-forwarded-for', '').split(',')[-1].strip()
            if forwarded:
                return str(ipaddress.ip_address(forwarded))
    except ValueError:
        pass
    return peer

def bounded_int(value: Any, field: str, minimum: int = -100000, maximum: int = 100000) -> int:
    if isinstance(value, bool):
        raise HTTPException(400, f'Invalid {field}')
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, f'Invalid {field}')
    if result < minimum or result > maximum:
        raise HTTPException(400, f'Invalid {field}')
    return result

def validate_text(value: Any, field: str, limit: int = MAX_TEXT, required: bool = False,
                  strip: bool = True) -> str:
    if not isinstance(value, (str, int, float, bool)):
        raise HTTPException(400, f'Invalid {field}')
    result = str(value)
    if strip:
        result = result.strip()
    if required and not result.strip():
        raise HTTPException(400, f'{field} is required')
    if any(0xD800 <= ord(character) <= 0xDFFF for character in result):
        raise HTTPException(400, f'Invalid {field}')
    if len(result) > limit:
        raise HTTPException(413, f'{field} is too long')
    return result

def validate_origin(request: Request):
    origin = request.headers.get('origin')
    if not origin:
        raise HTTPException(403, 'Origin header is required')
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit(origin)
        expected_host = request.headers.get('host', '').lower()
        if (parsed.scheme not in ('http', 'https') or parsed.username or parsed.password
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment
                or parsed.netloc.lower() != expected_host):
            raise HTTPException(403, 'Cross-origin request rejected')
    except ValueError:
        raise HTTPException(403, 'Invalid Origin header')

def clean_localized_block(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise HTTPException(400, f'Invalid {field}')
    cleaned: dict[str, Any] = {}
    if 'type' in value:
        cleaned['type'] = validate_text(value['type'], f'{field} type', 300, strip=False)
    for key, limit in (('short', MAX_TEXT), ('body', MAX_LOCALIZED_TEXT)):
        if key in value:
            cleaned[key] = validate_text(value[key], f'{field} {key}', limit, strip=False)
    facts = value.get('facts', [])
    if not isinstance(facts, list) or len(facts) > MAX_FACTS:
        raise HTTPException(400, f'Invalid {field} facts')
    cleaned_facts = []
    for item in facts:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise HTTPException(400, f'Invalid {field} fact')
        cleaned_facts.append([
            validate_text(item[0], f'{field} fact label', 300, strip=False),
            validate_text(item[1], f'{field} fact value', 1000, strip=False),
        ])
    cleaned['facts'] = cleaned_facts
    return cleaned


_RELEASE_SORT_MODES = ('version', 'date', 'manual')
_RELEASE_VERSION_TOKEN_RE = re.compile(r'\d+|[^\d]+')


def _release_sort_mode(value: Any) -> str:
    """Return a supported public sort mode, falling back to version."""
    mode = str(value or '').strip().lower()
    return mode if mode in _RELEASE_SORT_MODES else 'version'


def _release_sort_mode_strict(value: Any) -> str:
    if value is None or value == '':
        return 'version'
    mode = str(value).strip().lower()
    if mode not in _RELEASE_SORT_MODES:
        raise HTTPException(400, 'Invalid release sort mode')
    return mode


def _release_publication_slug(value: Any) -> str:
    if value is None:
        return ''
    text = validate_text(value, 'release publication', 80).strip().lower()
    if not text:
        return ''
    if not _PUBLICATION_SLUG_RE.fullmatch(text):
        raise HTTPException(400, 'Некорректная публикация релиза')
    return text


def _release_order_value(value: Any) -> int | None:
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise HTTPException(400, 'Invalid release order')
    try:
        return max(0, min(1_000_000_000, int(value)))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Invalid release order')


def _release_version_text(value: Any) -> str:
    text = str(value or '').strip()
    text = re.sub(r'^[vV](?=\d)', '', text)
    return text.split('+', 1)[0]


def _release_version_parts(value: Any) -> tuple[str, str]:
    text = _release_version_text(value)
    dash = text.find('-')
    if dash > 0 and any(char.isdigit() for char in text[:dash]):
        return text[:dash], text[dash + 1:]
    match = re.match(r'^(\S*\d\S*)\s+(.+)$', text)
    if match:
        return match.group(1), match.group(2)
    return text, ''


def _release_version_tokens(text: str) -> list[tuple[int, Any]]:
    return [
        (0, int(token)) if token.isdigit() else (1, token.lower())
        for token in _RELEASE_VERSION_TOKEN_RE.findall(text)
    ]


def _compare_release_versions(left: Any, right: Any) -> int:
    """Natural version comparison with numeric components and pre-releases.

    Numeric-leading versions sort before arbitrary labels; labels are still
    ordered naturally, so existing nonstandard release names keep working.
    """
    left_text, right_text = _release_version_text(left), _release_version_text(right)
    left_rank = 0 if re.match(r'^\d', left_text) else 1
    right_rank = 0 if re.match(r'^\d', right_text) else 1
    if left_rank != right_rank:
        return -1 if left_rank < right_rank else 1
    left_core, left_pre = _release_version_parts(left)
    right_core, right_pre = _release_version_parts(right)
    left_core_tokens = _release_version_tokens(left_core)
    right_core_tokens = _release_version_tokens(right_core)
    if left_core_tokens != right_core_tokens:
        return -1 if left_core_tokens < right_core_tokens else 1
    # A final release is newer than its pre-release (1.3.10 > 1.3.10-beta).
    if left_pre == right_pre:
        return 0
    if not left_pre:
        return 1
    if not right_pre:
        return -1
    left_pre_tokens = _release_version_tokens(left_pre)
    right_pre_tokens = _release_version_tokens(right_pre)
    if left_pre_tokens == right_pre_tokens:
        return 0
    return -1 if left_pre_tokens < right_pre_tokens else 1


def _release_date_value(value: Any) -> float | None:
    text = str(value or '').strip()
    if not text:
        return None
    parsed = None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        parsed = None
    if parsed is not None:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    for fmt in ('%d.%m.%Y', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d', '%Y.%m.%d',
                '%Y-%m', '%Y'):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return None


def _release_sort_key(indexed: tuple[int, Any]) -> tuple[int, int]:
    index, item = indexed
    value = item.get('order') if isinstance(item, dict) else None
    if isinstance(value, bool):
        value = None
    try:
        order = int(value) if value not in (None, '') else index
    except (TypeError, ValueError):
        order = index
    return order, index


def sort_project_releases(downloads: Any, mode: str) -> list[Any]:
    """Return releases in the requested display order without mutating data."""
    items = downloads if isinstance(downloads, list) else []
    indexed = list(enumerate(items))
    mode = _release_sort_mode(mode)
    if mode == 'manual':
        return [item for _, item in sorted(indexed, key=_release_sort_key)]

    def compare(left: tuple[int, Any], right: tuple[int, Any]) -> int:
        left_index, left_item = left
        right_index, right_item = right
        left_value = left_item.get('version', '') if isinstance(left_item, dict) else ''
        right_value = right_item.get('version', '') if isinstance(right_item, dict) else ''
        if mode == 'date':
            left_value = left_item.get('date', '') if isinstance(left_item, dict) else ''
            right_value = right_item.get('date', '') if isinstance(right_item, dict) else ''
            left_date = _release_date_value(left_value)
            right_date = _release_date_value(right_value)
            if left_date is None and right_date is None:
                return left_index - right_index
            if left_date is None:
                return 1
            if right_date is None:
                return -1
            if left_date != right_date:
                return -1 if left_date > right_date else 1
            return left_index - right_index
        left_rank = 0 if re.match(r'^\d', _release_version_text(left_value)) else 1
        right_rank = 0 if re.match(r'^\d', _release_version_text(right_value)) else 1
        if left_rank != right_rank:
            return left_rank - right_rank
        result = _compare_release_versions(left_value, right_value)
        if result:
            return -result
        return left_index - right_index

    return [item for _, item in sorted(indexed, key=cmp_to_key(compare))]


def _project_release_publication_refs(payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return []
    downloads = payload.get('downloads')
    if not isinstance(downloads, list):
        return []
    refs: list[str] = []
    for item in downloads:
        if not isinstance(item, dict):
            continue
        slug = item.get('publication_slug')
        if isinstance(slug, str) and slug:
            refs.append(slug)
    return refs


def validate_project_release_publications(con: sqlite3.Connection, p: dict[str, Any],
                                           project_id: str = '') -> None:
    """Enforce one-publication-per-release and one-release-per-publication."""
    refs = _project_release_publication_refs(p)
    unique = set(refs)
    if len(unique) != len(refs):
        raise HTTPException(400, 'Одна публикация не может быть привязана к нескольким релизам')
    if not unique:
        return
    placeholders = ','.join('?' for _ in unique)
    found = {
        row['slug'] for row in con.execute(
            f'SELECT slug FROM publications WHERE slug IN ({placeholders})',
            list(unique),
        ).fetchall()
    }
    if found != unique:
        raise HTTPException(400, 'Связанная публикация не найдена')
    rows = con.execute(
        'SELECT id, payload FROM projects WHERE id<>?', (project_id or '',)
    ).fetchall()
    for row in rows:
        try:
            other = json.loads(row['payload'])
        except (TypeError, ValueError):
            continue
        if unique.intersection(_project_release_publication_refs(other)):
            raise HTTPException(409, 'Публикация уже привязана к релизу другого проекта')


def update_project_release_publication_links(con: sqlite3.Connection, old_slug: str,
                                             new_slug: str | None = None) -> None:
    """Clear or re-point release links after a publication is removed/renamed."""
    rows = con.execute('SELECT id, payload FROM projects').fetchall()
    changed_at = datetime.now(timezone.utc).isoformat()
    for row in rows:
        try:
            payload = json.loads(row['payload'])
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        downloads = payload.get('downloads')
        if not isinstance(downloads, list):
            continue
        changed = False
        for item in downloads:
            if isinstance(item, dict) and item.get('publication_slug') == old_slug:
                if new_slug:
                    item['publication_slug'] = new_slug
                else:
                    item.pop('publication_slug', None)
                changed = True
        if changed:
            con.execute(
                'UPDATE projects SET payload=?, updated_at=? WHERE id=?',
                (json.dumps(payload, ensure_ascii=False), changed_at, row['id']),
            )


def _decorate_public_releases(con: sqlite3.Connection | None,
                              downloads: list[Any]) -> list[Any]:
    slugs: list[str] = []
    for item in downloads:
        if not isinstance(item, dict):
            continue
        slug = item.get('publication_slug')
        if isinstance(slug, str) and slug and slug not in slugs:
            slugs.append(slug)
    published: dict[str, dict[str, str]] = {}
    if con is not None and slugs:
        placeholders = ','.join('?' for _ in slugs)
        rows = con.execute(
            'SELECT slug, title_ru, title_en FROM publications '
            f"WHERE status='published' AND slug IN ({placeholders})",
            slugs,
        ).fetchall()
        for row in rows:
            title_ru = row['title_ru'] or row['title_en'] or row['slug']
            title_en = row['title_en'] or row['title_ru'] or row['slug']
            published[row['slug']] = {
                'slug': row['slug'], 'title_ru': title_ru, 'title_en': title_en,
            }
    for item in downloads:
        if not isinstance(item, dict):
            continue
        slug = item.pop('publication_slug', '')
        publication = published.get(slug) if isinstance(slug, str) else None
        if publication is not None:
            item['publication'] = publication
    return downloads


def clean_project(p: dict[str, Any]):
    if not isinstance(p, dict):
        raise HTTPException(400, 'Project must be an object')
    pid = validate_text(p.get('id', ''), 'id', 64, True).lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', pid):
        raise HTTPException(400, 'Invalid project id')
    p['id'] = pid
    for field in ('title', 'kind', 'status', 'owner', 'repo', 'cover', 'credits', 'credits_en'):
        if field in p:
            max_length = 300 if field in ('title', 'status') else (12000 if field in ('credits', 'credits_en') else 500)
            p[field] = validate_text(p[field], field, max_length,
                                     required=(field == 'title'))
    owner = p.get('owner', '')
    repo = p.get('repo', '')
    if owner and (not isinstance(owner, str) or not GITHUB_OWNER_RE.fullmatch(owner)):
        raise HTTPException(400, 'Invalid GitHub owner')
    if repo and (not isinstance(repo, str) or not GITHUB_REPO_RE.fullmatch(repo)):
        raise HTTPException(400, 'Invalid GitHub repository')
    if not p.get('title'):
        raise HTTPException(400, 'Project title is required')
    p['ru']=clean_localized_block(p.get('ru'),'ru')
    p['en']=clean_localized_block(p.get('en'),'en')
    for field in ('description', 'description_en', 'short_description', 'short_description_en'):
        if field in p:
            p[field] = validate_text(p[field], field, MAX_TEXT)
    if 'rank' in p:
        try: p['rank'] = max(0, min(1_000_000, int(p['rank'])))
        except (TypeError, ValueError): raise HTTPException(400, 'Invalid rank')
    if p.get('category_rank') is not None:
        try: p['category_rank'] = max(0, min(1_000_000, int(p['category_rank'])))
        except (TypeError, ValueError): raise HTTPException(400, 'Invalid category rank')
    p.setdefault('downloads', []); p.setdefault('gallery', []); p.setdefault('contributors', [])
    p.setdefault('developers', []); p.setdefault('participants', []); p.setdefault('credits', ''); p.setdefault('credits_en', '')
    p.setdefault('readme', {'markdown':'','source':'manual','synced_at':None,'status':'empty'})
    for field in ('contributors','gallery','downloads','developers','participants'):
        if not isinstance(p[field], list) or len(p[field]) > MAX_LIST_ITEMS:
            raise HTTPException(400, f'Invalid {field}')
    p['developers'] = [validate_text(x, 'developer', 100).lstrip('@') for x in p['developers'] if str(x).strip()]
    participants=[]
    for item in p['participants']:
        if not isinstance(item, dict): raise HTTPException(400, 'Invalid participant')
        name=validate_text(item.get('name',''), 'participant name', 100, True).lstrip('@')
        contribution=validate_text(item.get('contribution',''), 'participant contribution', 1000)
        contribution_en=validate_text(item.get('contribution_en',''), 'participant contribution (EN)', 1000)
        participants.append({'name':name,'contribution':contribution,'contribution_en':contribution_en})
    p['participants']=participants
    p['gallery']=[validate_text(x,'gallery item',1000) for x in p['gallery']]
    downloads=[]
    release_limits = {
        'url': 2000, 'file': 2000, 'name': 300, 'version': 100,
        'date': 100, 'description': MAX_TEXT, 'platform': 100, 'size': 100,
        'notes': MAX_RELEASE_NOTES, 'notes_ru': MAX_RELEASE_NOTES, 'notes_en': MAX_RELEASE_NOTES,
    }
    for item in p['downloads']:
        if not isinstance(item,dict): raise HTTPException(400,'Invalid release')
        release={}
        for k,v in item.items():
            if k == 'order':
                order = _release_order_value(v)
                if order is not None:
                    release['order'] = order
            elif k == 'publication_slug':
                slug = _release_publication_slug(v)
                if slug:
                    release['publication_slug'] = slug
            elif k in release_limits:
                release[k]=validate_text(v,f'release {k}',release_limits[k], strip=False)
        downloads.append(release)
    p['downloads']=downloads
    p['release_sort']=_release_sort_mode_strict(p.get('release_sort'))
    readme=p.get('readme') or {}
    if not isinstance(readme,dict): raise HTTPException(400,'Invalid README')
    markdown=readme.get('markdown','')
    if not markdown:
        markdown=readme.get('markdown_ru') or readme.get('markdown_en') or ''
    p['readme']={**readme,
                 'markdown':validate_text(markdown,'README',MAX_README_CHARS,strip=False),
                 'markdown_ru':validate_text(readme.get('markdown_ru',markdown),'README RU',MAX_README_CHARS,strip=False),
                 'markdown_en':validate_text(readme.get('markdown_en',markdown),'README EN',MAX_README_CHARS,strip=False)}
    return p

def public_project(row, con=None):
    try:
        p=json.loads(row['payload'])
    except (TypeError, ValueError):
        p={}
    if not isinstance(p, dict):
        p={}
    mode=_release_sort_mode(p.get('release_sort'))
    p['release_sort']=mode
    p['downloads']=_decorate_public_releases(
        con, sort_project_releases(p.get('downloads'), mode)
    )
    readme=p.get('readme')
    p['readme']={'has_content': readme_has_content(readme) if isinstance(readme, dict) else False}
    p['published']=bool(row['published']); p['updatedAt']=row['updated_at']
    return p

def readme_has_content(readme: Any) -> bool:
    if not isinstance(readme, dict):
        return False
    return any(str(readme.get(key) or '').strip() for key in ('markdown', 'markdown_ru', 'markdown_en'))


def merge_readme(existing: Any, incoming: Any) -> dict[str, Any]:
    """Keep stored README text when a client omits a language field."""
    base = existing if isinstance(existing, dict) else {}
    if not isinstance(incoming, dict):
        return dict(base)
    merged = {**base, **incoming}
    for key in ('markdown', 'markdown_ru', 'markdown_en'):
        if key not in incoming and key in base:
            merged[key] = base[key]
    return merged


def require_admin(request: Request):
    raw=request.cookies.get('cms_session','')
    if not raw: raise HTTPException(401,'Authentication required')
    digest=hashlib.sha256(raw.encode()).hexdigest()
    with db_conn() as con:
        row=con.execute('SELECT * FROM sessions WHERE token_hash=?',(digest,)).fetchone()
    if not row or row['expires_at'] < int(time.time()): raise HTTPException(401,'Session expired')
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        csrf=request.headers.get('x-csrf-token','')
        if not hmac.compare_digest(csrf.encode('utf-8', 'surrogatepass'), str(row['csrf']).encode('utf-8')):
            raise HTTPException(403,'CSRF validation failed')
    return row


# ---------------------------------------------------------------------------
# Publications
# ---------------------------------------------------------------------------

_PUBLICATION_SLUG_RE = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?\Z')
_PUBLICATION_TRANSLIT = str.maketrans({
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
})


def _publication_slugify(value: Any, fallback: str = 'publication') -> str:
    text = unicodedata.normalize('NFKD', str(value or '')).lower()
    text = text.translate(_PUBLICATION_TRANSLIT)
    text = text.encode('ascii', 'ignore').decode('ascii')
    text = re.sub(r'[^a-z0-9]+', '-', text).strip('-')
    return (text[:80].strip('-') or fallback)


def _publication_validate_slug(value: Any) -> str:
    text = validate_text(value, 'slug', 80).lower()
    if not _PUBLICATION_SLUG_RE.fullmatch(text):
        raise HTTPException(400, 'Некорректный URL-slug')
    return text


def _publication_unique_slug(con: sqlite3.Connection, base: str, current: str | None = None) -> str:
    candidate = base
    index = 2
    while con.execute(
        'SELECT 1 FROM publications WHERE slug=? AND slug<>?',
        (candidate, current or ''),
    ).fetchone():
        suffix = f'-{index}'
        candidate = f'{base[:80 - len(suffix)].rstrip("-")}{suffix}'
        index += 1
    return candidate


def _publication_text(value: Any, field: str, limit: int, required: bool = False,
                      strip: bool = True) -> str:
    if value is None:
        value = ''
    return validate_text(value, field, limit, required=required, strip=strip)


def _publication_date_value(value: Any, field: str = 'published_at') -> str | None:
    if value is None or value == '':
        return None
    text = validate_text(value, field, 80).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        raise HTTPException(400, 'Некорректная дата публикации')
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def _publication_cover_value(value: Any) -> str:
    if value is None:
        value = ''
    text = validate_text(value, 'cover', 1000).strip()
    if not text:
        return ''
    if text.startswith('/') and not text.startswith('//'):
        return text
    try:
        parsed = urlsplit(text)
    except ValueError:
        raise HTTPException(400, 'Некорректная ссылка на обложку')
    if parsed.scheme.lower() != 'https' or not parsed.netloc:
        raise HTTPException(400, 'Некорректная ссылка на обложку')
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise HTTPException(400, 'Некорректная ссылка на обложку')
    return text


def _publication_category_row(con: sqlite3.Connection, slug: str):
    if not isinstance(slug, str) or not _PUBLICATION_SLUG_RE.fullmatch(slug):
        raise HTTPException(400, 'Некорректная категория публикации')
    row = con.execute(
        'SELECT * FROM publication_categories WHERE slug=?', (slug,)
    ).fetchone()
    if not row:
        raise HTTPException(400, 'Категория публикации не найдена')
    return row


def _publication_tag_slugs(con: sqlite3.Connection, values: Any) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > MAX_PUBLICATION_TAGS:
        raise HTTPException(400, 'Некорректный список тегов')
    slugs: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise HTTPException(400, 'Некорректный тег')
        slug = value.strip().lower()
        if not _PUBLICATION_SLUG_RE.fullmatch(slug):
            raise HTTPException(400, 'Некорректный тег')
        if slug not in slugs:
            slugs.append(slug)
    if slugs:
        placeholders = ','.join('?' for _ in slugs)
        found = {row['slug'] for row in con.execute(
            f'SELECT slug FROM publication_tags WHERE slug IN ({placeholders})', slugs
        ).fetchall()}
        if len(found) != len(slugs):
            raise HTTPException(400, 'Один или несколько тегов не найдены')
    return slugs


def _publication_project_info(con: sqlite3.Connection, project_id: Any,
                              require_published: bool = False):
    if project_id is None or project_id == '':
        return None
    if not isinstance(project_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id):
        raise HTTPException(400, 'Некорректный проект публикации')
    row = con.execute(
        'SELECT id,payload,published FROM projects WHERE id=?', (project_id,)
    ).fetchone()
    if not row:
        raise HTTPException(400, 'Проект публикации не найден')
    if require_published and not bool(row['published']):
        raise HTTPException(400, 'Проект публикации ещё не опубликован')
    try:
        payload = json.loads(row['payload'])
    except (TypeError, ValueError):
        payload = {}
    title = str(payload.get('title') or row['id']) if isinstance(payload, dict) else row['id']
    return {'id': row['id'], 'title': title, 'published': bool(row['published'])}


def _publication_pick(row, field: str, lang: str) -> str:
    primary = row[f'{field}_{lang}'] if lang in ('ru', 'en') else row[f'{field}_ru']
    if primary:
        return str(primary)
    fallback = row[f'{field}_ru'] or row[f'{field}_en']
    return str(fallback or '')


def _publication_summary_from_content(content: str, limit: int = 220) -> str:
    if not content or not str(content).strip():
        return ''
    rendered = render_visual_markdown(str(content))
    plain = re.sub(r'<[^>]+>', ' ', rendered)
    plain = html.unescape(plain)
    plain = re.sub(r'\s+', ' ', plain).strip()
    if len(plain) > limit:
        plain = plain[:limit].rsplit(' ', 1)[0].rstrip() + '…'
    return plain


def _publication_tags_for(con: sqlite3.Connection, slug: str) -> list[sqlite3.Row]:
    return con.execute(
        'SELECT t.* FROM publication_tag_links l '
        'JOIN publication_tags t ON t.slug=l.tag_slug '
        'WHERE l.publication_slug=? ORDER BY t.slug',
        (slug,),
    ).fetchall()


def _publication_project_public(con: sqlite3.Connection, project_id: Any):
    if not project_id:
        return None
    try:
        info = _publication_project_info(con, project_id)
    except HTTPException:
        return None
    if not info or not info['published']:
        return None
    return {'id': info['id'], 'title': info['title']}


def _publication_category_public(row: sqlite3.Row, lang: str) -> dict:
    return {
        'slug': row['slug'],
        'name': str(row[f'name_{lang}'] if lang in ('ru', 'en') else row['name_ru']) or row['slug'],
    }


def _publication_tag_public(row: sqlite3.Row, lang: str) -> dict:
    return {
        'slug': row['slug'],
        'name': str(row[f'name_{lang}'] if lang in ('ru', 'en') else row['name_ru']) or row['slug'],
    }


def _publication_admin_dict(con: sqlite3.Connection, row: sqlite3.Row,
                            include_content: bool = False) -> dict:
    category = con.execute(
        'SELECT * FROM publication_categories WHERE slug=?', (row['category_slug'],)
    ).fetchone()
    tags = _publication_tags_for(con, row['slug'])
    try:
        project = _publication_project_info(con, row['project_id'])
    except HTTPException:
        project = None
    item = {
        'slug': row['slug'],
        'title_ru': row['title_ru'],
        'title_en': row['title_en'],
        'summary_ru': row['summary_ru'],
        'summary_en': row['summary_en'],
        'category_slug': row['category_slug'],
        'category_name_ru': category['name_ru'] if category else row['category_slug'],
        'category_name_en': category['name_en'] if category else row['category_slug'],
        'tags': [tag['slug'] for tag in tags],
        'tag_names': [{'slug': tag['slug'], 'name_ru': tag['name_ru'], 'name_en': tag['name_en']}
                      for tag in tags],
        'project_id': row['project_id'] or '',
        'project_title': project['title'] if project else '',
        'cover': row['cover'],
        'status': row['status'],
        'published_at': row['published_at'],
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
        'is_update': row['category_slug'] == 'update',
    }
    if include_content:
        item.update({
            'content_ru': row['content_ru'],
            'content_en': row['content_en'],
        })
    return item


def _publication_public_dict(con: sqlite3.Connection, row: sqlite3.Row, lang: str,
                             include_content: bool = False) -> dict:
    category = con.execute(
        'SELECT * FROM publication_categories WHERE slug=?', (row['category_slug'],)
    ).fetchone()
    tags = _publication_tags_for(con, row['slug'])
    project = _publication_project_public(con, row['project_id'])
    content = _publication_pick(row, 'content', lang)
    summary = _publication_pick(row, 'summary', lang)
    if not summary.strip():
        summary = _publication_summary_from_content(content)
    item = {
        'slug': row['slug'],
        'title': _publication_pick(row, 'title', lang),
        'summary': summary,
        'published_at': row['published_at'],
        'category': _publication_category_public(category, lang) if category else {
            'slug': row['category_slug'], 'name': row['category_slug'],
        },
        'tags': [_publication_tag_public(tag, lang) for tag in tags],
        'project': project,
        'cover': row['cover'],
        'is_update': row['category_slug'] == 'update',
    }
    if include_content:
        item['content_html'] = render_visual_markdown(content)
    return item


def _publication_page_meta(page: str, lang: str, title: str, description: str,
                           canonical: str, cover: str = '',
                           og_type: str = 'article') -> str:
    """Inject server-side SEO metadata into a publication page shell."""
    def safe(value: Any) -> str:
        return html.escape(str(value or ''), quote=True)

    title = str(title or '').strip() or ('Публикации - stakanyash' if lang == 'ru'
                                         else 'Publications - stakanyash')
    description = re.sub(r'\s+', ' ', str(description or '')).strip()[:300] or title
    page = re.sub(r'<html lang="[^"]*"', f'<html lang="{lang}"', page, count=1,
                  flags=re.I)
    page = re.sub(r'<title>.*?</title>', lambda match: f'<title>{safe(title)}</title>',
                  page, count=1, flags=re.I | re.S)
    page = re.sub(
        r'<meta name="description" content="[^"]*">',
        lambda match: f'<meta name="description" content="{safe(description)}">',
        page, count=1, flags=re.I,
    )
    page = re.sub(
        r'<link rel="canonical" href="[^"]*">',
        lambda match: f'<link rel="canonical" href="{safe(canonical)}">',
        page, count=1, flags=re.I,
    )
    page = re.sub(
        r'<meta property="og:type" content="[^"]*">',
        lambda match: f'<meta property="og:type" content="{safe(og_type)}">',
        page, count=1, flags=re.I,
    )
    for prop, value in (
        ('og:title', title),
        ('og:description', description),
        ('og:url', canonical),
    ):
        page = re.sub(
            rf'<meta property="{re.escape(prop)}" content="[^"]*">',
            lambda match, prop=prop, value=value: f'<meta property="{prop}" content="{safe(value)}">',
            page, count=1, flags=re.I,
        )
    if cover:
        absolute = cover if cover.startswith(('http://', 'https://')) else f'https://stakanyash.ru{cover}'
        page = re.sub(
            r'<meta property="og:image" content="[^"]*">',
            lambda match: f'<meta property="og:image" content="{safe(absolute)}">',
            page, count=1, flags=re.I,
        )
        if 'property="og:image"' not in page:
            page = page.replace(
                '</head>',
                f'<meta property="og:image" content="{safe(absolute)}"></head>',
                1,
            )
    return page


def _publication_prepare(con: sqlite3.Connection, raw: Any,
                         existing: sqlite3.Row | None = None) -> dict:
    if not isinstance(raw, dict):
        raise HTTPException(400, 'Публикация должна быть объектом')

    def value(key: str, default: Any = '') -> Any:
        if key in raw:
            return raw[key]
        if existing is not None and key in existing.keys():
            return existing[key]
        return default

    title_ru = _publication_text(value('title_ru'), 'title_ru', MAX_PUBLICATION_TITLE,
                                 strip=True)
    title_en = _publication_text(value('title_en'), 'title_en', MAX_PUBLICATION_TITLE,
                                 strip=True)
    summary_ru = _publication_text(value('summary_ru'), 'summary_ru',
                                   MAX_PUBLICATION_SUMMARY, strip=True)
    summary_en = _publication_text(value('summary_en'), 'summary_en',
                                   MAX_PUBLICATION_SUMMARY, strip=True)
    content_ru = _publication_text(value('content_ru'), 'content_ru',
                                   MAX_PUBLICATION_CONTENT, strip=False)
    content_en = _publication_text(value('content_en'), 'content_en',
                                   MAX_PUBLICATION_CONTENT, strip=False)
    status = str(value('status', 'draft')).strip().lower()
    if status not in ('draft', 'published'):
        raise HTTPException(400, 'Некорректный статус публикации')

    category_slug = str(value('category_slug', '')).strip().lower()
    category = _publication_category_row(con, category_slug)

    tag_values = value('tags', None)
    if tag_values is None and existing is not None:
        tag_values = [tag['slug'] for tag in _publication_tags_for(con, existing['slug'])]
    tags = _publication_tag_slugs(con, tag_values)

    project_id = value('project_id', '')
    project_id = str(project_id).strip() if project_id is not None else ''
    project = _publication_project_info(con, project_id)
    cover = _publication_cover_value(value('cover', ''))
    published_at = _publication_date_value(value('published_at', None))

    if status == 'published':
        if not title_ru.strip():
            raise HTTPException(400, 'Для публикации нужен заголовок RU')
        if not content_ru.strip():
            raise HTTPException(400, 'Для публикации нужен текст RU')
        if category_slug == 'update' and not project_id:
            raise HTTPException(400, 'Для категории «Обновление» выбери проект')
        if project_id and not project['published']:
            raise HTTPException(400, 'Проект для публикации ещё не опубликован')
        if not published_at:
            published_at = datetime.now(timezone.utc).isoformat()

    requested_slug = raw.get('slug', None)
    if requested_slug is None and existing is not None:
        slug = existing['slug']
    elif isinstance(requested_slug, str) and requested_slug.strip():
        slug = _publication_validate_slug(requested_slug)
        if con.execute(
            'SELECT 1 FROM publications WHERE slug=? AND slug<>?',
            (slug, existing['slug'] if existing is not None else ''),
        ).fetchone():
            raise HTTPException(409, 'Такой URL-slug уже занят')
    else:
        base = _publication_slugify(title_ru or title_en or 'publication')
        slug = _publication_unique_slug(
            con, base, existing['slug'] if existing is not None else None
        )

    return {
        'slug': slug,
        'title_ru': title_ru,
        'title_en': title_en,
        'summary_ru': summary_ru,
        'summary_en': summary_en,
        'content_ru': content_ru,
        'content_en': content_en,
        'category_slug': category['slug'],
        'tags': tags,
        'project_id': project_id,
        'cover': cover,
        'status': status,
        'published_at': published_at,
    }

async def sync_one_readme(project_id: str, allow_manual: bool = False):
    if RESTORE_IN_PROGRESS.is_set():
        return False
    with db_conn() as con:
        row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
    if not row:
        return False
    p=json.loads(row['payload'])
    owner=p.get('owner'); repo=p.get('repo')
    readme_state=p.get('readme') or {}
    if readme_state.get('source') == 'manual' and readme_has_content(readme_state) and not allow_manual:
        return False
    if (not isinstance(owner, str) or not GITHUB_OWNER_RE.fullmatch(owner)
            or not isinstance(repo, str) or not GITHUB_REPO_RE.fullmatch(repo)):
        return False
    urls=[f'https://raw.githubusercontent.com/{owner}/{repo}/HEAD/README.md',f'https://raw.githubusercontent.com/{owner}/{repo}/main/README.md',f'https://raw.githubusercontent.com/{owner}/{repo}/master/README.md']
    content=None; source=None
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), follow_redirects=False, trust_env=False,
                                  headers={'User-Agent':'stakanyash-CMS/1.0'}) as client:
        for url in urls:
            try:
                async with client.stream('GET', url) as r:
                    if r.status_code != 200:
                        continue
                    chunks = []
                    received = 0
                    too_large = False
                    async for chunk in r.aiter_bytes():
                        received += len(chunk)
                        if received > MAX_README_CHARS:
                            too_large = True
                            break
                        chunks.append(chunk)
                    if not too_large:
                        candidate = b''.join(chunks).decode(r.encoding or 'utf-8', errors='replace')
                        if candidate.strip():
                            content = candidate
                            source = url
                            break
            except httpx.HTTPError:
                continue
    if RESTORE_IN_PROGRESS.is_set():
        return False
    stamp=datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_write() as con:
            latest=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
            if not latest:
                return False
            latest_project=json.loads(latest['payload'])
            latest_readme=latest_project.get('readme') or {}
            if latest_readme.get('source') == 'manual' and readme_has_content(latest_readme) and not allow_manual:
                return False
            readme_state=latest_project.get('readme')
            if not isinstance(readme_state,dict):
                readme_state={}
                latest_project['readme']=readme_state
            if content is None:
                readme_state['status']='sync-error'
                readme_state['last_attempt_at']=stamp
                readme_state['last_error']='Автоматическая синхронизация не удалась; предыдущая версия сохранена.'
            else:
                # A GitHub README is the English version; never drop the Russian text.
                readme_state.update({'markdown':content,'markdown_en':content,'source':'github',
                                     'source_url':source,'synced_at':stamp,
                                     'last_attempt_at':stamp,'status':'synced','last_error':None})
            con.execute('UPDATE projects SET payload=?,updated_at=? WHERE id=?',
                        (json.dumps(latest_project,ensure_ascii=False),stamp,project_id))
    return content is not None

async def readme_scheduler():
    while True:
        try:
            if RESTORE_IN_PROGRESS.is_set():
                await asyncio.sleep(1)
                continue
            with db_conn() as con:
                rows=con.execute('SELECT id,payload FROM projects').fetchall()
            now=datetime.now(timezone.utc)
            for row in rows:
                p=json.loads(row['payload']); readme=p.get('readme') or {}
                if readme.get('source') == 'manual' and readme_has_content(readme):
                    continue
                attempted=readme.get('last_attempt_at') or readme.get('synced_at')
                due=not attempted
                if attempted:
                    try: due=(now-datetime.fromisoformat(attempted.replace('Z','+00:00'))).total_seconds() >= README_SYNC_HOURS*3600
                    except Exception: due=True
                if due and p.get('owner') and p.get('repo'):
                    await sync_one_readme(row['id'])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception('README scheduler error: %s', exc)
        await asyncio.sleep(3600)

def _remove_path(path: Path):
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def _fsync_directory(directory: Path):
    try:
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        pass


def _write_restore_marker(state: dict[str, Any]):
    RESTORE_MARKER.parent.mkdir(parents=True, exist_ok=True)
    temporary = RESTORE_MARKER.with_name(RESTORE_MARKER.name + '.' + secrets.token_hex(6) + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as output:
            json.dump(state, output, separators=(',', ':'))
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, RESTORE_MARKER)
        _fsync_directory(RESTORE_MARKER.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _cleanup_stale_temp_dirs():
    for prefix in ('cms-restore-', 'cms-backup-'):
        for candidate in DB_PATH.parent.glob(prefix + '*'):
            if candidate.is_dir() and not candidate.is_symlink():
                shutil.rmtree(candidate, ignore_errors=True)


def _recover_interrupted_restore():
    # Roll back an interrupted restore before the app starts serving requests.
    if not RESTORE_MARKER.exists():
        return
    try:
        state = json.loads(RESTORE_MARKER.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise RuntimeError('Restore recovery marker is unreadable; keep the CMS offline and recover /data manually') from exc
    if not isinstance(state, dict) or type(state.get('had_db')) is not bool or type(state.get('had_uploads')) is not bool:
        raise RuntimeError('Restore recovery marker is invalid; keep the CMS offline and recover /data manually')

    safety_name = state.get('safety_db')
    old_uploads_name = state.get('old_uploads')
    if state['had_db']:
        expected = rf'{re.escape(DB_PATH.stem)}\.pre-restore-[0-9a-f]{{12}}{re.escape(DB_PATH.suffix)}'
        if not isinstance(safety_name, str) or not re.fullmatch(expected, safety_name):
            raise RuntimeError('Restore recovery marker has an invalid database backup path')
        safety_db = DB_PATH.parent / safety_name
        if not safety_db.is_file():
            raise RuntimeError('Pre-restore database snapshot is missing; keep the CMS offline')
    else:
        safety_db = None

    if state['had_uploads']:
        expected = rf'{re.escape(UPLOAD_DIR.name)}\.pre-restore-[0-9a-f]{{12}}'
        if not isinstance(old_uploads_name, str) or not re.fullmatch(expected, old_uploads_name):
            raise RuntimeError('Restore recovery marker has an invalid uploads backup path')
        old_uploads = UPLOAD_DIR.parent / old_uploads_name
    else:
        old_uploads = None

    if state['had_uploads']:
        if old_uploads.exists() or old_uploads.is_symlink():
            _remove_path(UPLOAD_DIR)
            os.replace(old_uploads, UPLOAD_DIR)
        elif not UPLOAD_DIR.exists():
            raise RuntimeError('Both active and pre-restore uploads are missing; keep the CMS offline')
    else:
        _remove_path(UPLOAD_DIR)

    if state['had_db']:
        recovery_tmp = DB_PATH.with_name(DB_PATH.name + '.' + secrets.token_hex(6) + '.recovery-tmp')
        try:
            shutil.copy2(safety_db, recovery_tmp)
            _remove_db_sidecars()
            os.replace(recovery_tmp, DB_PATH)
            _remove_db_sidecars()
        finally:
            recovery_tmp.unlink(missing_ok=True)
    else:
        _remove_db_sidecars()
        DB_PATH.unlink(missing_ok=True)

    _fsync_directory(UPLOAD_DIR.parent)
    _fsync_directory(DB_PATH.parent)
    RESTORE_MARKER.unlink()
    _fsync_directory(RESTORE_MARKER.parent)
    logger.info('Interrupted restore rolled back to the previous database and uploads.')


@app.on_event('startup')
async def startup():
    if not ADMIN_PASSWORD_HASH.startswith('$argon2id$'):
        raise RuntimeError('Set CMS_ADMIN_PASSWORD_HASH to an Argon2id password hash; see DEPLOYMENT.md')
    try:
        password_parameters = extract_parameters(ADMIN_PASSWORD_HASH)
    except (argon2_exceptions.InvalidHashError, TypeError) as exc:
        raise RuntimeError('CMS_ADMIN_PASSWORD_HASH is not a valid Argon2id hash') from exc
    if (password_parameters.type is not Argon2Type.ID or password_parameters.time_cost < 3
            or password_parameters.memory_cost < 65536 or password_parameters.parallelism < 1):
        raise RuntimeError('CMS_ADMIN_PASSWORD_HASH must use Argon2id with time_cost >= 3 and memory_cost >= 65536 KiB')
    if (SESSION_DAYS < 1 or SESSION_DAYS > 90 or README_SYNC_HOURS < 1
            or LOGIN_MAX_FAILURES < 1 or LOGIN_LOCK_SECONDS < 1):
        raise RuntimeError('Invalid session/login/README synchronization configuration')
    if not PROJECT_TEMPLATE.is_file():
        raise RuntimeError(f'Public project template not found: {PROJECT_TEMPLATE}')
    if DB_PATH.is_symlink() or UPLOAD_DIR.is_symlink() or BACKUP_DIR.is_symlink():
        raise RuntimeError('CMS database, upload and backup paths must not be symbolic links')
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _recover_interrupted_restore()
    _cleanup_stale_temp_dirs()
    _cleanup_release_downloads()
    # Startup must never delete or rewrite user projects. A fresh database is
    # naturally empty; legacy records are preserved for explicit admin review.
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(UPLOAD_DIR, 0o700)
    except OSError:
        pass
    with db_write() as con:
        mode = con.execute('PRAGMA journal_mode').fetchone()[0]
        if str(mode).lower() != 'wal':
            logger.warning('SQLite journal mode is %s (WAL is unavailable on this filesystem)', mode)
        con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('data_preservation_v1','done')")
        defaults = [('tool','Инструмент','Tool',10),('software','Программа','Software',20),('mod','Модификация','Mod',30),('game','Игра','Game',40)]
        con.executemany('INSERT OR IGNORE INTO categories(tag,name_ru,name_en,sort_order) VALUES(?,?,?,?)', defaults)
        now_iso = datetime.now(timezone.utc).isoformat()
        con.executemany(
            'INSERT OR IGNORE INTO publication_categories(slug,name_ru,name_en,sort_order,created_at) '
            'VALUES(?,?,?,?,?)',
            [(slug, name_ru, name_en, order, now_iso)
             for slug, name_ru, name_en, order in DEFAULT_PUBLICATION_CATEGORIES],
        )
        con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('maintenance_enabled','0')")
        con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('maintenance_message','Сайт временно находится на техническом обслуживании.')")
        prune_idempotency(con)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(BACKUP_DIR, 0o700)
    except OSError:
        pass
    _regenerate_published_pages()
    app.state.readme_task = asyncio.create_task(readme_scheduler())
    app.state.backup_task = asyncio.create_task(backup_scheduler())

@app.on_event('shutdown')
async def shutdown():
    for attribute in ('readme_task', 'backup_task'):
        task = getattr(app.state, attribute, None)
        if task:
            task.cancel()
    for task in list(_RELEASE_TASKS):
        task.cancel()

def maintenance_state():
    with db_conn() as con:
        rows = dict((r['key'], r['value']) for r in con.execute(
            "SELECT key,value FROM app_meta WHERE key IN ('maintenance_enabled','maintenance_message')"))
    return rows.get('maintenance_enabled') == '1', rows.get('maintenance_message','Сайт временно находится на техническом обслуживании.')


def site_setting(key: str, default: str = '') -> str:
    with db_conn() as con:
        row = con.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
    return str(row['value']) if row else default

def maintenance_html(message: str, nonce: str):
    safe=__import__('html').escape(message).replace('\n','<br>')
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#171a1c"><meta name="description" content="Техническое обслуживание сайта stakanyash."><title>stakanyash</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap" rel="stylesheet"><style nonce="{nonce}">:root{{color-scheme:dark;--bg:#171a1c;--text:#f2eee8;--muted:#a9aaa5;--peach:#efa68e;--teal:#78b9b6}}*{{box-sizing:border-box}}html,body{{min-height:100%}}body{{min-height:100vh;margin:0;display:grid;place-items:center;overflow:auto;padding:28px;color:var(--text);background:radial-gradient(ellipse at 78% 12%,rgba(104,75,67,.2),transparent 34%),radial-gradient(ellipse at 12% 88%,rgba(69,128,126,.10),transparent 30%),var(--bg);font-family:'DM Sans',sans-serif;position:relative}}body:before,body:after{{content:'';position:fixed;pointer-events:none;border:1px solid rgba(239,166,142,.07);border-radius:50%}}body:before{{width:580px;height:580px;right:-310px;top:-290px}}body:after{{width:390px;height:390px;left:-260px;bottom:-240px;border-color:rgba(120,185,182,.08)}}main{{position:relative;z-index:1;text-align:center;max-width:760px;animation:appear .8s ease both}}h1{{margin:0;font:700 clamp(25px,4vw,42px)/1.25 Manrope,sans-serif;letter-spacing:-1.5px}}h1 span{{color:var(--peach)}}.message{{margin:22px auto 0;color:var(--muted);font-size:16px;line-height:1.8;white-space:normal}}.accent{{width:42px;height:2px;margin:25px auto 0;border-radius:2px;background:linear-gradient(90deg,var(--peach),var(--teal));opacity:.9}}.socials{{display:flex;justify-content:center;flex-wrap:wrap;gap:19px;margin-top:22px}}.socials a{{color:var(--muted);font:500 12px/1.5 'DM Sans',sans-serif;text-decoration:none;letter-spacing:.04em;transition:color .2s}}.socials a:hover,.socials a:focus-visible{{color:var(--peach)}}@keyframes appear{{from{{opacity:0;transform:translateY(9px)}}to{{opacity:1;transform:translateY(0)}}}}@media(prefers-reduced-motion:reduce){{*,*:before,*:after{{animation-duration:.01ms!important}}}}</style></head><body><main><h1>Сайт временно <span>недоступен.</span></h1><div class="accent" aria-hidden="true"></div><p class="message">{safe}</p><nav class="socials" aria-label="Социальные сети"><a href="https://github.com/stakanyash" target="_blank" rel="noopener noreferrer">GitHub</a><a href="https://www.youtube.com/@stakanyash" target="_blank" rel="noopener noreferrer">YouTube</a><a href="https://t.me/stakanyasher" target="_blank" rel="noopener noreferrer">Telegram</a><a href="https://discord.gg/asptBfyAWU" target="_blank" rel="noopener noreferrer">Discord</a><a href="https://vk.ru/stakanyash" target="_blank" rel="noopener noreferrer">VK</a></nav></main></body></html>'''

@app.middleware('http')
async def security_and_maintenance(request: Request, call_next):
    path = request.url.path
    if RESTORE_IN_PROGRESS.is_set() and path != '/health':
        return add_security_headers(JSONResponse({'detail':'Восстановление выполняется. Повтори запрос позже.'}, status_code=503))
    if request.method in ('GET', 'HEAD'):
        trailing_target = _PUBLIC_TRAILING_SLASH_REDIRECTS.get(path)
        if trailing_target:
            query = request.url.query
            target = f'{trailing_target}?{query}' if query else trailing_target
            return add_security_headers(RedirectResponse(target, status_code=301))
    length = request.headers.get('content-length')
    content_type = request.headers.get('content-type','').lower()
    if request.method in ('POST', 'PUT', 'PATCH') and content_type.startswith(('application/json', 'multipart/form-data')):
        if not length:
            return add_security_headers(JSONResponse({'detail':'Content-Length required'}, status_code=411))
        try:
            content_length = int(length)
            if content_length < 0:
                raise ValueError
        except ValueError:
            return add_security_headers(JSONResponse({'detail':'Invalid Content-Length'}, status_code=400))
        if content_type.startswith('application/json'):
            json_limit = (MAX_PROJECT_JSON_BODY
                          if path.startswith('/api/admin/projects') or path == '/api/admin/markdown-preview'
                          else MAX_JSON_BODY)
            if content_length > json_limit:
                return add_security_headers(JSONResponse({'detail':'Request body too large'}, status_code=413))
        if content_type.startswith('multipart/form-data'):
            max_multipart = (MAX_RESTORE_ARCHIVE_BYTES if path == '/api/admin/restore'
                             else MAX_UPLOAD_BYTES) + 2 * 1024 * 1024
            if content_length > max_multipart:
                return add_security_headers(JSONResponse({'detail':'Multipart request too large'}, status_code=413))
    if request.method in ('POST','PUT','PATCH','DELETE'):
        try:
            validate_origin(request)
        except HTTPException as exc:
            return add_security_headers(JSONResponse({'detail':exc.detail}, status_code=exc.status_code))
    request.state.csp_nonce = secrets.token_urlsafe(18)
    if path == '/health':
        enabled, message = False, ''
    else:
        enabled, message = maintenance_state()
    allowed = (
    	path == '/admin'
    	or path.startswith('/admin/')
    	or path.startswith('/api/admin/')
    	or path.startswith('/api/media/')
    	or path == '/health'
        or path.startswith('/assets/')
        or path.startswith('/scripts/')
        or path.startswith('/styles/')
    )
    if enabled and not allowed:
        response = HTMLResponse(maintenance_html(message, request.state.csp_nonce), status_code=503,
                                headers={'Retry-After':'3600','Cache-Control':'no-store'})
    else:
        response = await call_next(request)
    if path == '/admin' or path.startswith('/admin/') or path.startswith('/api/admin/'):
        response.headers['Cache-Control'] = 'no-store'
    return add_security_headers(response, getattr(request.state, 'csp_nonce', None),
                                allow_framing=(path == '/admin/visual-preview'))

# Register after the path-aware middleware so Host validation executes first.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

def add_security_headers(response, nonce=None, allow_framing=False):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN' if allow_framing else 'DENY')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
    response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    nonce = nonce or secrets.token_urlsafe(18)
    frame_ancestors = "'self'" if allow_framing else "'none'"
    response.headers['Content-Security-Policy'] = (
        f"default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors {frame_ancestors}; "
        "form-action 'self'; img-src 'self' data: https:; font-src 'self' https://fonts.gstatic.com data:; "
        f"style-src 'self' 'nonce-{nonce}' https://fonts.googleapis.com; "
        f"script-src 'self' 'nonce-{nonce}'; connect-src 'self'; upgrade-insecure-requests"
    )
    if response.status_code >= 400:
        response.headers.setdefault('Cache-Control','no-store')
    return response


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    # FastAPI's default payload is a list of dicts. The admin UI needs a short
    # string, so expose a stable error object without leaking internals.
    messages = []
    for error in exc.errors()[:10]:
        location = '.'.join(str(part) for part in error.get('loc', ()) if part != 'body')
        message = str(error.get('msg', 'Invalid value'))
        messages.append(f'{location}: {message}' if location else message)
    detail = '; '.join(messages) or 'Invalid request data'
    return add_security_headers(JSONResponse({'detail': detail}, status_code=422))


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.exception('Unhandled API error on %s %s', request.method, request.url.path)
    return add_security_headers(JSONResponse({'detail': 'Internal server error'}, status_code=500))

@app.get('/health')
def health(): return {'status':'ok'}

@app.get('/sitemap.xml')
def sitemap():
    from xml.etree.ElementTree import Element, SubElement, tostring
    root = Element('urlset', {'xmlns':'http://www.sitemaps.org/schemas/sitemap/0.9'})
    urls = [
        f'{PUBLIC_BASE_URL}/',
        f'{PUBLIC_BASE_URL}/projects',
        f'{PUBLIC_BASE_URL}/publications',
        f'{PUBLIC_BASE_URL}/links',
        f'{PUBLIC_BASE_URL}/en',
        f'{PUBLIC_BASE_URL}/en/projects',
        f'{PUBLIC_BASE_URL}/en/publications',
        f'{PUBLIC_BASE_URL}/en/links',
    ]
    with db_conn() as con:
        rows = con.execute('SELECT id FROM projects WHERE published=1 ORDER BY id').fetchall()
        publications = con.execute(
            "SELECT slug FROM publications WHERE status='published' ORDER BY published_at DESC, created_at DESC"
        ).fetchall()
    for row in rows:
        urls.append(f'{PUBLIC_BASE_URL}/project?id={row["id"]}')
        urls.append(f'{PUBLIC_BASE_URL}/en/project?id={row["id"]}')
    for row in publications:
        urls.append(f'{PUBLIC_BASE_URL}/publication?slug={row["slug"]}')
        urls.append(f'{PUBLIC_BASE_URL}/en/publication?slug={row["slug"]}')
    for url in urls:
        node = SubElement(root, 'url')
        SubElement(node, 'loc').text = url
    payload = b'<?xml version="1.0" encoding="UTF-8"?>' + tostring(root, encoding='utf-8')
    return Response(content=payload, media_type='application/xml; charset=utf-8')

@app.get('/api/categories')
def public_categories():
    with db_conn() as con:
        rows=[dict(r) for r in con.execute('SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag').fetchall()]
    return rows

@app.get('/api/site')
def public_site(response: Response):
    # The hero block only references a project id; the public app fetches the
    # actual project data from /api/projects so no copy can get out of date.
    response.headers['Cache-Control'] = 'no-store'
    return {'hero_project_id': site_setting('hero_project_id','')}

@app.get('/api/projects')
def list_projects():
    with db_conn() as con:
        rows=con.execute('SELECT * FROM projects WHERE published=1 ORDER BY json_extract(payload, "$.rank"), id').fetchall()
        return [public_project(r, con) for r in rows]

@app.get('/api/projects/{project_id}/readme', response_class=HTMLResponse)
def public_readme(project_id:str, lang:str='ru'):
    if lang not in ('ru','en'):
        raise HTTPException(400,'Unsupported README language')
    with db_conn() as con:
        row=con.execute('SELECT payload FROM projects WHERE id=? AND published=1',(project_id,)).fetchone()
    if not row: raise HTTPException(404,'Project not found')
    readme=json.loads(row['payload']).get('readme',{})
    raw=(readme.get('markdown_'+lang,'') if 'markdown_'+lang in readme else readme.get('markdown',''))
    if not str(raw).strip(): return HTMLResponse('<p>Подробное описание пока не добавлено.</p>' if lang=='ru' else '<p>No detailed description has been added yet.</p>')
    return HTMLResponse(render_readme_html(str(raw),lang))

@app.get('/api/admin/session')
def session_info(request: Request):
    raw=request.cookies.get('cms_session','')
    if not raw: return {'authenticated':False}
    with db_conn() as con:
        row=con.execute('SELECT * FROM sessions WHERE token_hash=?',(hashlib.sha256(raw.encode()).hexdigest(),)).fetchone()
    if not row or row['expires_at']<int(time.time()): return {'authenticated':False}
    return {'authenticated':True,'csrf':row['csrf']}

@app.post('/api/admin/login')
async def login(request: Request, response: Response):
    body = await read_json(request, 16 * 1024)
    password = body.get('password', '')
    if not isinstance(password, str) or not password or len(password) > 1024:
        raise HTTPException(400, 'Некорректный пароль')
    now = int(time.time())
    ip = client_ip(request)
    failed = False
    async with async_data_lock():
        with db_conn() as con:
            guard = con.execute('SELECT failures, locked_until FROM login_attempts WHERE ip=?', (ip,)).fetchone()
        failures = guard['failures'] if guard else 0
        locked_until = guard['locked_until'] if guard else 0
        if locked_until > now:
            retry = locked_until - now
            raise HTTPException(429, f'Слишком много попыток. Попробуй снова через {retry} сек.')
        try:
            valid = await asyncio.to_thread(PASSWORD_HASHER.verify, ADMIN_PASSWORD_HASH, password)
        except (argon2_exceptions.VerifyMismatchError, argon2_exceptions.VerificationError,
                argon2_exceptions.InvalidHashError, TypeError):
            valid = False
        if not valid:
            failures += 1
            lock_until = now + LOGIN_LOCK_SECONDS if failures >= LOGIN_MAX_FAILURES else 0
            with db_write() as con:
                con.execute('INSERT INTO login_attempts(ip,failures,locked_until,updated_at) VALUES(?,?,?,?) '
                            'ON CONFLICT(ip) DO UPDATE SET failures=excluded.failures,locked_until=excluded.locked_until,updated_at=excluded.updated_at',
                            (ip, 0 if lock_until else failures, lock_until, now))
                con.execute('DELETE FROM login_attempts WHERE updated_at < ?', (now - 86400,))
                count = con.execute('SELECT COUNT(*) FROM login_attempts').fetchone()[0]
                if count > MAX_LOGIN_IPS:
                    excess = count - MAX_LOGIN_IPS
                    con.execute('DELETE FROM login_attempts WHERE ip IN (SELECT ip FROM login_attempts ORDER BY updated_at ASC LIMIT ?)', (excess,))
            failed = True
        else:
            raw = secrets.token_urlsafe(48)
            csrf = secrets.token_urlsafe(32)
            exp = now + SESSION_DAYS * 86400
            with db_write() as con:
                con.execute('DELETE FROM login_attempts WHERE ip=?', (ip,))
                con.execute('DELETE FROM sessions WHERE expires_at < ?', (now,))
                con.execute('INSERT INTO sessions VALUES(?,?,?)',
                            (hashlib.sha256(raw.encode()).hexdigest(), csrf, exp))
                prune_idempotency(con)
    if failed:
        await asyncio.sleep(0.25)
        raise HTTPException(401, 'Неверный пароль')
    response.set_cookie('cms_session', raw, httponly=True, secure=COOKIE_SECURE,
                        samesite='lax', max_age=SESSION_DAYS*86400, path='/')
    return {'authenticated':True,'csrf':csrf}

@app.post('/api/admin/logout')
@serialized_sync
def logout(response: Response, request: Request, _:sqlite3.Row=Depends(require_admin)):
    raw=request.cookies.get('cms_session','')
    with db_write() as con:
        con.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(raw.encode()).hexdigest(),))
    response.delete_cookie('cms_session',path='/'); return {'ok':True}

@app.get('/api/admin/projects')
def admin_projects(_:sqlite3.Row=Depends(require_admin)):
    with db_conn() as con:
        rows=con.execute('SELECT * FROM projects ORDER BY json_extract(payload, "$.rank"), id').fetchall()
        return [public_project(r, con) for r in rows]


@app.get('/api/admin/projects/{project_id}')
def admin_project_detail(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    with db_conn() as con:
        row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
    if not row:
        raise HTTPException(404,'Project not found')
    try:
        p=json.loads(row['payload'])
    except (TypeError, ValueError):
        raise HTTPException(500,'Project data is corrupted')
    if not isinstance(p, dict):
        raise HTTPException(500,'Project data is corrupted')
    p['published']=bool(row['published']); p['updatedAt']=row['updated_at']
    return p

@app.put('/api/admin/projects/{project_id}')
async def save_project(project_id:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request, MAX_PROJECT_JSON_BODY)
    if body.get('id') not in (None, project_id):
        raise HTTPException(400,'Project id mismatch')
    body['id']=project_id
    async with async_data_lock():
        with db_conn() as con:
            existing_row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
        if existing_row:
            existing=json.loads(existing_row['payload'])
            if 'readme' not in body:
                body['readme']=existing.get('readme',{})
            else:
                body['readme']=merge_readme(existing.get('readme'),body.get('readme'))
            if 'release_sort' not in body:
                body['release_sort']=existing.get('release_sort','version')
        p=clean_project(body)
        if p['id']!=project_id:
            raise HTTPException(400,'Project id mismatch')
        now=datetime.now(timezone.utc).isoformat()
        with db_write() as con:
            category_exists=con.execute('SELECT 1 FROM categories WHERE tag=?',(p.get('kind'),)).fetchone()
            if not category_exists:
                raise HTTPException(400,'Выбери существующую категорию')
            validate_project_release_publications(con, p, project_id)
            con.execute('INSERT INTO projects(id,payload,published,updated_at) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,published=excluded.published,updated_at=excluded.updated_at',
                        (p['id'],json.dumps(p,ensure_ascii=False),int(bool(p.get('published',True))),now))
    return {'ok':True,'project':p,'updatedAt':now}


@app.post('/api/admin/projects')
async def create_project(request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request, MAX_PROJECT_JSON_BODY)
    key=idempotency_key(request)
    fingerprint=idempotency_fingerprint(body)
    replay=replay_idempotent(key,'create-project',fingerprint)
    if replay is not None:
        return replay
    p=clean_project(body)
    async with async_data_lock():
        replay=replay_idempotent(key,'create-project',fingerprint)
        if replay is not None:
            return replay
        now=datetime.now(timezone.utc).isoformat()
        payload={'ok':True,'project':p}
        with db_write() as con:
            category_exists=con.execute('SELECT 1 FROM categories WHERE tag=?',(p.get('kind'),)).fetchone()
            if not category_exists:
                raise HTTPException(400,'Выбери существующую категорию')
            validate_project_release_publications(con, p, p['id'])
            try:
                con.execute('INSERT INTO projects(id,payload,published,updated_at) VALUES(?,?,?,?)',
                            (p['id'],json.dumps(p,ensure_ascii=False),int(bool(p.get('published',True))),now))
            except sqlite3.IntegrityError:
                raise HTTPException(409,'Project id already exists')
            remember_idempotent(con, key, 'create-project', fingerprint, 200, payload)
    return payload


@app.delete('/api/admin/projects/{project_id}')
@serialized_sync
def delete_project(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    with db_write() as con:
        cur=con.execute('DELETE FROM projects WHERE id=?',(project_id,))
        if cur.rowcount:
            # Do not leave a dangling hero selection after the project is gone.
            con.execute("DELETE FROM app_meta WHERE key='hero_project_id' AND value=?",(project_id,))
    if not cur.rowcount: raise HTTPException(404,'Project not found')
    return {'ok':True}

@app.post('/api/admin/projects/{project_id}/sync-readme')
async def sync_readme(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    with db_conn() as con:
        row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
    if not row: raise HTTPException(404,'Project not found')
    p=json.loads(row['payload'])
    if not p.get('owner') or not p.get('repo'): raise HTTPException(400,'Для проекта не указаны GitHub owner/repository')
    ok=await sync_one_readme(project_id, allow_manual=True)
    with db_conn() as con:
        row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
    result=json.loads(row['payload']).get('readme',{})
    if not ok: raise HTTPException(502,'Не удалось получить README. Предыдущая сохранённая версия не изменена; можно отредактировать её вручную.')
    return {'ok':True,'readme':result}

@app.put('/api/admin/projects/{project_id}/readme')
async def save_readme(project_id:str,request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request, MAX_PROJECT_JSON_BODY)
    text=validate_text(body.get('markdown',''),'README',MAX_README_CHARS,strip=False)
    text_ru=validate_text(body.get('markdown_ru',text),'README RU',MAX_README_CHARS,strip=False)
    text_en=validate_text(body.get('markdown_en',text),'README EN',MAX_README_CHARS,strip=False)
    if not text:
        text=text_ru or text_en
    async with async_data_lock():
        with db_write() as con:
            row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
            if not row:
                raise HTTPException(404,'Project not found')
            p=json.loads(row['payload'])
            previous=p.get('readme',{})
            p['readme']={'markdown':text,'markdown_ru':text_ru,'markdown_en':text_en,
                         'source':'manual','status':'manual',
                         'synced_at':previous.get('synced_at'),
                         'last_attempt_at':previous.get('last_attempt_at')}
            con.execute('UPDATE projects SET payload=?,updated_at=? WHERE id=?',
                        (json.dumps(p,ensure_ascii=False),datetime.now(timezone.utc).isoformat(),project_id))
    return {'ok':True}


@app.post('/api/admin/markdown-preview')
async def markdown_preview(request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request, MAX_README_BYTES)
    lang=str(body.get('lang','ru'))
    if lang not in ('ru','en'):
        raise HTTPException(400,'Unsupported README language')
    markdown_text=body.get('markdown','')
    if not isinstance(markdown_text,str):
        raise HTTPException(400,'Markdown must be a string')
    if len(markdown_text)>MAX_README_CHARS:
        raise HTTPException(413,'README too large')
    renderer=body.get('renderer','readme')
    if renderer not in ('readme','visual'):
        raise HTTPException(400,'Unsupported Markdown renderer')
    rendered = (render_visual_markdown(markdown_text) if renderer == 'visual'
                else render_readme_html(markdown_text,lang))
    return {'ok':True,'html':rendered}


@app.get('/api/admin/projects/{project_id}/readme-html')
def readme_html(project_id:str,lang:str='ru',_:sqlite3.Row=Depends(require_admin)):
    if lang not in ('ru','en'):
        raise HTTPException(400,'Unsupported README language')
    with db_conn() as con:
        row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
    if not row: raise HTTPException(404,'Project not found')
    readme=json.loads(row['payload']).get('readme',{})
    raw=(readme.get('markdown_'+lang,'') if 'markdown_'+lang in readme else readme.get('markdown',''))
    return HTMLResponse(render_readme_html(str(raw),lang))


# ---------------------------------------------------------------------------
# Publications API
# ---------------------------------------------------------------------------

@app.get('/api/publication-categories')
def public_publication_categories(response: Response, lang: str = 'ru'):
    if lang not in ('ru', 'en'):
        raise HTTPException(400, 'Unsupported language')
    with db_conn() as con:
        rows = con.execute(
            'SELECT * FROM publication_categories ORDER BY sort_order, slug'
        ).fetchall()
    response.headers['Cache-Control'] = 'no-store'
    return {'items': [_publication_category_public(row, lang) for row in rows]}


@app.get('/api/publication-tags')
def public_publication_tags(response: Response, lang: str = 'ru'):
    if lang not in ('ru', 'en'):
        raise HTTPException(400, 'Unsupported language')
    with db_conn() as con:
        rows = con.execute('SELECT * FROM publication_tags ORDER BY slug').fetchall()
    response.headers['Cache-Control'] = 'no-store'
    return {'items': [_publication_tag_public(row, lang) for row in rows]}


@app.get('/api/publications')
def public_publications(response: Response, lang: str = 'ru', page: int = 1,
                        category: str = '', tag: str = ''):
    if lang not in ('ru', 'en'):
        raise HTTPException(400, 'Unsupported language')
    page = max(1, int(page or 1))
    where = ["p.status='published'"]
    args: list[Any] = []
    if category:
        where.append('p.category_slug=?')
        args.append(category.strip().lower())
    if tag:
        where.append(
            'EXISTS (SELECT 1 FROM publication_tag_links l '
            'WHERE l.publication_slug=p.slug AND l.tag_slug=?)'
        )
        args.append(tag.strip().lower())
    where_sql = ' AND '.join(where)
    with db_conn() as con:
        total = int(con.execute(
            f'SELECT COUNT(*) FROM publications p WHERE {where_sql}', args
        ).fetchone()[0])
        pages = max(1, (total + PUBLICATIONS_PER_PAGE - 1) // PUBLICATIONS_PER_PAGE)
        page = min(page, pages)
        offset = (page - 1) * PUBLICATIONS_PER_PAGE
        rows = con.execute(
            f'SELECT p.* FROM publications p WHERE {where_sql} '
            'ORDER BY COALESCE(p.published_at, p.created_at) DESC, p.created_at DESC '
            'LIMIT ? OFFSET ?',
            [*args, PUBLICATIONS_PER_PAGE, offset],
        ).fetchall()
        items = [_publication_public_dict(con, row, lang) for row in rows]
        categories = con.execute(
            'SELECT * FROM publication_categories ORDER BY sort_order, slug'
        ).fetchall()
        tags = con.execute('SELECT * FROM publication_tags ORDER BY slug').fetchall()
    response.headers['Cache-Control'] = 'no-store'
    return {
        'items': items,
        'total': total,
        'page': page,
        'pages': pages,
        'per_page': PUBLICATIONS_PER_PAGE,
        'filters': {'category': category, 'tag': tag},
        'categories': [_publication_category_public(row, lang) for row in categories],
        'tags': [_publication_tag_public(row, lang) for row in tags],
        'lang': lang,
    }


@app.get('/api/publications/{slug}')
def public_publication(slug: str, response: Response, lang: str = 'ru'):
    if lang not in ('ru', 'en'):
        raise HTTPException(400, 'Unsupported language')
    if not _PUBLICATION_SLUG_RE.fullmatch(slug):
        raise HTTPException(404, 'Publication not found')
    with db_conn() as con:
        row = con.execute(
            "SELECT * FROM publications WHERE slug=? AND status='published'", (slug,)
        ).fetchone()
        if not row:
            raise HTTPException(404, 'Publication not found')
        item = _publication_public_dict(con, row, lang, include_content=True)
    response.headers['Cache-Control'] = 'no-store'
    prefix = '/en' if lang == 'en' else ''
    item.update({
        'lang': lang,
        'canonical_path': f'{prefix}/publication?slug={slug}',
    })
    return item


def _admin_publication_query(con: sqlite3.Connection, status: str, category: str,
                             tag: str, query: str) -> list[sqlite3.Row]:
    where = ['1=1']
    args: list[Any] = []
    if status:
        where.append('p.status=?')
        args.append(status)
    if category:
        where.append('p.category_slug=?')
        args.append(category)
    if tag:
        where.append(
            'EXISTS (SELECT 1 FROM publication_tag_links l '
            'WHERE l.publication_slug=p.slug AND l.tag_slug=?)'
        )
        args.append(tag)
    if query:
        where.append('(p.title_ru LIKE ? OR p.title_en LIKE ?)')
        like = f'%{query}%'
        args.extend([like, like])
    return con.execute(
        f'SELECT p.* FROM publications p WHERE {" AND ".join(where)} '
        'ORDER BY p.updated_at DESC, p.created_at DESC',
        args,
    ).fetchall()


@app.get('/api/admin/publications')
def admin_publications(_: sqlite3.Row = Depends(require_admin), status: str = '',
                       category: str = '', tag: str = '', q: str = ''):
    with db_conn() as con:
        rows = _admin_publication_query(con, status, category, tag, q)
        items = [_publication_admin_dict(con, row) for row in rows]
    return {'items': items, 'total': len(items)}


@app.get('/api/admin/publications/{slug}')
def admin_publication(slug: str, _: sqlite3.Row = Depends(require_admin)):
    with db_conn() as con:
        row = con.execute('SELECT * FROM publications WHERE slug=?', (slug,)).fetchone()
        if not row:
            raise HTTPException(404, 'Publication not found')
        return _publication_admin_dict(con, row, include_content=True)


@app.post('/api/admin/publications')
async def create_publication(request: Request, _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    async with async_data_lock():
        with db_write() as con:
            data = _publication_prepare(con, body)
            now = datetime.now(timezone.utc).isoformat()
            con.execute(
                'INSERT INTO publications(slug,title_ru,title_en,summary_ru,summary_en,'
                'content_ru,content_en,category_slug,project_id,cover,status,published_at,'
                'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (data['slug'], data['title_ru'], data['title_en'], data['summary_ru'],
                 data['summary_en'], data['content_ru'], data['content_en'],
                 data['category_slug'], data['project_id'] or None, data['cover'],
                 data['status'], data['published_at'], now, now),
            )
            con.executemany(
                'INSERT OR IGNORE INTO publication_tag_links(publication_slug,tag_slug) '
                'VALUES(?,?)',
                [(data['slug'], tag) for tag in data['tags']],
            )
    with db_conn() as con:
        row = con.execute('SELECT * FROM publications WHERE slug=?', (data['slug'],)).fetchone()
        item = _publication_admin_dict(con, row, include_content=True)
    return {'ok': True, **item}


@app.put('/api/admin/publications/{slug}')
async def update_publication(slug: str, request: Request,
                             _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    async with async_data_lock():
        with db_write() as con:
            existing = con.execute('SELECT * FROM publications WHERE slug=?', (slug,)).fetchone()
            if not existing:
                raise HTTPException(404, 'Publication not found')
            data = _publication_prepare(con, body, existing)
            now = datetime.now(timezone.utc).isoformat()
            con.execute(
                'UPDATE publications SET slug=?,title_ru=?,title_en=?,summary_ru=?,'
                'summary_en=?,content_ru=?,content_en=?,category_slug=?,project_id=?,'
                'cover=?,status=?,published_at=?,updated_at=? WHERE slug=?',
                (data['slug'], data['title_ru'], data['title_en'], data['summary_ru'],
                 data['summary_en'], data['content_ru'], data['content_en'],
                 data['category_slug'], data['project_id'] or None, data['cover'],
                 data['status'], data['published_at'], now, slug),
            )
            if data['slug'] != slug:
                con.execute(
                    'UPDATE publication_tag_links SET publication_slug=? '
                    'WHERE publication_slug=?',
                    (data['slug'], slug),
                )
                update_project_release_publication_links(con, slug, data['slug'])
            con.execute(
                'DELETE FROM publication_tag_links WHERE publication_slug=?',
                (data['slug'],),
            )
            con.executemany(
                'INSERT OR IGNORE INTO publication_tag_links(publication_slug,tag_slug) '
                'VALUES(?,?)',
                [(data['slug'], tag) for tag in data['tags']],
            )
    with db_conn() as con:
        row = con.execute('SELECT * FROM publications WHERE slug=?', (data['slug'],)).fetchone()
        item = _publication_admin_dict(con, row, include_content=True)
    return {'ok': True, **item}


@app.delete('/api/admin/publications/{slug}')
async def delete_publication(slug: str, _: sqlite3.Row = Depends(require_admin)):
    async with async_data_lock():
        with db_write() as con:
            row = con.execute('SELECT slug FROM publications WHERE slug=?', (slug,)).fetchone()
            if not row:
                raise HTTPException(404, 'Publication not found')
            con.execute('DELETE FROM publication_tag_links WHERE publication_slug=?', (slug,))
            update_project_release_publication_links(con, slug)
            con.execute('DELETE FROM publications WHERE slug=?', (slug,))
    return {'ok': True}


def _publication_category_admin_dict(con: sqlite3.Connection, row: sqlite3.Row) -> dict:
    usage = int(con.execute(
        'SELECT COUNT(*) FROM publications WHERE category_slug=?', (row['slug'],)
    ).fetchone()[0])
    return {
        'slug': row['slug'],
        'name_ru': row['name_ru'],
        'name_en': row['name_en'],
        'sort_order': row['sort_order'],
        'usage': usage,
        'protected': row['slug'] in ('update', 'misc'),
    }


@app.get('/api/admin/publication-categories')
def admin_publication_categories(_: sqlite3.Row = Depends(require_admin)):
    with db_conn() as con:
        rows = con.execute(
            'SELECT * FROM publication_categories ORDER BY sort_order, slug'
        ).fetchall()
        return {'items': [_publication_category_admin_dict(con, row) for row in rows]}


@app.post('/api/admin/publication-categories')
async def create_publication_category(request: Request,
                                      _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request)
    name_ru = _publication_text(body.get('name_ru'), 'name_ru', 120, required=True)
    name_en = _publication_text(body.get('name_en'), 'name_en', 120) or name_ru
    requested = body.get('slug')
    slug = (_publication_validate_slug(requested) if requested
            else _publication_slugify(name_ru, 'category'))
    try:
        sort_order = max(0, min(10000, int(body.get('sort_order', 50))))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Некорректный порядок категории')
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_write() as con:
            if con.execute('SELECT 1 FROM publication_categories WHERE slug=?', (slug,)).fetchone():
                raise HTTPException(409, 'Категория с таким slug уже существует')
            con.execute(
                'INSERT INTO publication_categories(slug,name_ru,name_en,sort_order,created_at) '
                'VALUES(?,?,?,?,?)',
                (slug, name_ru, name_en, sort_order, now),
            )
            row = con.execute('SELECT * FROM publication_categories WHERE slug=?', (slug,)).fetchone()
            item = _publication_category_admin_dict(con, row)
    return {'ok': True, **item}


@app.put('/api/admin/publication-categories/{slug}')
async def update_publication_category(slug: str, request: Request,
                                      _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request)
    async with async_data_lock():
        with db_write() as con:
            row = con.execute('SELECT * FROM publication_categories WHERE slug=?', (slug,)).fetchone()
            if not row:
                raise HTTPException(404, 'Category not found')
            name_ru = _publication_text(
                body.get('name_ru', row['name_ru']), 'name_ru', 120, required=True)
            name_en = _publication_text(
                body.get('name_en', row['name_en']), 'name_en', 120) or name_ru
            try:
                sort_order = max(0, min(10000, int(body.get('sort_order', row['sort_order']))))
            except (TypeError, ValueError):
                raise HTTPException(400, 'Некорректный порядок категории')
            con.execute(
                'UPDATE publication_categories SET name_ru=?,name_en=?,sort_order=? WHERE slug=?',
                (name_ru, name_en, sort_order, slug),
            )
            updated = con.execute('SELECT * FROM publication_categories WHERE slug=?', (slug,)).fetchone()
            item = _publication_category_admin_dict(con, updated)
    return {'ok': True, **item}


@app.delete('/api/admin/publication-categories/{slug}')
async def delete_publication_category(slug: str, _: sqlite3.Row = Depends(require_admin)):
    async with async_data_lock():
        with db_write() as con:
            row = con.execute('SELECT * FROM publication_categories WHERE slug=?', (slug,)).fetchone()
            if not row:
                raise HTTPException(404, 'Category not found')
            if slug in ('update', 'misc'):
                raise HTTPException(409, 'Системную категорию нельзя удалить')
            fallback = con.execute(
                "SELECT slug FROM publication_categories WHERE slug='misc'"
            ).fetchone()
            if not fallback:
                fallback = con.execute(
                    'SELECT slug FROM publication_categories WHERE slug<>? ORDER BY sort_order,slug LIMIT 1',
                    (slug,),
                ).fetchone()
            if not fallback:
                raise HTTPException(409, 'Нельзя удалить последнюю категорию')
            reassigned = con.execute(
                'UPDATE publications SET category_slug=? WHERE category_slug=?',
                (fallback['slug'], slug),
            ).rowcount
            con.execute('DELETE FROM publication_categories WHERE slug=?', (slug,))
    return {'ok': True, 'reassigned': reassigned, 'fallback': fallback['slug']}


def _publication_tag_admin_dict(con: sqlite3.Connection, row: sqlite3.Row) -> dict:
    usage = int(con.execute(
        'SELECT COUNT(*) FROM publication_tag_links WHERE tag_slug=?', (row['slug'],)
    ).fetchone()[0])
    return {
        'slug': row['slug'],
        'name_ru': row['name_ru'],
        'name_en': row['name_en'],
        'usage': usage,
    }


@app.get('/api/admin/publication-tags')
def admin_publication_tags(_: sqlite3.Row = Depends(require_admin)):
    with db_conn() as con:
        rows = con.execute('SELECT * FROM publication_tags ORDER BY slug').fetchall()
        return {'items': [_publication_tag_admin_dict(con, row) for row in rows]}


@app.post('/api/admin/publication-tags')
async def create_publication_tag(request: Request, _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request)
    name_ru = _publication_text(body.get('name_ru'), 'name_ru', 120)
    name_en = _publication_text(body.get('name_en'), 'name_en', 120)
    if not name_ru and not name_en:
        raise HTTPException(400, 'Нужно название тега')
    name_ru = name_ru or name_en
    name_en = name_en or name_ru
    slug = _publication_slugify(name_ru or name_en, 'tag')
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_write() as con:
            if con.execute('SELECT 1 FROM publication_tags WHERE slug=?', (slug,)).fetchone():
                raise HTTPException(409, 'Такой тег уже существует')
            con.execute(
                'INSERT INTO publication_tags(slug,name_ru,name_en,created_at) VALUES(?,?,?,?)',
                (slug, name_ru, name_en, now),
            )
            row = con.execute('SELECT * FROM publication_tags WHERE slug=?', (slug,)).fetchone()
            item = _publication_tag_admin_dict(con, row)
    return {'ok': True, **item}


@app.put('/api/admin/publication-tags/{slug}')
async def update_publication_tag(slug: str, request: Request,
                                 _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request)
    async with async_data_lock():
        with db_write() as con:
            row = con.execute('SELECT * FROM publication_tags WHERE slug=?', (slug,)).fetchone()
            if not row:
                raise HTTPException(404, 'Tag not found')
            name_ru = _publication_text(body.get('name_ru', row['name_ru']), 'name_ru', 120)
            name_en = _publication_text(body.get('name_en', row['name_en']), 'name_en', 120)
            if not name_ru and not name_en:
                raise HTTPException(400, 'Нужно название тега')
            name_ru = name_ru or name_en
            name_en = name_en or name_ru
            normalized = _publication_slugify(name_ru or name_en, 'tag')
            if con.execute(
                'SELECT 1 FROM publication_tags WHERE slug=? AND slug<>?',
                (normalized, slug),
            ).fetchone():
                raise HTTPException(409, 'Тег с таким названием уже существует')
            con.execute(
                'UPDATE publication_tags SET name_ru=?,name_en=? WHERE slug=?',
                (name_ru, name_en, slug),
            )
            updated = con.execute('SELECT * FROM publication_tags WHERE slug=?', (slug,)).fetchone()
            item = _publication_tag_admin_dict(con, updated)
    return {'ok': True, **item}


@app.delete('/api/admin/publication-tags/{slug}')
async def delete_publication_tag(slug: str, _: sqlite3.Row = Depends(require_admin)):
    async with async_data_lock():
        with db_write() as con:
            row = con.execute('SELECT * FROM publication_tags WHERE slug=?', (slug,)).fetchone()
            if not row:
                raise HTTPException(404, 'Tag not found')
            removed = con.execute(
                'DELETE FROM publication_tag_links WHERE tag_slug=?', (slug,)
            ).rowcount
            con.execute('DELETE FROM publication_tags WHERE slug=?', (slug,))
    return {'ok': True, 'removed_from': removed}

@app.get('/api/admin/settings')
def admin_settings(_:sqlite3.Row=Depends(require_admin)):
    enabled,message=maintenance_state()
    with db_conn() as con:
        categories=[dict(r) for r in con.execute('SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag').fetchall()]
    return {'maintenance_enabled':enabled,'maintenance_message':message,
            'hero_project_id':site_setting('hero_project_id',''),'categories':categories}

@app.put('/api/admin/settings')
async def update_settings(request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    updates={}
    if 'maintenance_message' in body:
        raw_message=body.get('maintenance_message','')
        if not isinstance(raw_message,str):
            raise HTTPException(400,'Некорректный текст заглушки')
        message=validate_text(raw_message,'maintenance message',5000)
        updates['maintenance_message']=message
    if 'hero_project_id' in body:
        raw_hero=body.get('hero_project_id','')
        if not isinstance(raw_hero,str):
            raise HTTPException(400,'Некорректный ID проекта для Hero-блока')
        hero=raw_hero.strip()
        if hero and (len(hero)>64 or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}',hero)):
            raise HTTPException(400,'Некорректный ID проекта для Hero-блока')
        updates['hero_project_id']=hero
    if not updates:
        raise HTTPException(400,'Нет настроек для сохранения')
    async with async_data_lock():
        with db_write() as con:
            if updates.get('hero_project_id'):
                if not con.execute('SELECT 1 FROM projects WHERE id=?',(updates['hero_project_id'],)).fetchone():
                    raise HTTPException(400,'Выбранный проект не найден')
            for key,value in updates.items():
                con.execute("INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))
    return {'ok':True,**updates}


@app.post('/api/admin/maintenance')
async def toggle_maintenance(request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    password=body.get('password','')
    if not isinstance(password,str) or not password or len(password)>1024:
        raise HTTPException(400,'Некорректный пароль')
    enabled=bool(body.get('enabled'))
    try:
        valid=await asyncio.to_thread(PASSWORD_HASHER.verify,ADMIN_PASSWORD_HASH,password)
    except (argon2_exceptions.VerifyMismatchError,argon2_exceptions.VerificationError,argon2_exceptions.InvalidHashError,TypeError):
        valid=False
    if not valid:
        raise HTTPException(401,'Неверный пароль. Режим сайта не изменён.')
    async with async_data_lock():
        with db_write() as con:
            con.execute("INSERT INTO app_meta(key,value) VALUES('maintenance_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",('1' if enabled else '0',))
    return {'ok':True,'maintenance_enabled':enabled}


@app.post('/api/admin/categories')
async def create_category(request:Request,_:sqlite3.Row=Depends(require_admin)):
    b=await read_json(request)
    tag=b.get('tag','')
    ru=b.get('name_ru','')
    en=b.get('name_en','')
    if not all(isinstance(value,str) for value in (tag,ru,en)):
        raise HTTPException(400,'Укажи корректный тег и названия RU/EN')
    tag=tag.strip().lower()
    ru=validate_text(ru,'name_ru',100,required=True)
    en=validate_text(en,'name_en',100,required=True)
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}',tag):
        raise HTTPException(400,'Укажи корректный тег и названия RU/EN')
    sort_order=bounded_int(b.get('sort_order',100),'sort_order')
    async with async_data_lock():
        try:
            with db_write() as con:
                con.execute('INSERT INTO categories(tag,name_ru,name_en,sort_order) VALUES(?,?,?,?)',(tag,ru,en,sort_order))
        except sqlite3.IntegrityError:
            raise HTTPException(409,'Категория с таким тегом уже существует')
    return {'ok':True}


@app.put('/api/admin/categories/{tag}')
async def update_category(tag:str,request:Request,_:sqlite3.Row=Depends(require_admin)):
    b=await read_json(request)
    ru=b.get('name_ru','')
    en=b.get('name_en','')
    if not isinstance(ru,str) or not isinstance(en,str):
        raise HTTPException(400,'Названия RU и EN обязательны (до 100 символов)')
    ru=validate_text(ru,'name_ru',100,required=True)
    en=validate_text(en,'name_en',100,required=True)
    sort_order=bounded_int(b.get('sort_order',100),'sort_order')
    async with async_data_lock():
        with db_write() as con:
            cur=con.execute('UPDATE categories SET name_ru=?,name_en=?,sort_order=? WHERE tag=?',(ru,en,sort_order,tag))
    if not cur.rowcount:
        raise HTTPException(404,'Категория не найдена')
    return {'ok':True}


@app.delete('/api/admin/categories/{tag}')
@serialized_sync
def delete_category(tag:str,_:sqlite3.Row=Depends(require_admin)):
    with db_write() as con:
        used=con.execute("SELECT COUNT(*) FROM projects WHERE json_extract(payload, '$.kind')=?",(tag,)).fetchone()[0]
        if used:
            raise HTTPException(409,f'Категория используется в проектах: {used}. Сначала переназначь эти проекты.')
        cur=con.execute('DELETE FROM categories WHERE tag=?',(tag,))
    if not cur.rowcount: raise HTTPException(404,'Категория не найдена')
    return {'ok':True}

@app.post('/api/admin/categories/{tag}/move')
async def move_category(tag:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    direction=str(body.get('direction',''))
    if direction not in ('up','down'):
        raise HTTPException(400,'direction must be up or down')
    async with async_data_lock():
        with db_write() as con:
            tags=[row['tag'] for row in con.execute('SELECT tag FROM categories ORDER BY sort_order,tag').fetchall()]
            if tag not in tags:
                raise HTTPException(404,'Категория не найдена')
            index=tags.index(tag)
            target=index-1 if direction=='up' else index+1
            if 0 <= target < len(tags):
                tags[index], tags[target] = tags[target], tags[index]
            for position, item in enumerate(tags):
                con.execute('UPDATE categories SET sort_order=? WHERE tag=?',((position+1)*10,item))
    return {'ok':True}


@app.post('/api/admin/projects/{project_id}/move')
async def move_project(project_id:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    direction=str(body.get('direction',''))
    if direction not in ('up','down'):
        raise HTTPException(400,'direction must be up or down')
    async with async_data_lock():
        with db_write() as con:
            row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
            if not row:
                raise HTTPException(404,'Project not found')
            current=json.loads(row['payload'])
            group=current.get('kind') or ''
            entries=[]
            for item in con.execute('SELECT id,payload FROM projects').fetchall():
                payload=json.loads(item['payload'])
                if (payload.get('kind') or '') != group:
                    continue
                try:
                    order=int(payload.get('category_rank'))
                except (TypeError, ValueError):
                    try:
                        order=int(payload.get('rank'))
                    except (TypeError, ValueError):
                        order=1_000_000
                entries.append((order,item['id'],payload))
            entries.sort(key=lambda value:(value[0],value[1]))
            index=next((i for i,value in enumerate(entries) if value[1]==project_id),None)
            if index is None:
                raise HTTPException(404,'Project not found')
            target=index-1 if direction=='up' else index+1
            if 0 <= target < len(entries):
                entries[index],entries[target]=entries[target],entries[index]
            now=datetime.now(timezone.utc).isoformat()
            for position,(_,item_id,payload) in enumerate(entries):
                payload['category_rank']=(position+1)*10
                con.execute('UPDATE projects SET payload=?,updated_at=? WHERE id=?',
                            (json.dumps(payload,ensure_ascii=False),now,item_id))
    return {'ok':True}

# ---------------------------------------------------------------------------
# Visual site builder
# ---------------------------------------------------------------------------

def _json_for_script(value: Any) -> str:
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            .replace('<', r'\u003c').replace('>', r'\u003e')
            .replace('&', r'\u0026').replace('\u2028', r'\u2028')
            .replace('\u2029', r'\u2029'))


def _visual_check(page: str, lang: str):
    if page not in VISUAL_PAGES:
        raise HTTPException(404, 'Unknown visual page')
    if lang not in VISUAL_LANGS:
        raise HTTPException(404, 'Unknown visual language')


def _visual_load(text: Any):
    if not text:
        return None
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        logger.warning('Stored visual document is not valid JSON')
        return None
    return value if isinstance(value, dict) else None


def _visual_validate(page: str, lang: str, raw: Any) -> dict:
    try:
        return validate_visual_document(page, lang, raw)
    except VisualValidationError as exc:
        raise HTTPException(400, str(exc))


def _visual_row(page: str, lang: str):
    with db_conn() as con:
        return con.execute(
            'SELECT * FROM visual_documents WHERE page=? AND lang=?', (page, lang)
        ).fetchone()


def _visual_payload(doc: dict) -> str:
    payload = visual_canonical_json(doc)
    if len(payload.encode('utf-8')) > MAX_VISUAL_JSON_BYTES:
        raise HTTPException(413, 'Visual document is too large')
    return payload


def _visual_prune_versions(con: sqlite3.Connection, page: str, lang: str):
    con.execute(
        'DELETE FROM visual_versions WHERE page=? AND lang=? AND id NOT IN '
        '(SELECT id FROM visual_versions WHERE page=? AND lang=? ORDER BY version DESC LIMIT ?)',
        (page, lang, page, lang, VISUAL_VERSION_KEEP),
    )


VISUAL_PAGE_FILES = {
    'home': 'index.html',
    'catalog': 'projects.html',
    'publications': 'publications.html',
    'links': 'links.html',
    'project': 'project.html',
}

VISUAL_NONCE_PLACEHOLDER = '__CMS_VISUAL_NONCE__'
VISUAL_GENERATED_STYLE_ID = 'cms-visual-published-style'


def _generated_page_key(page: str, lang: str) -> str:
    return f'{page}.{lang}.html'


def _generated_page_path(page: str, lang: str) -> Path:
    return GENERATED_SITE_DIR / _generated_page_key(page, lang)


def _generated_page_html(page: str, lang: str, doc: dict) -> str:
    """Build a complete public page with the published layout baked in.

    CSS and the layout document live inside the page itself, before any public
    script runs. The runtime therefore never needs a second async request to
    discover the published layout.
    """
    base_file = VISUAL_PAGE_FILES.get(page)
    if not base_file:
        raise RuntimeError('Unknown visual page')
    try:
        base = (SITE_ROOT / base_file).read_text(encoding='utf-8')
    except OSError as exc:
        raise RuntimeError(f'Cannot read public page template: {base_file}') from exc
    if '</head>' not in base:
        raise RuntimeError(f'Public page template has no </head>: {base_file}')

    rendered = render_visual_markdown_document(doc)
    public_document = {**doc, 'rendered': rendered}
    css = visual_document_css(doc)
    injection = (
        f'<style id="{VISUAL_GENERATED_STYLE_ID}" nonce="{VISUAL_NONCE_PLACEHOLDER}">'
        f'{css}</style>'
        f'<script nonce="{VISUAL_NONCE_PLACEHOLDER}">'
        f'window.__CMS_VISUAL_PUBLISHED__={_json_for_script(public_document)};'
        '</script>'
    )
    return base.replace('</head>', injection + '</head>', 1)


def _write_generated_page(page: str, lang: str, html: str) -> tuple[Path, bytes | None]:
    """Atomically replace one generated page and return its previous bytes."""
    if GENERATED_SITE_DIR.is_symlink() or _is_reparse_point(GENERATED_SITE_DIR):
        raise RuntimeError('Generated site directory is not safe')
    GENERATED_SITE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not GENERATED_SITE_DIR.is_dir():
        raise RuntimeError('Generated site directory is not a directory')

    target = _generated_page_path(page, lang)
    previous: bytes | None = None
    if target.exists() or target.is_symlink():
        if target.is_symlink() or _is_reparse_point(target) or not target.is_file():
            raise RuntimeError('Generated page target is not safe')
        previous = target.read_bytes()

    temporary = GENERATED_SITE_DIR / (
        f'.{target.name}.{secrets.token_hex(8)}.tmp'
    )
    try:
        with temporary.open('xb') as output:
            output.write(html.encode('utf-8'))
            output.flush()
            try:
                os.fsync(output.fileno())
            except OSError:
                pass
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, target)
        _fsync_directory(GENERATED_SITE_DIR)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target, previous


def _restore_generated_page(target: Path, previous: bytes | None) -> None:
    """Roll a generated page back after a failed database publication."""
    try:
        if previous is None:
            target.unlink(missing_ok=True)
            return
        temporary = target.with_name(f'.{target.name}.{secrets.token_hex(8)}.rollback')
        try:
            with temporary.open('xb') as output:
                output.write(previous)
                output.flush()
                try:
                    os.fsync(output.fileno())
                except OSError:
                    pass
            os.replace(temporary, target)
            _fsync_directory(target.parent)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        logger.exception('Could not roll back generated page: %s', target)


def _publish_generated_page(page: str, lang: str, doc: dict) -> tuple[Path, bytes | None]:
    try:
        html = _generated_page_html(page, lang, doc)
        return _write_generated_page(page, lang, html)
    except (OSError, RuntimeError) as exc:
        logger.error('Could not generate public page %s/%s: %s', page, lang, exc)
        raise HTTPException(500, 'Не удалось обновить файлы публичной страницы')


def _regenerate_published_pages() -> None:
    """Re-bake all published layouts from the database (startup/recovery)."""
    try:
        if GENERATED_SITE_DIR.is_symlink() or _is_reparse_point(GENERATED_SITE_DIR):
            logger.error('Generated site directory is not safe')
            return
        GENERATED_SITE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not GENERATED_SITE_DIR.is_dir():
            logger.error('Generated site directory is not a directory')
            return
    except OSError:
        logger.exception('Could not prepare the generated site directory')
        return

    expected: set[str] = set()
    try:
        with db_conn() as con:
            rows = con.execute(
                'SELECT page,lang,published_json FROM visual_documents '
                'WHERE published_json IS NOT NULL'
            ).fetchall()
        for row in rows:
            page = str(row['page'])
            lang = str(row['lang'])
            if page not in VISUAL_PAGES or lang not in VISUAL_LANGS:
                continue
            expected.add(_generated_page_key(page, lang))
            try:
                doc = _visual_load(row['published_json'])
                if not isinstance(doc, dict):
                    continue
                doc = validate_visual_document(page, lang, doc)
                html = _generated_page_html(page, lang, doc)
                _write_generated_page(page, lang, html)
            except Exception:
                logger.exception('Could not regenerate public page %s/%s', page, lang)
        for child in GENERATED_SITE_DIR.iterdir():
            if child.name in expected:
                continue
            if not (child.name.endswith('.html') or child.name.endswith('.tmp')
                    or child.name.endswith('.rollback')):
                continue
            try:
                if child.is_symlink() or _is_reparse_point(child) or child.is_file():
                    child.unlink(missing_ok=True)
            except OSError:
                logger.warning('Could not remove stale generated page: %s', child)
    except Exception:
        logger.exception('Could not regenerate published visual pages')


@app.get('/api/admin/visual/pages')
def visual_pages(_: sqlite3.Row = Depends(require_admin)):
    with db_conn() as con:
        rows = con.execute(
            'SELECT page,lang,published_version,published_at,draft_updated_at FROM visual_documents'
        ).fetchall()
    meta = {(row['page'], row['lang']): dict(row) for row in rows}
    pages = []
    for key, info in VISUAL_PAGES.items():
        pages.append({
            'key': key,
            'label': info['label'],
            'paths': info['paths'],
            'needs_project': bool(info.get('needs_project')),
            'configs': {
                lang: meta.get((key, lang), {
                    'published_version': 0,
                    'published_at': None,
                    'draft_updated_at': None,
                }) for lang in VISUAL_LANGS
            },
        })
    return {'schema': VISUAL_SCHEMA_VERSION, 'pages': pages, 'languages': list(VISUAL_LANGS)}


@app.get('/api/admin/visual/pages/{page}/{lang}')
def visual_document(page: str, lang: str, _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    row = _visual_row(page, lang)
    draft = _visual_load(row['draft_json']) if row else None
    published = _visual_load(row['published_json']) if row else None
    return {
        'schema': VISUAL_SCHEMA_VERSION,
        'page': page,
        'lang': lang,
        'draft': draft,
        'published': published,
        'rendered': render_visual_markdown_document(draft),
        'draft_updated_at': row['draft_updated_at'] if row else None,
        'published_at': row['published_at'] if row else None,
        'published_version': row['published_version'] if row else 0,
        'dirty': bool(row and row['draft_json'] != (row['published_json'] or '')),
    }


@app.put('/api/admin/visual/pages/{page}/{lang}/draft')
async def visual_save_draft(page: str, lang: str, request: Request,
                            _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    if 'document' not in body:
        raise HTTPException(400, 'document is required')
    doc = _visual_validate(page, lang, body['document'])
    payload = _visual_payload(doc)
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_write() as con:
            con.execute(
                'INSERT INTO visual_documents(page,lang,draft_json,draft_updated_at,published_json,published_at,published_version) '
                'VALUES(?,?,?,?,NULL,NULL,0) '
                'ON CONFLICT(page,lang) DO UPDATE SET draft_json=excluded.draft_json, '
                'draft_updated_at=excluded.draft_updated_at',
                (page, lang, payload, now),
            )
            row = con.execute(
                'SELECT published_json,published_version FROM visual_documents WHERE page=? AND lang=?',
                (page, lang),
            ).fetchone()
    return {
        'ok': True,
        'draft': doc,
        'draft_updated_at': now,
        'published_version': int(row['published_version']) if row else 0,
        'dirty': bool(row and payload != (row['published_json'] or '')),
    }


@app.post('/api/admin/visual/pages/{page}/{lang}/render')
async def visual_render_markdown(page: str, lang: str, request: Request,
                                 _: sqlite3.Row = Depends(require_admin)):
    """Render sanitized HTML for a (possibly unsaved) visual draft.

    Used by the builder iframe so a Markdown edit can be previewed before the
    draft is stored. The HTML is a transient response, never saved.
    """
    _visual_check(page, lang)
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    if 'document' not in body:
        raise HTTPException(400, 'document is required')
    doc = _visual_validate(page, lang, body['document'])
    return {'ok': True, 'rendered': render_visual_markdown_document(doc)}


@app.post('/api/admin/visual/pages/{page}/{lang}/publish')
async def visual_publish(page: str, lang: str, request: Request,
                         _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    raw_document = body.get('document')
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_conn() as con:
            row = con.execute(
                'SELECT * FROM visual_documents WHERE page=? AND lang=?', (page, lang)
            ).fetchone()
        if raw_document is not None:
            doc = _visual_validate(page, lang, raw_document)
            draft_updated_at = now
        else:
            if not row or not row['draft_json']:
                raise HTTPException(400, 'Сначала сохраните черновик')
            doc = _visual_validate(page, lang, _visual_load(row['draft_json']))
            draft_updated_at = row['draft_updated_at'] or now
        payload = _visual_payload(doc)
        version = (int(row['published_version']) + 1) if row else 1
        generated_path, previous_generated = _publish_generated_page(page, lang, doc)
        try:
            with db_write() as con:
                con.execute(
                    'INSERT INTO visual_versions(page,lang,version,payload,created_at) VALUES(?,?,?,?,?)',
                    (page, lang, version, payload, now),
                )
                if row:
                    con.execute(
                        'UPDATE visual_documents SET draft_json=?,draft_updated_at=?,'
                        'published_json=?,published_at=?,published_version=? WHERE page=? AND lang=?',
                        (payload, draft_updated_at, payload, now, version, page, lang),
                    )
                else:
                    con.execute(
                        'INSERT INTO visual_documents(page,lang,draft_json,draft_updated_at,'
                        'published_json,published_at,published_version) VALUES(?,?,?,?,?,?,?)',
                        (page, lang, payload, draft_updated_at, payload, now, version),
                    )
                _visual_prune_versions(con, page, lang)
        except BaseException:
            _restore_generated_page(generated_path, previous_generated)
            raise
    return {
        'ok': True,
        'draft': doc,
        'published': doc,
        'published_at': now,
        'published_version': version,
        'dirty': False,
    }


@app.get('/api/admin/visual/pages/{page}/{lang}/versions')
def visual_versions(page: str, lang: str, _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    with db_conn() as con:
        rows = con.execute(
            'SELECT version,created_at,length(payload) AS size FROM visual_versions '
            'WHERE page=? AND lang=? ORDER BY version DESC LIMIT ?',
            (page, lang, VISUAL_VERSION_KEEP),
        ).fetchall()
    return {'versions': [dict(row) for row in rows]}


@app.post('/api/admin/visual/pages/{page}/{lang}/restore')
async def visual_restore(page: str, lang: str, request: Request,
                         _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    body = await read_json(request, MAX_PROJECT_JSON_BODY)
    try:
        version = int(body.get('version', 0))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Invalid version')
    publish = bool(body.get('publish', False))
    if version < 1:
        raise HTTPException(400, 'Invalid version')
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_conn() as con:
            source = con.execute(
                'SELECT payload FROM visual_versions WHERE page=? AND lang=? AND version=?',
                (page, lang, version),
            ).fetchone()
            if not source:
                raise HTTPException(404, 'Version not found')
            doc = _visual_validate(page, lang, _visual_load(source['payload']))
            payload = _visual_payload(doc)
            row = con.execute(
                'SELECT published_json,published_version FROM visual_documents '
                'WHERE page=? AND lang=?', (page, lang)
            ).fetchone()
        published_json = row['published_json'] if row else None
        published_version = int(row['published_version']) if row else 0
        generated_path: Path | None = None
        previous_generated: bytes | None = None
        if publish:
            generated_path, previous_generated = _publish_generated_page(page, lang, doc)
        try:
            with db_write() as con:
                if publish:
                    new_version = published_version + 1
                    con.execute(
                        'INSERT INTO visual_versions(page,lang,version,payload,created_at) VALUES(?,?,?,?,?)',
                        (page, lang, new_version, payload, now),
                    )
                    if row:
                        con.execute(
                            'UPDATE visual_documents SET draft_json=?,draft_updated_at=?,'
                            'published_json=?,published_at=?,published_version=? WHERE page=? AND lang=?',
                            (payload, now, payload, now, new_version, page, lang),
                        )
                    else:
                        con.execute(
                            'INSERT INTO visual_documents(page,lang,draft_json,draft_updated_at,'
                            'published_json,published_at,published_version) VALUES(?,?,?,?,?,?,?)',
                            (page, lang, payload, now, payload, now, new_version),
                        )
                    _visual_prune_versions(con, page, lang)
                else:
                    if row:
                        con.execute(
                            'UPDATE visual_documents SET draft_json=?,draft_updated_at=? '
                            'WHERE page=? AND lang=?',
                            (payload, now, page, lang),
                        )
                    else:
                        con.execute(
                            'INSERT INTO visual_documents(page,lang,draft_json,draft_updated_at,'
                            'published_json,published_at,published_version) VALUES(?,?,?,?,NULL,NULL,0)',
                            (page, lang, payload, now),
                        )
        except BaseException:
            if publish and generated_path is not None:
                _restore_generated_page(generated_path, previous_generated)
            raise
        if publish:
            return {
                'ok': True, 'draft': doc, 'published': doc,
                'published_at': now, 'published_version': new_version,
                'dirty': False,
            }
        draft_dirty = bool(row and payload != (published_json or ''))
    return {
        'ok': True,
        'draft': doc,
        'draft_updated_at': now,
        'published_version': published_version,
        'dirty': draft_dirty,
    }


@app.post('/api/admin/visual/pages/{page}/{lang}/discard')
async def visual_discard(page: str, lang: str, _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    now = datetime.now(timezone.utc).isoformat()
    async with async_data_lock():
        with db_write() as con:
            row = con.execute(
                'SELECT published_json FROM visual_documents WHERE page=? AND lang=?', (page, lang)
            ).fetchone()
            published = _visual_load(row['published_json']) if row else None
            doc = published if isinstance(published, dict) else visual_empty_document(page, lang)
            payload = _visual_payload(doc)
            if row:
                con.execute(
                    'UPDATE visual_documents SET draft_json=?,draft_updated_at=? WHERE page=? AND lang=?',
                    (payload, now, page, lang),
                )
            else:
                con.execute(
                    'INSERT INTO visual_documents(page,lang,draft_json,draft_updated_at,'
                    'published_json,published_at,published_version) VALUES(?,?,?,?,NULL,NULL,0)',
                    (page, lang, payload, now),
                )
    return {'ok': True, 'draft': doc, 'draft_updated_at': now, 'dirty': False}


@app.get('/api/visual/published')
def visual_published(page: str, response: Response, lang: str = 'ru'):
    _visual_check(page, lang)
    row = _visual_row(page, lang)
    doc = _visual_load(row['published_json']) if row else None
    response.headers['Cache-Control'] = 'no-store'
    published = None
    if isinstance(doc, dict):
        # Markdown source remains in the stored document; its sanitized HTML is
        # produced for this response only.
        published = {**doc, 'rendered': render_visual_markdown_document(doc)}
    return {
        'page': page,
        'lang': lang,
        'published': published,
        'version': int(row['published_version']) if row else 0,
    }


@app.get('/api/visual/stylesheet')
def visual_stylesheet(page: str, lang: str = 'ru'):
    _visual_check(page, lang)
    row = _visual_row(page, lang)
    doc = _visual_load(row['published_json']) if row else None
    return Response(
        content=visual_document_css(doc),
        media_type='text/css; charset=utf-8',
        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
    )


@app.get('/admin/builder.js')
def visual_builder_js():
    return FileResponse(
        ROOT / 'app' / 'builder.js',
        media_type='application/javascript; charset=utf-8',
        headers={'Cache-Control': 'no-store'},
    )


@app.get('/admin/builder.css')
def visual_builder_css():
    return FileResponse(
        ROOT / 'app' / 'builder.css',
        media_type='text/css; charset=utf-8',
        headers={'Cache-Control': 'no-store'},
    )


@app.get('/admin/visual-preview', response_class=HTMLResponse)
def visual_preview(request: Request, page: str = 'home', lang: str = 'ru',
                   id: str | None = None, edit: int = 0,
                   _: sqlite3.Row = Depends(require_admin)):
    _visual_check(page, lang)
    project_id = id
    if page == 'project':
        if project_id:
            if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id):
                raise HTTPException(400, 'Invalid project id')
        else:
            with db_conn() as con:
                found = con.execute(
                    'SELECT id FROM projects WHERE published=1 ORDER BY id LIMIT 1'
                ).fetchone()
            project_id = found['id'] if found else None
    else:
        project_id = None

    row = _visual_row(page, lang)
    draft = _visual_load(row['draft_json']) if row else None
    published = _visual_load(row['published_json']) if row else None
    document = draft if isinstance(draft, dict) else (
        published if isinstance(published, dict) else visual_empty_document(page, lang)
    )
    document = {**document, 'rendered': render_visual_markdown_document(document)}
    base_file = VISUAL_PAGE_FILES.get(page)
    if not base_file:
        raise HTTPException(404, 'Unknown visual page')
    page_html = (SITE_ROOT / base_file).read_text(encoding='utf-8')
    nonce = getattr(request.state, 'csp_nonce', '') or secrets.token_urlsafe(18)
    injection = (
        f'<script nonce="{nonce}">'
        'window.__VISUAL_PREVIEW__=true;'
        f'window.__VISUAL_PREVIEW_PAGE__={json.dumps(page)};'
        f'window.__VISUAL_PREVIEW_LANG__={json.dumps(lang)};'
        f'window.__VISUAL_PREVIEW_PROJECT_ID__={json.dumps(project_id or "")};'
        f'window.__VISUAL_STYLE_NONCE__={json.dumps(nonce)};'
        f'window.__VISUAL_EDIT__={"true" if edit else "false"};'
        f'window.__VISUAL_PREVIEW_DOCUMENT__={_json_for_script(document)};'
        '</script>'
    )
    if '</head>' not in page_html:
        raise HTTPException(500, 'Visual preview template is invalid')
    page_html = page_html.replace('</head>', injection + '</head>', 1)
    return HTMLResponse(
        page_html,
        headers={
            'Cache-Control': 'no-store',
            'X-Robots-Tag': 'noindex, nofollow',
        },
    )


@app.get('/admin', response_class=HTMLResponse)
def admin_page(request: Request):
    nonce = getattr(request.state, 'csp_nonce', '')
    html = (ROOT/'app/admin.html').read_text(encoding='utf-8')
    html = re.sub(r'<(script|style)(?=[\s>])', lambda m: f'<{m.group(1)} nonce="{nonce}"', html, flags=re.I)
    return HTMLResponse(html)


@app.get('/admin/publications', response_class=HTMLResponse)
def publications_admin_page():
    return FileResponse(
        ROOT / 'app' / 'publications-admin.html',
        media_type='text/html; charset=utf-8',
        headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'},
    )


@app.get('/admin/publications.js')
def publications_admin_js():
    return FileResponse(
        ROOT / 'app' / 'publications-admin.js',
        media_type='application/javascript; charset=utf-8',
        headers={'Cache-Control': 'no-store'},
    )


@app.get('/admin/publications.css')
def publications_admin_css():
    return FileResponse(
        ROOT / 'app' / 'publications-admin.css',
        media_type='text/css; charset=utf-8',
        headers={'Cache-Control': 'no-store'},
    )


@app.post('/admin/project-preview', response_class=HTMLResponse)
async def admin_project_preview(request: Request):
    # Same-origin form POST opens the actual project page in a new tab without
    # saving the draft or making it available through the public catalogue.
    try:
        content_length = int(request.headers.get('content-length', '0') or 0)
    except ValueError:
        raise HTTPException(400, 'Invalid Content-Length')
    if content_length < 0 or content_length > MAX_PROJECT_JSON_BODY * 2 + 65536:
        raise HTTPException(413, 'Project preview data too large')
    form = await request.form()
    raw = request.cookies.get('cms_session', '')
    csrf = str(form.get('csrf', ''))
    if not raw:
        raise HTTPException(401, 'Authentication required')
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with db_conn() as con:
        session = con.execute('SELECT * FROM sessions WHERE token_hash=?', (digest,)).fetchone()
        if not session or session['expires_at'] < int(time.time()):
            raise HTTPException(401, 'Session expired')
        if not csrf or not hmac.compare_digest(csrf.encode('utf-8', 'surrogatepass'), str(session['csrf']).encode('utf-8')):
            raise HTTPException(403, 'CSRF validation failed')
        categories = [dict(row) for row in con.execute(
            'SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag'
        ).fetchall()]
        visual_row = con.execute(
            'SELECT published_json FROM visual_documents WHERE page=? AND lang=?',
            ('project', 'ru'),
        ).fetchone()
    try:
        draft = json.loads(str(form.get('project', '')))
    except (ValueError, TypeError):
        raise HTTPException(400, 'Invalid project preview data')
    project = clean_project(draft)
    project['published'] = True
    with db_conn() as con:
        project['downloads'] = _decorate_public_releases(
            con, sort_project_releases(project.get('downloads'), project.get('release_sort'))
        )
    readme = project.get('readme') if isinstance(project.get('readme'), dict) else {}
    project['readme'] = {**readme, 'has_content': readme_has_content(readme)}
    preview_readme = {
        'ru': render_readme_html(str(readme.get('markdown_ru') or readme.get('markdown') or ''), 'ru'),
        'en': render_readme_html(str(readme.get('markdown_en') or readme.get('markdown') or ''), 'en'),
    }

    page = (SITE_ROOT / 'project.html').read_text(encoding='utf-8')
    nonce = getattr(request.state, 'csp_nonce', '')
    project_json = json.dumps(project, ensure_ascii=False, separators=(',', ':'))
    categories_json = json.dumps(categories, ensure_ascii=False, separators=(',', ':'))
    readme_json = json.dumps(preview_readme, ensure_ascii=False, separators=(',', ':'))
    csrf_json = json.dumps(csrf)
    preview_visual_json = ''
    preview_doc = _visual_load(visual_row['published_json']) if visual_row else None
    if isinstance(preview_doc, dict):
        preview_doc = {**preview_doc,
                       'rendered': render_visual_markdown_document(preview_doc)}
        preview_visual_json = json.dumps(preview_doc, ensure_ascii=False, separators=(',', ':'))
    nonce_json = json.dumps(nonce)
    def safe_json(value):
        return (value.replace('<', r'\u003c').replace('>', r'\u003e')
                     .replace('&', r'\u0026').replace('\u2028', r'\u2028')
                     .replace('\u2029', r'\u2029'))
    preview_visual_script = ''
    if preview_visual_json:
        preview_visual_script = (
            'window.__VISUAL_PREVIEW__=true;'
            f'window.__VISUAL_PREVIEW_DOCUMENT__={safe_json(preview_visual_json)};'
            f'window.__VISUAL_STYLE_NONCE__={nonce_json};'
        )
    bootstrap = (
        '<base href="/">'
        '<meta name="robots" content="noindex,nofollow">'
        f'<script nonce="{nonce}">window.__CMS_PREVIEW_PROJECT__={safe_json(project_json)};'
        f'window.__CMS_PREVIEW_CATEGORIES__={safe_json(categories_json)};'
        f'window.__CMS_PREVIEW_README__={safe_json(readme_json)};'
        f'window.__CMS_PREVIEW_CSRF__={csrf_json};'
        f'{preview_visual_script}</script>'
        '<style nonce="' + nonce + '">.cms-preview-banner{position:fixed;z-index:99999;top:12px;left:50%;transform:translateX(-50%);max-width:calc(100vw - 24px);padding:9px 15px;border:1px solid rgba(239,166,142,.45);border-radius:999px;background:rgba(23,26,28,.94);color:#f2eee8;font:600 12px/1.3 system-ui,sans-serif;letter-spacing:.02em;box-shadow:0 6px 24px rgba(0,0,0,.25);white-space:nowrap}</style>'
    )
    if '<head>' not in page or not re.search(r'<body[^>]*>', page, re.I):
        raise HTTPException(500, 'Project page template is invalid')
    page = page.replace('<head>', '<head>' + bootstrap, 1)
    page = re.sub(r'<body([^>]*)>', r'<body\1><div class="cms-preview-banner">Предпросмотр CMS · изменения не сохранены</div>', page, count=1, flags=re.I)
    return HTMLResponse(page, headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})


@app.post('/admin/publication-preview', response_class=HTMLResponse)
async def admin_publication_preview(request: Request):
    try:
        content_length = int(request.headers.get('content-length', '0') or 0)
    except ValueError:
        raise HTTPException(400, 'Invalid Content-Length')
    if content_length < 0 or content_length > MAX_PROJECT_JSON_BODY * 2 + 65536:
        raise HTTPException(413, 'Publication preview data too large')
    form = await request.form()
    raw_cookie = request.cookies.get('cms_session', '')
    csrf = str(form.get('csrf', ''))
    if not raw_cookie:
        raise HTTPException(401, 'Authentication required')
    digest = hashlib.sha256(raw_cookie.encode()).hexdigest()
    with db_conn() as con:
        session = con.execute('SELECT * FROM sessions WHERE token_hash=?', (digest,)).fetchone()
        if not session or session['expires_at'] < int(time.time()):
            raise HTTPException(401, 'Session expired')
        if not csrf or not hmac.compare_digest(
                csrf.encode('utf-8', 'surrogatepass'), str(session['csrf']).encode('utf-8')):
            raise HTTPException(403, 'CSRF validation failed')
    try:
        raw = json.loads(str(form.get('publication', '')))
    except (TypeError, ValueError):
        raise HTTPException(400, 'Invalid publication preview data')
    if not isinstance(raw, dict):
        raise HTTPException(400, 'Invalid publication preview data')
    lang = str(form.get('lang', 'ru'))
    if lang not in ('ru', 'en'):
        lang = 'ru'

    def text(key: str, limit: int) -> str:
        value = raw.get(key, '')
        return validate_text(value if value is not None else '', key, limit, strip=False)

    title_ru = text('title_ru', MAX_PUBLICATION_TITLE).strip()
    title_en = text('title_en', MAX_PUBLICATION_TITLE).strip()
    content_ru = text('content_ru', MAX_PUBLICATION_CONTENT)
    content_en = text('content_en', MAX_PUBLICATION_CONTENT)
    summary_ru = text('summary_ru', MAX_PUBLICATION_SUMMARY).strip()
    summary_en = text('summary_en', MAX_PUBLICATION_SUMMARY).strip()
    title = (title_en or title_ru) if lang == 'en' else (title_ru or title_en)
    content = (content_en or content_ru) if lang == 'en' else (content_ru or content_en)
    summary = (summary_en or summary_ru) if lang == 'en' else (summary_ru or summary_en)
    if not summary:
        summary = _publication_summary_from_content(content)

    category_slug = str(raw.get('category_slug', '')).strip().lower()
    category = {'slug': category_slug or 'misc', 'name': category_slug or 'Разное'}
    with db_conn() as con:
        category_row = con.execute(
            'SELECT * FROM publication_categories WHERE slug=?', (category_slug,)
        ).fetchone()
        if category_row:
            category = _publication_category_public(category_row, lang)
        tags = []
        values = raw.get('tags', [])
        if isinstance(values, list):
            slugs = [str(value).strip().lower() for value in values
                     if isinstance(value, str) and _PUBLICATION_SLUG_RE.fullmatch(str(value).strip().lower())]
            if slugs:
                placeholders = ','.join('?' for _ in slugs)
                tag_rows = con.execute(
                    f'SELECT * FROM publication_tags WHERE slug IN ({placeholders})', slugs
                ).fetchall()
                tags = [_publication_tag_public(tag, lang) for tag in tag_rows]
        project = None
        project_id = str(raw.get('project_id', '') or '').strip()
        if project_id:
            try:
                project_info = _publication_project_info(con, project_id)
            except HTTPException:
                project_info = None
            if project_info:
                project = {'id': project_info['id'], 'title': project_info['title']}
    cover = ''
    try:
        cover = _publication_cover_value(raw.get('cover', ''))
    except HTTPException:
        cover = ''
    preview = {
        'slug': str(raw.get('slug', '') or 'preview'),
        'title': title or 'Без названия',
        'summary': summary,
        'content_html': render_visual_markdown(content),
        'published_at': str(raw.get('published_at', '') or ''),
        'category': category,
        'tags': tags,
        'project': project,
        'cover': cover,
        'is_update': category['slug'] == 'update',
    }
    page = (SITE_ROOT / 'publication.html').read_text(encoding='utf-8')
    nonce = getattr(request.state, 'csp_nonce', '')
    preview_json = json.dumps(preview, ensure_ascii=False, separators=(',', ':'))

    def safe_json(value: str) -> str:
        return (value.replace('<', r'\u003c').replace('>', r'\u003e')
                .replace('&', r'\u0026').replace('\u2028', r'\u2028')
                .replace('\u2029', r'\u2029'))

    bootstrap = (
        '<base href="/">'
        '<meta name="robots" content="noindex,nofollow">'
        f'<script nonce="{nonce}">window.__CMS_PREVIEW_PUBLICATION__='
        f'{safe_json(preview_json)};'
        f'window.__VISUAL_PREVIEW_LANG__={json.dumps(lang)};</script>'
        '<style nonce="' + nonce + '">.cms-preview-banner{position:fixed;z-index:99999;top:12px;left:50%;transform:translateX(-50%);max-width:calc(100vw - 24px);padding:9px 15px;border:1px solid rgba(239,166,142,.45);border-radius:999px;background:rgba(23,26,28,.94);color:#f2eee8;font:600 12px/1.3 system-ui,sans-serif;letter-spacing:.02em;box-shadow:0 6px 24px rgba(0,0,0,.25);white-space:nowrap}</style>'
    )
    if '<head>' not in page or not re.search(r'<body[^>]*>', page, re.I):
        raise HTTPException(500, 'Publication page template is invalid')
    page = page.replace('<head>', '<head>' + bootstrap, 1)
    page = re.sub(
        r'<body([^>]*)>',
        r'<body\1><div class="cms-preview-banner">Предпросмотр публикации · изменения не сохранены</div>',
        page, count=1, flags=re.I,
    )
    return HTMLResponse(page, headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})


@app.post('/api/admin/upload')
async def upload_media(file: UploadFile=File(...), _:sqlite3.Row=Depends(require_admin)):
    suffix=Path(file.filename or '').suffix.lower()
    if suffix not in {'.png','.jpg','.jpeg','.webp','.gif','.pdf','.zip','.7z','.exe','.msi','.apk','.ogg','.mp3','.mp4'}:
        raise HTTPException(415,'Недопустимый тип файла')
    data=await file.read(MAX_UPLOAD_BYTES+1)
    if len(data)>MAX_UPLOAD_BYTES: raise HTTPException(413,'Файл превышает допустимый размер')
    if not data: raise HTTPException(400,'Пустой файл')
    signatures={'.png':data.startswith(b'\x89PNG\r\n\x1a\n'),'.jpg':data.startswith(b'\xff\xd8\xff'),'.jpeg':data.startswith(b'\xff\xd8\xff'),'.gif':data.startswith((b'GIF87a',b'GIF89a')),'.webp':len(data)>=12 and data[:4]==b'RIFF' and data[8:12]==b'WEBP', '.pdf':data.startswith(b'%PDF-'), '.zip':data.startswith((b'PK\x03\x04',b'PK\x05\x06',b'PK\x07\x08')), '.7z':data.startswith(b'7z\xbc\xaf\x27\x1c'), '.exe':data.startswith(b'MZ'), '.msi':data.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'), '.apk':data.startswith(b'PK\x03\x04'), '.ogg':data.startswith(b'OggS'), '.mp3':data.startswith((b'ID3',b'\xff\xfb',b'\xff\xf3',b'\xff\xf2')), '.mp4':len(data)>=12 and data[4:8]==b'ftyp'}
    if suffix in signatures and not signatures[suffix]: raise HTTPException(415,'Содержимое файла не соответствует расширению')
    digest=hashlib.sha256(data).hexdigest()
    async with async_data_lock():
        UPLOAD_DIR.mkdir(parents=True,exist_ok=True)
        safe_name=(re.sub(r'[^a-zA-Z0-9._-]+','-',Path(file.filename or '').name).strip('.-') or 'upload')[:180]
        # Content-addressed name: repeating the same upload (double click or a
        # network retry) returns the existing file instead of storing a copy.
        target_name=f'{digest[:40]}-{safe_name}'
        target=UPLOAD_DIR/target_name
        if target.exists() or target.is_symlink():
            if target.is_file() and not target.is_symlink() and target.stat().st_size==len(data):
                return {'ok':True,'url':f'/api/media/{target_name}','filename':target_name,
                        'size':len(data),'sha256':digest,'deduplicated':True}
            raise HTTPException(409, 'Файл с таким именем уже существует')
        file_count = 0
        current_total = 0
        for kind, path, entry in _iter_upload_entries():
            if kind == 'file' and not _is_protected_upload_path(path):
                file_count += 1
                try:
                    current_total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    pass
        if file_count >= MAX_UPLOAD_FILES or current_total + len(data) > MAX_UPLOAD_TOTAL_BYTES:
            raise HTTPException(413, 'Достигнут общий лимит хранилища загрузок')
        try:
            with target.open('xb') as output:
                output.write(data)
                output.flush()
                try:
                    os.fsync(output.fileno())
                except OSError:
                    pass
            os.chmod(target, 0o600)
        except FileExistsError:
            if target.is_file() and not target.is_symlink() and target.stat().st_size==len(data):
                return {'ok':True,'url':f'/api/media/{target_name}','filename':target_name,
                        'size':len(data),'sha256':digest,'deduplicated':True}
            raise HTTPException(409, 'Не удалось создать уникальное имя файла')
    return {'ok':True,'url':f'/api/media/{target_name}','filename':target_name,
            'size':len(data),'sha256':digest,'deduplicated':False}

@app.get('/api/media/{filename}')
def media(filename:str):
    if filename != Path(filename).name or '..' in filename or not filename:
        raise HTTPException(404, 'Not found')
    root = UPLOAD_DIR.resolve()
    candidate = UPLOAD_DIR / filename
    try:
        if candidate.is_symlink() or _is_reparse_point(candidate):
            raise HTTPException(404, 'Not found')
        path = candidate.resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, 'Not found')
    except (OSError, RuntimeError):
        raise HTTPException(404, 'Not found')
    from fastapi.responses import FileResponse
    risky = path.suffix.lower() in {'.exe','.msi','.apk','.zip','.7z','.pdf','.ogg','.mp3','.mp4'}
    headers = {'X-Content-Type-Options':'nosniff'}
    if risky:
        headers['Content-Disposition'] = f'attachment; filename="{path.name}"'
    return FileResponse(path,media_type=mimetypes.guess_type(path.name)[0] or 'application/octet-stream',headers=headers)


# ---------------------------------------------------------------------------
# GitHub Release file downloads
# ---------------------------------------------------------------------------
#
# The administrator pastes a direct github.com/<owner>/<repo>/releases/download
# URL. The file is streamed to the server, progress is tracked in memory and the
# completed file is atomically moved into the regular upload storage, so it is
# served by the existing /api/media route and can be attached to a release.

_RELEASE_SOURCE_HOST = 'github.com'
_RELEASE_ASSET_HOSTS = {
    'objects.githubusercontent.com',
    'release-assets.githubusercontent.com',
    'github-releases.githubusercontent.com',
}
_RELEASE_FORBIDDEN_SUFFIXES = {
    '.html', '.htm', '.xhtml', '.svg', '.svgz', '.xml', '.js', '.mjs',
    '.css', '.php', '.phtml', '.py', '.sh', '.bat', '.cmd', '.ps1',
}
_RELEASE_TEMP_DIR_NAME = 'cms-release-tmp'
_RELEASE_JOB_ID_RE = re.compile(r'[0-9a-f]{32}\Z')
_RELEASE_JOBS: dict[str, dict[str, Any]] = {}
_RELEASE_JOB_LOCK = threading.Lock()
_RELEASE_TASKS: set[asyncio.Task] = set()
# Tests inject an httpx transport here; production always resolves DNS itself.
RELEASE_DOWNLOAD_TRANSPORT: httpx.AsyncBaseTransport | None = None


class ReleaseDownloadError(RuntimeError):
    pass


def _release_job_snapshot(job: dict[str, Any]) -> dict[str, Any]:
    total = job.get('total_bytes')
    received = int(job.get('bytes_received') or 0)
    state = str(job.get('state') or 'queued')
    if state == 'done':
        percent: float | None = 100.0
    elif isinstance(total, int) and total > 0:
        percent = min(100.0, round(received * 100 / total, 1))
    else:
        percent = None
    messages = {
        'queued': 'Ожидание',
        'downloading': 'Скачивание',
        'finalizing': 'Завершение',
        'done': 'Готово',
        'error': 'Ошибка',
    }
    return {
        'job_id': job.get('job_id', ''),
        'state': state,
        'message': messages.get(state, state),
        'url': job.get('url', ''),
        'filename': job.get('filename', ''),
        'bytes_received': received,
        'total_bytes': total if isinstance(total, int) else None,
        'percent': percent,
        'sha256': job.get('sha256'),
        'file_url': job.get('file_url'),
        'error': job.get('error'),
        'started_at': job.get('started_at'),
        'finished_at': job.get('finished_at'),
    }


def _prune_release_jobs() -> None:
    cutoff = time.time() - RELEASE_JOB_TTL_SECONDS
    for job_id, job in list(_RELEASE_JOBS.items()):
        if job.get('state') in ('done', 'error'):
            finished = job.get('finished_at_ts') or job.get('started_at_ts') or 0
            if finished < cutoff:
                _RELEASE_JOBS.pop(job_id, None)


def _release_update(job_id: str, **fields) -> None:
    with _RELEASE_JOB_LOCK:
        job = _RELEASE_JOBS.get(job_id)
        if job:
            job.update(fields)


def _release_temp_dir(create: bool = False) -> Path:
    if UPLOAD_DIR.is_symlink() or _is_reparse_point(UPLOAD_DIR):
        raise ReleaseDownloadError('Каталог загрузок небезопасен')
    temp_dir = UPLOAD_DIR / _RELEASE_TEMP_DIR_NAME
    if temp_dir.exists() or temp_dir.is_symlink():
        if temp_dir.is_symlink() or _is_reparse_point(temp_dir) or not temp_dir.is_dir():
            raise ReleaseDownloadError('Временный каталог загрузки небезопасен')
    elif create:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            temp_dir.mkdir(mode=0o700)
        except FileExistsError:
            pass
        if temp_dir.is_symlink() or _is_reparse_point(temp_dir) or not temp_dir.is_dir():
            raise ReleaseDownloadError('Временный каталог загрузки небезопасен')
    return temp_dir


def _cleanup_release_downloads() -> None:
    """Remove abandoned partial files left by a crash or restart."""
    try:
        temp_dir = _release_temp_dir(create=False)
    except ReleaseDownloadError:
        return
    if not temp_dir.exists():
        return
    try:
        for child in temp_dir.iterdir():
            if child.is_file() or child.is_symlink():
                try:
                    child.unlink()
                except OSError:
                    logger.warning('Could not remove stale release download: %s', child)
    except OSError:
        logger.warning('Could not clean the release download temp directory')


def _parse_release_url(value: Any) -> tuple[str, str, str]:
    if not isinstance(value, str):
        raise HTTPException(400, 'Укажи прямую ссылку на файл GitHub Release')
    text = value.strip()
    if not text or len(text) > 2048:
        raise HTTPException(400, 'Ссылка пустая или слишком длинная')
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise HTTPException(400, 'Ссылка содержит недопустимые символы')
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        raise HTTPException(400, 'Некорректная ссылка')
    if parsed.scheme.lower() != 'https':
        raise HTTPException(400, 'Разрешены только HTTPS-ссылки')
    if parsed.username or parsed.password or port not in (None, 443):
        raise HTTPException(400, 'Ссылка содержит недопустимые параметры')
    host = (parsed.hostname or '').lower().rstrip('.')
    if not host:
        raise HTTPException(400, 'В ссылке не указан домен')
    if any(part in ('.', '..') for part in parsed.path.split('/')):
        raise HTTPException(400, 'Ссылка содержит недопустимый путь')
    return text, host, parsed.path


def validate_release_download_url(value: Any) -> str:
    """Validate the direct GitHub Release URL supplied by an administrator."""
    text, host, path = _parse_release_url(value)
    if host != _RELEASE_SOURCE_HOST:
        raise HTTPException(400, 'Разрешены только ссылки github.com на файлы релизов')
    parts = [part for part in path.split('/') if part]
    if (len(parts) < 6 or parts[2] != 'releases' or parts[3] != 'download'
            or not GITHUB_OWNER_RE.fullmatch(parts[0])
            or not GITHUB_REPO_RE.fullmatch(parts[1])
            or path.endswith('/')):
        raise HTTPException(
            400,
            'Нужна ссылка вида https://github.com/owner/repo/releases/download/tag/file',
        )
    filename = _release_display_filename(text)
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix in _RELEASE_FORBIDDEN_SUFFIXES:
        raise HTTPException(415, 'Этот тип файла нельзя размещать в загрузках сайта')
    return text


def _validate_release_redirect_url(value: str) -> str:
    text, host, path = _parse_release_url(value)
    if host == _RELEASE_SOURCE_HOST:
        parts = [part for part in path.split('/') if part]
        if (len(parts) < 6 or parts[2] != 'releases' or parts[3] != 'download'
                or not GITHUB_OWNER_RE.fullmatch(parts[0])
                or not GITHUB_REPO_RE.fullmatch(parts[1])):
            raise ReleaseDownloadError('GitHub перенаправил на недопустимый адрес')
    elif host not in _RELEASE_ASSET_HOSTS:
        raise ReleaseDownloadError('GitHub перенаправил на недопустимый домен')
    if not path or path.endswith('/'):
        raise ReleaseDownloadError('GitHub вернул ссылку без файла')
    return text


def _release_display_filename(url: str) -> str:
    try:
        raw = unquote(PurePosixPath(urlsplit(url).path).name)
    except (ValueError, UnicodeDecodeError):
        raw = ''
    name = re.sub(r'[^A-Za-z0-9._-]+', '-', raw).strip('.-')
    return (name or 'release-file')[:180]


async def _assert_public_release_host(host: str) -> None:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, 443, type=socket.SOCK_STREAM
        )
    except (socket.gaierror, OSError) as exc:
        raise ReleaseDownloadError(f'Не удалось разрешить домен {host}') from exc
    addresses = {str(info[4][0]) for info in infos if info and len(info) >= 5}
    if not addresses:
        raise ReleaseDownloadError(f'Не удалось разрешить домен {host}')
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ReleaseDownloadError(f'Некорректный адрес {address}') from exc
        if not ip.is_global:
            raise ReleaseDownloadError(
                f'Домен {host} указывает на внутренний или зарезервированный адрес'
            )


def _release_http_client() -> httpx.AsyncClient:
    options: dict[str, Any] = {
        'timeout': httpx.Timeout(connect=15.0, read=60.0, write=60.0, pool=15.0),
        'follow_redirects': False,
        'trust_env': False,
        'headers': {
            'Accept': 'application/octet-stream',
            'Accept-Encoding': 'identity',
            'User-Agent': 'stakanyash-CMS/1.0',
        },
    }
    if RELEASE_DOWNLOAD_TRANSPORT is not None:
        options['transport'] = RELEASE_DOWNLOAD_TRANSPORT
    return httpx.AsyncClient(**options)


async def _stream_release_file(job_id: str, url: str) -> tuple[Path, str, int, int | None]:
    temp_dir = _release_temp_dir(create=True)
    temp_path = temp_dir / f'{secrets.token_hex(16)}.part'
    digest = hashlib.sha256()
    received = 0
    current = url
    try:
        async with _release_http_client() as client:
            for hop in range(RELEASE_MAX_REDIRECTS + 1):
                current = _validate_release_redirect_url(current)
                host = (urlsplit(current).hostname or '').lower().rstrip('.')
                await _assert_public_release_host(host)
                async with client.stream('GET', current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        if hop >= RELEASE_MAX_REDIRECTS:
                            raise ReleaseDownloadError('Слишком много перенаправлений')
                        location = response.headers.get('location')
                        if not location:
                            raise ReleaseDownloadError('GitHub не указал адрес перенаправления')
                        current = urljoin(current, location)
                        continue
                    if response.status_code != 200:
                        raise ReleaseDownloadError(
                            f'GitHub вернул HTTP {response.status_code}'
                        )
                    length_header = response.headers.get('content-length')
                    total: int | None = None
                    if length_header:
                        try:
                            total = int(length_header)
                        except (TypeError, ValueError):
                            total = None
                        if total is not None and (total < 0 or total > MAX_RELEASE_DOWNLOAD_BYTES):
                            raise ReleaseDownloadError('Файл больше допустимого размера')
                    _release_update(job_id, total_bytes=total, state='downloading')
                    with temp_path.open('xb') as output:
                        async for chunk in response.aiter_bytes():
                            if not chunk:
                                continue
                            received += len(chunk)
                            if received > MAX_RELEASE_DOWNLOAD_BYTES:
                                raise ReleaseDownloadError('Файл больше допустимого размера')
                            output.write(chunk)
                            digest.update(chunk)
                            _release_update(job_id, bytes_received=received)
                        output.flush()
                        try:
                            os.fsync(output.fileno())
                        except OSError:
                            pass
                    if total is not None and received != total:
                        raise ReleaseDownloadError(
                            f'Файл получен не полностью: {received} из {total} байт'
                        )
                    if received <= 0:
                        raise ReleaseDownloadError('GitHub вернул пустой файл')
                    return temp_path, digest.hexdigest(), received, total
            raise ReleaseDownloadError('Слишком много перенаправлений')
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _release_storage_has_room(size: int) -> bool:
    file_count = 0
    current_total = 0
    for kind, path, entry in _iter_upload_entries():
        if kind != 'file' or _is_protected_upload_path(path):
            continue
        file_count += 1
        try:
            current_total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            pass
    return file_count < MAX_UPLOAD_FILES and current_total + size <= MAX_UPLOAD_TOTAL_BYTES


def _finalize_release_file(temp_path: Path, digest: str, filename: str) -> tuple[str, Path]:
    if temp_path.is_symlink() or _is_reparse_point(temp_path):
        raise ReleaseDownloadError('Временный файл небезопасен')
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    final_name = f'{digest[:40]}-{filename}'
    final_path = UPLOAD_DIR / final_name
    if final_path.exists() or final_path.is_symlink():
        if (final_path.is_file() and not final_path.is_symlink()
                and not _is_reparse_point(final_path)
                and _sha256_file(final_path) == digest):
            temp_path.unlink(missing_ok=True)
            return final_name, final_path
        raise ReleaseDownloadError('Файл с таким именем уже существует')
    try:
        size = temp_path.stat().st_size
    except OSError as exc:
        raise ReleaseDownloadError('Не удалось прочитать скачанный файл') from exc
    if not _release_storage_has_room(size):
        raise ReleaseDownloadError('Достигнут общий лимит хранилища загрузок')
    os.replace(temp_path, final_path)
    try:
        os.chmod(final_path, 0o600)
    except OSError:
        pass
    try:
        _fsync_directory(UPLOAD_DIR)
    except OSError:
        pass
    return final_name, final_path


async def _run_release_download(job_id: str) -> None:
    temp_path: Path | None = None
    try:
        with _RELEASE_JOB_LOCK:
            job = _RELEASE_JOBS.get(job_id)
            if not job:
                return
            url = str(job['url'])
            filename = str(job['filename'])
        _release_update(job_id, state='downloading', total_bytes=None, bytes_received=0)
        async with asyncio.timeout(RELEASE_DOWNLOAD_TIMEOUT_SECONDS):
            temp_path, digest, received, total = await _stream_release_file(
                job_id, url
            )
        _release_update(job_id, state='finalizing', total_bytes=total,
                        bytes_received=received)
        final_name, final_path = _finalize_release_file(temp_path, digest, filename)
        temp_path = None
        _release_update(
            job_id,
            state='done',
            filename=filename,
            total_bytes=total,
            bytes_received=received,
            sha256=digest,
            file_url=f'/api/media/{final_name}',
            finished_at=datetime.now(timezone.utc).isoformat(),
            finished_at_ts=time.time(),
        )
        logger.info('Release file downloaded: %s (%s bytes)', final_path.name, received)
    except ReleaseDownloadError as exc:
        _release_update(job_id, state='error', error=str(exc),
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        finished_at_ts=time.time())
        logger.warning('Release download failed: %s', exc)
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        _release_update(job_id, state='error',
                        error=f'Соединение с GitHub прервано: {exc}'.strip(),
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        finished_at_ts=time.time())
        logger.warning('Release download connection error: %s', exc)
    except Exception as exc:
        _release_update(job_id, state='error', error='Не удалось скачать файл',
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        finished_at_ts=time.time())
        logger.exception('Unexpected release download error: %s', exc)
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


@app.post('/api/admin/releases/download')
async def start_release_download(request: Request, _: sqlite3.Row = Depends(require_admin)):
    body = await read_json(request)
    url = validate_release_download_url(body.get('url'))
    filename = _release_display_filename(url)
    job_id = secrets.token_hex(16)
    now = datetime.now(timezone.utc).isoformat()
    job = {
        'job_id': job_id,
        'state': 'queued',
        'url': url,
        'filename': filename,
        'bytes_received': 0,
        'total_bytes': None,
        'sha256': None,
        'file_url': None,
        'error': None,
        'started_at': now,
        'started_at_ts': time.time(),
        'finished_at': None,
        'finished_at_ts': None,
    }
    with _RELEASE_JOB_LOCK:
        _prune_release_jobs()
        if len(_RELEASE_JOBS) > 200:
            raise HTTPException(429, 'Слишком много одновременных загрузок')
        _RELEASE_JOBS[job_id] = job
    task = asyncio.create_task(_run_release_download(job_id))
    _RELEASE_TASKS.add(task)
    task.add_done_callback(_RELEASE_TASKS.discard)
    return _release_job_snapshot(job)


@app.get('/api/admin/releases/download/{job_id}')
def release_download_status(job_id: str, _: sqlite3.Row = Depends(require_admin)):
    if not _RELEASE_JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(404, 'Загрузка не найдена')
    with _RELEASE_JOB_LOCK:
        _prune_release_jobs()
        job = _RELEASE_JOBS.get(job_id)
        if not job:
            raise HTTPException(404, 'Загрузка не найдена')
        snapshot = _release_job_snapshot(job)
    return snapshot


class UploadUsageError(RuntimeError):
    pass


_UPLOAD_TOKEN_RE = re.compile(r'[A-Za-z0-9._-]{1,300}')
_UPLOAD_REL_PART_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,254}\Z')
_UPLOAD_REL_MAX_PARTS = 32


def _is_reparse_point(path: Path) -> bool:
    # Windows junctions are directories, not Path.is_symlink(), so check the
    # reparse-point attribute explicitly before descending or unlinking.
    try:
        attributes = path.lstat().st_file_attributes
    except (OSError, AttributeError):
        return False
    return bool(attributes & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _is_protected_upload_path(path: Path) -> bool:
    # Defensive guard for a misconfigured CMS_UPLOAD_DIR: never treat the
    # database, its sidecars, the restore marker or CMS temp dirs as uploads.
    if path.name in _PROTECTED_UPLOAD_NAMES:
        return True
    if any(part.startswith(_PROTECTED_UPLOAD_PREFIXES) for part in path.parts):
        return True
    try:
        resolved = path.resolve()
        if resolved == DB_PATH.resolve() or resolved == RESTORE_MARKER.resolve():
            return True
        backup_root = BACKUP_DIR.resolve()
        upload_root = UPLOAD_DIR.resolve()
        if resolved == backup_root:
            return True
        if resolved.is_relative_to(backup_root) and not upload_root.is_relative_to(backup_root):
            return True
        return False
    except OSError:
        return False


def _collect_upload_tokens(value, tokens):
    if isinstance(value, str):
        try:
            decoded = html.unescape(unquote(value))
        except (UnicodeDecodeError, ValueError):
            decoded = value
        tokens.update(_UPLOAD_TOKEN_RE.findall(decoded.lower()))
    elif isinstance(value, dict):
        for item in value.values():
            _collect_upload_tokens(item, tokens)
    elif isinstance(value, list):
        for item in value:
            _collect_upload_tokens(item, tokens)


def _used_upload_tokens():
    # All project fields (both languages, README, gallery, releases, credits)
    # are walked recursively. Publications (including drafts), categories and
    # settings are included too, so a file mentioned there is never considered
    # unused.
    with db_conn() as con:
        projects = con.execute('SELECT id,payload FROM projects').fetchall()
        publications = con.execute(
            'SELECT cover,content_ru,content_en,summary_ru,summary_en FROM publications'
        ).fetchall()
        categories = con.execute('SELECT tag,name_ru,name_en FROM categories').fetchall()
        meta = con.execute('SELECT value FROM app_meta').fetchall()
    tokens = set()
    for row in projects:
        try:
            payload = json.loads(row['payload'])
        except (TypeError, ValueError) as exc:
            raise UploadUsageError(f'Не удалось прочитать данные проекта «{row["id"]}»') from exc
        if not isinstance(payload, dict):
            raise UploadUsageError(f'Некорректные данные проекта «{row["id"]}»')
        _collect_upload_tokens(payload, tokens)
    for row in publications:
        for key in ('cover','content_ru','content_en','summary_ru','summary_en'):
            _collect_upload_tokens(row[key], tokens)
    for row in categories:
        for key in ('tag','name_ru','name_en'):
            _collect_upload_tokens(row[key], tokens)
    for row in meta:
        _collect_upload_tokens(row['value'], tokens)
    return tokens


def _iter_upload_entries():
    if not UPLOAD_DIR.exists():
        return
    stack = [UPLOAD_DIR]
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in sorted(entries, key=lambda item: item.name.lower()):
                    path = Path(entry.path)
                    if entry.is_symlink() or _is_reparse_point(path):
                        yield ('symlink', path, None)
                    elif entry.is_dir(follow_symlinks=False):
                        if entry.name.startswith(_PROTECTED_UPLOAD_PREFIXES):
                            yield ('protected', path, None)
                        else:
                            stack.append(path)
                    elif entry.is_file(follow_symlinks=False):
                        yield ('file', path, entry)
        except OSError:
            yield ('error', Path(directory), None)


def _upload_rel_parts(rel_name: str):
    if not isinstance(rel_name, str) or not rel_name or len(rel_name) > 1024:
        raise ValueError
    if '\x00' in rel_name or '\\' in rel_name:
        raise ValueError
    pure = PurePosixPath(rel_name)
    if pure.is_absolute() or not pure.parts or len(pure.parts) > _UPLOAD_REL_MAX_PARTS:
        raise ValueError
    if any(part in ('', '.', '..') for part in pure.parts):
        raise ValueError
    if any(not _UPLOAD_REL_PART_RE.fullmatch(part) or part.endswith(('.', ' ')) for part in pure.parts):
        raise ValueError
    return pure.parts


def _resolve_upload_target(rel_name: str):
    parts = _upload_rel_parts(rel_name)
    current = UPLOAD_DIR
    for part in parts:
        current = current / part
        if current.is_symlink() or _is_reparse_point(current):
            return None
    return current


def _scan_unused_uploads():
    if UPLOAD_DIR.is_symlink() or _is_reparse_point(UPLOAD_DIR):
        raise UploadUsageError('Каталог загрузок является символической ссылкой')
    used = _used_upload_tokens()
    files = []
    warnings = []
    total = 0
    if not UPLOAD_DIR.exists():
        return files, total, warnings
    root = UPLOAD_DIR.resolve()
    for kind, path, entry in _iter_upload_entries():
        rel = path.relative_to(UPLOAD_DIR)
        label = rel.as_posix()
        if kind == 'symlink':
            warnings.append(f'Пропущена символическая ссылка: {label}')
            continue
        if kind == 'error':
            warnings.append(f'Не удалось прочитать каталог: {label}')
            continue
        if kind == 'protected':
            warnings.append(f'Пропущен служебный каталог CMS: {label}')
            continue
        try:
            parts = _upload_rel_parts(label)
        except ValueError:
            warnings.append(f'Пропущен файл с недопустимым именем: {label}')
            continue
        current = UPLOAD_DIR
        unsafe = False
        for part in parts:
            current = current / part
            if current.is_symlink() or _is_reparse_point(current):
                unsafe = True
                break
        if unsafe:
            warnings.append(f'Пропущена символическая ссылка: {label}')
            continue
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root) or not resolved.is_file():
                warnings.append(f'Пропущен небезопасный путь: {label}')
                continue
            if _is_protected_upload_path(resolved):
                warnings.append(f'Пропущен служебный файл CMS: {label}')
                continue
            file_stat = entry.stat(follow_symlinks=False)
            size = file_stat.st_size
            modified = datetime.fromtimestamp(file_stat.st_mtime, tz=timezone.utc).isoformat()
        except (OSError, RuntimeError):
            warnings.append(f'Не удалось прочитать файл: {label}')
            continue
        if path.name.lower() in used:
            continue
        files.append({'filename': label, 'size': size, 'modified_at': modified})
        total += size
    files.sort(key=lambda item: item['filename'].lower())
    return files, total, warnings


@app.get('/api/admin/uploads/unused')
async def scan_unused_uploads(_:sqlite3.Row=Depends(require_admin)):
    async with async_data_lock():
        try:
            files, total, warnings = _scan_unused_uploads()
        except UploadUsageError as exc:
            raise HTTPException(409, f'{exc}. Сканирование отменено; файлы не считаются неиспользуемыми.')
    return {'ok': True, 'files': files, 'total_count': len(files), 'total_size': total,
            'warnings': warnings, 'scanned_at': datetime.now(timezone.utc).isoformat()}


@app.post('/api/admin/uploads/delete')
async def delete_unused_uploads(request: Request, _:sqlite3.Row=Depends(require_admin)):
    body = await read_json(request)
    if str(body.get('confirmation', '')) != 'DELETE':
        raise HTTPException(400, 'Подтверждение удаления не совпадает')
    raw = body.get('filenames')
    if not isinstance(raw, list) or not raw:
        raise HTTPException(400, 'Выбери файлы для удаления')
    if len(raw) > 1000:
        raise HTTPException(413, 'Слишком много файлов за один раз')
    names = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            raise HTTPException(400, 'Некорректный список файлов')
        name = item.strip()
        try:
            _upload_rel_parts(name)
        except ValueError:
            raise HTTPException(400, 'Недопустимое имя файла')
        if name not in seen:
            seen.add(name)
            names.append(name)
    if UPLOAD_DIR.is_symlink() or _is_reparse_point(UPLOAD_DIR):
        raise HTTPException(409, 'Каталог загрузок является символической ссылкой; удаление отменено')
    async with async_data_lock():
        try:
            # Fresh usage snapshot for every delete request, independent of any earlier scan.
            used = _used_upload_tokens()
        except UploadUsageError as exc:
            raise HTTPException(409, f'{exc}. Удаление отменено; файлы не изменены.')
        root = UPLOAD_DIR.resolve()
        results = []
        deleted = 0
        freed = 0
        for name in names:
            candidate = _resolve_upload_target(name)
            if candidate is None:
                results.append({'filename': name, 'status': 'unsafe',
                                'message': 'Символическая ссылка или небезопасный путь; файл не удалён.'})
                continue
            try:
                if not candidate.exists() and not candidate.is_symlink() and not _is_reparse_point(candidate):
                    results.append({'filename': name, 'status': 'missing', 'message': 'Файл не найден.'})
                    continue
                if candidate.is_symlink() or _is_reparse_point(candidate) or not candidate.is_file():
                    results.append({'filename': name, 'status': 'unsafe',
                                    'message': 'Это не обычный файл; удаление отменено.'})
                    continue
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    results.append({'filename': name, 'status': 'unsafe',
                                    'message': 'Путь выходит за пределы каталога загрузок; удаление отменено.'})
                    continue
                if _is_protected_upload_path(resolved):
                    results.append({'filename': name, 'status': 'unsafe',
                                    'message': 'Файл относится к служебным данным CMS; удаление отменено.'})
                    continue
                # Re-check immediately before unlinking, under the data lock.
                if candidate.name.lower() in used:
                    results.append({'filename': name, 'status': 'used',
                                    'message': 'Файл используется проектом; удаление отменено.'})
                    continue
                size = candidate.stat(follow_symlinks=False).st_size
                candidate.unlink()
                deleted += 1
                freed += size
                results.append({'filename': name, 'status': 'deleted', 'message': 'Файл удалён.', 'size': size})
            except FileNotFoundError:
                results.append({'filename': name, 'status': 'missing', 'message': 'Файл не найден.'})
            except OSError:
                results.append({'filename': name, 'status': 'error', 'message': 'Не удалось удалить файл.'})
        return {'ok': True, 'results': results, 'requested_count': len(names),
                'deleted_count': deleted, 'freed_bytes': freed}

BACKUP_FORMAT = 1
BACKUP_MANIFEST_NAME = 'manifest.json'
_BACKUP_NAME_RE = re.compile(r'cms-backup-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.zip\Z')
MAX_DATABASE_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
RESTORE_REQUEST_LOCK = threading.Lock()


def single_restore(func):
    """Allow only one restore request to upload/validate/activate at a time."""
    @wraps(func)
    async def wrapper(*args, **kwargs):
        if not RESTORE_REQUEST_LOCK.acquire(blocking=False):
            raise HTTPException(409, 'Восстановление уже выполняется. Дождись завершения.')
        try:
            return await func(*args, **kwargs)
        finally:
            RESTORE_REQUEST_LOCK.release()
    return wrapper


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_upload_files():
    """List regular upload files without following symlinks or reparse points."""
    if UPLOAD_DIR.is_symlink() or _is_reparse_point(UPLOAD_DIR):
        raise HTTPException(400, 'Каталог загрузок является символической ссылкой')
    if not UPLOAD_DIR.exists():
        return [], 0
    files = []
    total = 0
    for kind, path, entry in _iter_upload_entries():
        if kind == 'symlink':
            logger.warning('Backup skipped a symbolic link in upload storage: %s', path)
            continue
        if kind == 'protected':
            continue
        if kind == 'error':
            raise HTTPException(409, f'Не удалось прочитать каталог загрузок: {path}')
        if kind != 'file' or _is_protected_upload_path(path):
            continue
        try:
            file_stat = entry.stat(follow_symlinks=False)
        except OSError as exc:
            raise HTTPException(409, f'Не удалось прочитать файл загрузки: {path}') from exc
        if not stat.S_ISREG(file_stat.st_mode):
            continue
        rel_name = path.relative_to(UPLOAD_DIR).as_posix()
        files.append((rel_name, path, file_stat.st_size))
        total += file_stat.st_size
    files.sort(key=lambda item: item[0].lower())
    return files, total


def _build_backup_archive(temp_dir: Path) -> Path:
    """Build a consistent ZIP from a SQLite online backup and upload files.

    The caller must already hold DATA_LOCK (or otherwise serialize writes).
    """
    db_copy = temp_dir / 'cms.sqlite3'
    with db_conn() as source:
        destination = sqlite3.connect(db_copy)
        try:
            source.backup(destination)
        finally:
            destination.close()
    try:
        os.chmod(db_copy, 0o600)
    except OSError:
        pass
    db_size = db_copy.stat().st_size
    if db_size > MAX_DATABASE_BYTES:
        raise HTTPException(413, 'База данных превышает лимит размера, поддерживаемый восстановлением')

    upload_files, upload_total = _backup_upload_files()
    if len(upload_files) > MAX_UPLOAD_FILES or upload_total > MAX_UPLOAD_TOTAL_BYTES:
        raise HTTPException(413, 'Хранилище загрузок превышает лимиты резервного копирования')
    if len(upload_files) + 2 > MAX_RESTORE_FILES or db_size + upload_total > MAX_RESTORE_TOTAL_BYTES:
        raise HTTPException(413, 'Объём данных превышает лимиты восстановления')

    upload_manifest = []
    archive_path = temp_dir / 'stakanyash-cms-backup.zip'
    with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(db_copy, 'cms.sqlite3')
        for rel_name, path, size in upload_files:
            digest = _sha256_file(path)
            archive.write(path, f'uploads/{rel_name}')
            upload_manifest.append({'name': rel_name, 'size': size, 'sha256': digest})
        manifest = {
            'format': BACKUP_FORMAT,
            'created_at': datetime.now(timezone.utc).isoformat(),
            'database': {'name': 'cms.sqlite3', 'size': db_size, 'sha256': _sha256_file(db_copy)},
            'uploads': upload_manifest,
        }
        archive.writestr(BACKUP_MANIFEST_NAME,
                         json.dumps(manifest, ensure_ascii=False, separators=(',', ':')))
    try:
        with archive_path.open('rb') as handle:
            os.fsync(handle.fileno())
        os.chmod(archive_path, 0o600)
    except OSError:
        pass
    if archive_path.stat().st_size > MAX_RESTORE_ARCHIVE_BYTES:
        raise HTTPException(413, 'Резервная копия превышает максимальный размер архива восстановления')
    return archive_path


def _restore_archive_to_staging(archive_path: Path, staging_dir: Path):
    try:
        with zipfile.ZipFile(archive_path) as archive:
            return _validate_restore_archive(archive, staging_dir)
    except zipfile.BadZipFile:
        raise HTTPException(400, 'Повреждённый ZIP-архив')


def _verify_backup_archive(archive_path: Path, verify_dir: Path) -> dict[str, Any]:
    """Prove that an archive can be safely unpacked and restored.

    This performs a full extraction and SQLite validation in an isolated
    directory, so a backup is only accepted after a test restore.
    """
    verify_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    staged_db, staged_uploads = _restore_archive_to_staging(archive_path, verify_dir)
    _validate_restore_database(staged_db)
    return {
        'staged_db': staged_db,
        'staged_uploads': staged_uploads,
    }


def _backup_files() -> list[Path]:
    try:
        entries = [item for item in BACKUP_DIR.iterdir()
                   if item.is_file() and not item.is_symlink() and _BACKUP_NAME_RE.fullmatch(item.name)]
    except OSError:
        return []
    def modified(item: Path) -> float:
        try:
            return item.stat().st_mtime
        except OSError:
            return 0.0
    return sorted(entries, key=modified, reverse=True)


def _prune_backups():
    files = _backup_files()
    cutoff = time.time() - BACKUP_MAX_AGE_DAYS * 86400
    removed = 0
    for index, item in enumerate(files):
        try:
            too_old = item.stat().st_mtime < cutoff
        except OSError:
            too_old = True
        if index >= BACKUP_KEEP or too_old:
            try:
                item.unlink()
                removed += 1
            except OSError:
                logger.warning('Could not remove old backup %s', item)
    if removed:
        logger.info('Backup retention removed %d old archive(s)', removed)


def create_automatic_backup() -> Path | None:
    """Create, verify and retain an automatic backup. Safe to call from a thread."""
    if RESTORE_IN_PROGRESS.is_set():
        return None
    if not DATA_LOCK.acquire(timeout=300):
        logger.warning('Automatic backup skipped: data lock is busy')
        return None
    work_dir = None
    try:
        if BACKUP_DIR.is_symlink() or _is_reparse_point(BACKUP_DIR):
            raise HTTPException(400, 'Каталог резервных копий является символической ссылкой')
        BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(BACKUP_DIR, 0o700)
        except OSError:
            pass
        work_dir = Path(tempfile.mkdtemp(prefix='cms-backup-', dir=str(DB_PATH.parent)))
        archive_path = _build_backup_archive(work_dir)
        _verify_backup_archive(archive_path, work_dir / 'verify')
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        destination = BACKUP_DIR / f'cms-backup-{stamp}-{secrets.token_hex(4)}.zip'
        try:
            os.replace(archive_path, destination)
        except OSError:
            # Support a backup directory on a different filesystem.
            shutil.copy2(archive_path, destination)
            archive_path.unlink(missing_ok=True)
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
        _fsync_directory(BACKUP_DIR)
        _prune_backups()
        logger.info('Automatic backup created: %s', destination.name)
        return destination
    except HTTPException as exc:
        logger.error('Automatic backup rejected: %s', exc.detail)
        return None
    except Exception:
        logger.exception('Automatic backup failed')
        return None
    finally:
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)
        DATA_LOCK.release()


async def backup_scheduler():
    while True:
        try:
            if BACKUP_INTERVAL_HOURS > 0 and not RESTORE_IN_PROGRESS.is_set():
                files = _backup_files()
                newest = 0.0
                if files:
                    try:
                        newest = files[0].stat().st_mtime
                    except OSError:
                        newest = 0.0
                if newest == 0.0 or time.time() - newest >= BACKUP_INTERVAL_HOURS * 3600:
                    await asyncio.to_thread(create_automatic_backup)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception('Backup scheduler error: %s', exc)
        await asyncio.sleep(3600)


@app.get('/api/admin/backup')
@serialized_sync
def backup(_:sqlite3.Row=Depends(require_admin)):
    # Build the archive on disk; do not hold the complete ZIP in process memory.
    temp_dir = Path(tempfile.mkdtemp(prefix='cms-backup-', dir=str(DB_PATH.parent)))
    try:
        archive_path = _build_backup_archive(temp_dir)
        _verify_backup_archive(archive_path, temp_dir / 'verify')
        return FileResponse(
            archive_path,
            media_type='application/zip',
            filename='stakanyash-cms-backup.zip',
            background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _validate_backup_manifest(manifest: Any, db_digest: str | None, upload_digests: dict[str, str]):
    if not isinstance(manifest, dict):
        raise HTTPException(400, 'Некорректный манифест резервной копии')
    if manifest.get('format') != BACKUP_FORMAT:
        raise HTTPException(400, 'Неподдерживаемая версия формата резервной копии')
    database = manifest.get('database')
    if (not isinstance(database, dict) or database.get('name') != 'cms.sqlite3'
            or not isinstance(database.get('sha256'), str)
            or not re.fullmatch(r'[0-9a-f]{64}', database['sha256'])):
        raise HTTPException(400, 'Манифест резервной копии не содержит контрольную сумму базы данных')
    if db_digest is None or not hmac.compare_digest(database['sha256'], db_digest):
        raise HTTPException(400, 'Контрольная сумма базы данных в резервной копии не совпадает')
    uploads = manifest.get('uploads')
    if not isinstance(uploads, list):
        raise HTTPException(400, 'Некорректный список файлов в манифесте')
    expected = {}
    for item in uploads:
        if not isinstance(item, dict):
            raise HTTPException(400, 'Некорректная запись файла в манифесте')
        name = item.get('name')
        digest = item.get('sha256')
        if not isinstance(name, str) or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise HTTPException(400, 'Некорректная запись файла в манифесте')
        try:
            _upload_rel_parts(name)
        except ValueError:
            raise HTTPException(400, 'Недопустимый путь файла в манифесте')
        if name in expected:
            raise HTTPException(400, 'Повторяющаяся запись файла в манифесте')
        expected[name] = digest
    if set(expected) != set(upload_digests):
        raise HTTPException(400, 'Состав файлов не совпадает с манифестом резервной копии')
    for name, digest in expected.items():
        if not hmac.compare_digest(digest, upload_digests[name]):
            raise HTTPException(400, f'Контрольная сумма файла не совпадает: {name}')


def _validate_restore_archive(archive: zipfile.ZipFile, temp_dir: Path):
    infos = archive.infolist()
    if len(infos) > MAX_RESTORE_FILES:
        raise HTTPException(413, 'В архиве слишком много файлов')
    seen = set()
    total_unpacked = 0
    uploads_unpacked = 0
    uploads_count = 0
    staged_db = temp_dir / 'cms.sqlite3'
    staged_uploads = temp_dir / 'uploads'
    staged_uploads.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging_root = temp_dir.resolve()
    found_db = False
    manifest = None
    db_digest = None
    upload_digests: dict[str, str] = {}

    for info in infos:
        # ZIP member paths are POSIX paths regardless of the host OS.
        raw_name = info.filename
        if (not raw_name or '\\' in raw_name or raw_name.startswith('/')
                or re.match(r'^[A-Za-z]:', raw_name) or re.search(r'[\x00-\x1f]', raw_name)):
            raise HTTPException(400, 'Недопустимый путь внутри архива')
        member = PurePosixPath(raw_name)
        if member.is_absolute() or any(part in ('', '.', '..') for part in member.parts):
            raise HTTPException(400, 'Недопустимый путь внутри архива')
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_ISLNK(mode):
            raise HTTPException(400, 'Символические ссылки в архиве запрещены')
        normalized = member.as_posix().rstrip('/')
        if normalized in seen:
            raise HTTPException(400, 'В архиве обнаружены повторяющиеся пути')
        seen.add(normalized)
        if info.is_dir():
            continue
        if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG):
            raise HTTPException(400, 'В архиве обнаружен необычный тип файла')
        if info.flag_bits & 0x1:
            raise HTTPException(400, 'Зашифрованные ZIP-элементы не поддерживаются')
        if info.file_size < 0 or info.compress_size < 0:
            raise HTTPException(400, 'Некорректный размер элемента архива')
        total_unpacked += info.file_size
        if total_unpacked > MAX_RESTORE_TOTAL_BYTES:
            raise HTTPException(413, 'Распакованный архив превышает допустимый общий размер')
        if info.file_size > 1024 * 1024 and info.compress_size == 0:
            raise HTTPException(400, 'Некорректный коэффициент сжатия')
        if info.compress_size and info.file_size / info.compress_size > 200:
            raise HTTPException(413, 'Слишком высокая степень сжатия элемента архива')

        if normalized == BACKUP_MANIFEST_NAME:
            if manifest is not None:
                raise HTTPException(400, 'В архиве несколько манифестов')
            if info.file_size > MAX_MANIFEST_BYTES:
                raise HTTPException(413, 'Манифест резервной копии слишком большой')
            with archive.open(info, 'r') as source:
                raw_manifest = source.read(MAX_MANIFEST_BYTES + 1)
            if len(raw_manifest) != info.file_size:
                raise HTTPException(400, 'Размер манифеста не совпадает с заявленным')
            try:
                manifest = json.loads(raw_manifest.decode('utf-8'))
            except (ValueError, UnicodeDecodeError):
                raise HTTPException(400, 'Манифест резервной копии повреждён')
            continue

        if normalized == 'cms.sqlite3':
            if found_db:
                raise HTTPException(400, 'В архиве несколько файлов базы данных')
            if info.file_size > MAX_DATABASE_BYTES:
                raise HTTPException(413, 'Файл базы данных слишком большой')
            found_db = True
            target = staged_db
            rel_name = None
        elif normalized.startswith('uploads/'):
            rel = PurePosixPath(normalized).relative_to('uploads')
            if (len(normalized) > 1024 or len(rel.parts) > _UPLOAD_REL_MAX_PARTS
                    or not rel.parts or any(
                    not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,254}', part)
                    or part.endswith(('.', ' '))
                    for part in rel.parts)):
                raise HTTPException(400, 'Некорректный путь файла')
            if info.file_size > MAX_UPLOAD_BYTES:
                raise HTTPException(413, 'Файл в архиве превышает допустимый размер')
            uploads_count += 1
            uploads_unpacked += info.file_size
            if uploads_count > MAX_UPLOAD_FILES or uploads_unpacked > MAX_UPLOAD_TOTAL_BYTES:
                raise HTTPException(413, 'Файлы в архиве превышают общий лимит хранилища загрузок')
            target = staged_uploads.joinpath(*rel.parts)
            rel_name = rel.as_posix()
        else:
            raise HTTPException(400, 'В архиве присутствуют неизвестные элементы')

        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not target.resolve().is_relative_to(staging_root):
            raise HTTPException(400, 'Путь распаковки выходит за пределы каталога восстановления')
        written = 0
        digest = hashlib.sha256()
        with archive.open(info, 'r') as src, target.open('xb') as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > info.file_size or written > MAX_RESTORE_TOTAL_BYTES:
                    raise HTTPException(413, 'Размер распакованного файла превышает лимит')
                digest.update(chunk)
                dst.write(chunk)
        if written != info.file_size:
            raise HTTPException(400, 'Размер файла в архиве не совпадает с заявленным')
        if rel_name is None:
            db_digest = digest.hexdigest()
        else:
            upload_digests[rel_name] = digest.hexdigest()
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass

    if not found_db or not staged_db.is_file():
        raise HTTPException(400, 'В архиве отсутствует cms.sqlite3')
    if manifest is not None:
        _validate_backup_manifest(manifest, db_digest, upload_digests)
    return staged_db, staged_uploads


def _validate_restore_database(staged_db: Path):
    check = sqlite3.connect(staged_db, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000)
    try:
        check.execute(f'PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}')
        check.execute('PRAGMA trusted_schema=OFF')
        try:
            integrity = check.execute('PRAGMA integrity_check').fetchall()
        except sqlite3.DatabaseError as exc:
            raise HTTPException(400, 'Резервная копия SQLite повреждена') from exc
        if not integrity or any(row[0] != 'ok' for row in integrity):
            raise HTTPException(400, 'Резервная копия SQLite повреждена')
        if check.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise HTTPException(400, 'Резервная копия SQLite содержит нарушенные внешние связи')
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {'projects', 'sessions', 'app_meta', 'categories', 'login_attempts', 'login_guard'}
        if not required.issubset(tables):
            raise HTTPException(400, 'Резервная копия имеет неподдерживаемую структуру')
        unexpected = {row[0] for row in check.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('trigger','view') AND name NOT LIKE 'sqlite_%'")}
        if unexpected:
            raise HTTPException(400, 'Резервная копия содержит неподдерживаемые объекты базы данных')
        required_columns = {
            'projects': {'id', 'payload', 'published', 'updated_at'},
            'sessions': {'token_hash', 'csrf', 'expires_at'},
            'app_meta': {'key', 'value'},
            'categories': {'tag', 'name_ru', 'name_en', 'sort_order'},
            'login_attempts': {'ip', 'failures', 'locked_until', 'updated_at'},
            'login_guard': {'id', 'failures', 'locked_until'},
        }
        for table, expected in required_columns.items():
            actual = {row[1] for row in check.execute(f'PRAGMA table_info("{table}")')}
            if not expected.issubset(actual):
                raise HTTPException(400, f'Несовместимая структура таблицы {table}')
        check.execute('DELETE FROM sessions')
        check.execute('DELETE FROM login_attempts')
        check.execute('UPDATE login_guard SET failures=0, locked_until=0')
        check.commit()
        try:
            check.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        except sqlite3.DatabaseError:
            pass
        # Validate that project payloads are JSON objects and IDs match their rows.
        for project_id, payload in check.execute('SELECT id,payload FROM projects'):
            try:
                decoded = json.loads(payload)
            except (TypeError, ValueError):
                raise HTTPException(400, 'В резервной копии обнаружены некорректные данные проекта')
            if (not isinstance(project_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id)
                    or not isinstance(decoded, dict) or decoded.get('id') != project_id):
                raise HTTPException(400, 'В резервной копии обнаружена несовместимая запись проекта')
        if 'visual_documents' in tables:
            for page, lang, draft_json, published_json in check.execute(
                    'SELECT page,lang,draft_json,published_json FROM visual_documents'):
                for raw_document in (draft_json, published_json):
                    if not raw_document:
                        continue
                    try:
                        validate_visual_document(page, lang, json.loads(raw_document))
                    except (TypeError, ValueError, VisualValidationError):
                        raise HTTPException(400, 'В резервной копии обнаружена некорректная конфигурация визуала')
        if 'visual_versions' in tables:
            for page, lang, payload in check.execute(
                    'SELECT page,lang,payload FROM visual_versions'):
                try:
                    validate_visual_document(page, lang, json.loads(payload))
                except (TypeError, ValueError, VisualValidationError):
                    raise HTTPException(400, 'В резервной копии обнаружена некорректная версия визуала')
    finally:
        check.close()
    try:
        os.chmod(staged_db, 0o600)
    except OSError:
        pass


@app.post('/api/admin/restore')
@single_restore
async def restore_backup(file: UploadFile=File(...), confirmation: str=Form(...),
                         _:sqlite3.Row=Depends(require_admin)):
    if confirmation != 'RESTORE':
        raise HTTPException(400, 'Подтверждение восстановления не совпадает')
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix='cms-restore-', dir=str(DB_PATH.parent)))
    archive_path = temp_dir / 'incoming-backup.zip'
    archive_size = 0
    try:
        with archive_path.open('xb') as archive_output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                archive_size += len(chunk)
                if archive_size > MAX_RESTORE_ARCHIVE_BYTES:
                    raise HTTPException(413, 'Архив резервной копии слишком большой')
                archive_output.write(chunk)
            archive_output.flush()
            os.fsync(archive_output.fileno())
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        await file.close()
        raise

    await file.close()
    RESTORE_IN_PROGRESS.set()
    acquired = False
    try:
        while not DATA_LOCK.acquire(blocking=False):
            await asyncio.sleep(0.05)
        acquired = True
        try:
            with zipfile.ZipFile(archive_path) as archive:
                staged_db, staged_uploads = _validate_restore_archive(archive, temp_dir)
        except zipfile.BadZipFile:
            raise HTTPException(400, 'Повреждённый ZIP-архив')

        _validate_restore_database(staged_db)

        had_db = DB_PATH.exists()
        had_uploads = UPLOAD_DIR.exists() or UPLOAD_DIR.is_symlink()
        safety_db = DB_PATH.with_name(f'{DB_PATH.stem}.pre-restore-{secrets.token_hex(6)}{DB_PATH.suffix}')
        old_uploads = UPLOAD_DIR.with_name(UPLOAD_DIR.name + f'.pre-restore-{secrets.token_hex(6)}')

        if had_db:
            safety_tmp = temp_dir / 'current-before-restore.sqlite3'
            with db_conn() as current:
                snapshot = sqlite3.connect(safety_tmp)
                try:
                    current.backup(snapshot)
                finally:
                    snapshot.close()
            os.replace(safety_tmp, safety_db)
            os.chmod(safety_db, 0o600)

        state = {
            'had_db': had_db,
            'safety_db': safety_db.name if had_db else None,
            'had_uploads': had_uploads,
            'old_uploads': old_uploads.name if had_uploads else None,
        }
        _write_restore_marker(state)
        try:
            if had_uploads:
                os.replace(UPLOAD_DIR, old_uploads)
            _remove_db_sidecars()
            os.replace(staged_db, DB_PATH)
            os.replace(staged_uploads, UPLOAD_DIR)
            try:
                os.chmod(UPLOAD_DIR, 0o700)
            except OSError:
                pass
            # Open the restored database once so WAL mode and the schema are
            # initialized while a failure can still be rolled back. Session
            # revocation is repeated here so it cannot be lost in a WAL sidecar.
            with db_write() as restored:
                restored.execute('DELETE FROM sessions')
                restored.execute('DELETE FROM login_attempts')
                restored.execute('UPDATE login_guard SET failures=0, locked_until=0')
            _fsync_directory(UPLOAD_DIR.parent)
            _fsync_directory(DB_PATH.parent)
            # Removing the durable marker commits the restore. If the process dies
            # before this point, startup recovery restores the previous state.
            RESTORE_MARKER.unlink()
            _fsync_directory(RESTORE_MARKER.parent)
        except Exception:
            try:
                _recover_interrupted_restore()
            except Exception as recovery_error:
                logger.exception('Restore recovery failed: %s', recovery_error)
            raise

        try:
            _regenerate_published_pages()
        except Exception:
            logger.exception('Could not regenerate public pages after restore')

        return {
            'ok': True,
            'message': 'Резервная копия восстановлена. Все сессии отозваны; войди заново. Предыдущие данные сохранены рядом.'
        }
    finally:
        if acquired:
            DATA_LOCK.release()
        if RESTORE_MARKER.exists():
            # Fail closed if recovery could not finish; restart invokes recovery.
            RESTORE_IN_PROGRESS.set()
        else:
            RESTORE_IN_PROGRESS.clear()
        shutil.rmtree(temp_dir, ignore_errors=True)


# Local development: serve only public site files. Do not mount the whole project root,
# because that would expose cms/.env, the SQLite database and backend source files.
from fastapi.staticfiles import StaticFiles
SITE_ROOT = Path(os.getenv('CMS_SITE_DIR', str(ROOT.parent))).resolve()
PROJECT_TEMPLATE = SITE_ROOT / 'project.html'

def _legacy_redirect(path: str, request: Request):
    query = request.url.query
    target = f'{path}?{query}' if query else path
    return RedirectResponse(target, status_code=301)


def _serve_public_page(request: Request, page: str, lang: str, base_file: str,
                       status_code: int = 200):
    """Serve the baked published page when available, otherwise the base shell."""
    target = _generated_page_path(page, lang)
    try:
        if (target.is_file() and not target.is_symlink()
                and not _is_reparse_point(target)):
            html = target.read_text(encoding='utf-8')
            nonce = getattr(request.state, 'csp_nonce', '') or secrets.token_urlsafe(18)
            html = html.replace(
                f'nonce="{VISUAL_NONCE_PLACEHOLDER}"', f'nonce="{nonce}"'
            )
            return HTMLResponse(
                html,
                status_code=status_code,
                headers={'Cache-Control': 'no-cache'},
            )
    except (OSError, RuntimeError):
        logger.exception('Could not read generated public page: %s', target)
    return FileResponse(SITE_ROOT / base_file, status_code=status_code)


def _serve_publication_shell(lang: str, slug: str | None):
    page = (SITE_ROOT / 'publication.html').read_text(encoding='utf-8')
    prefix = '/en' if lang == 'en' else ''
    if not slug or not _PUBLICATION_SLUG_RE.fullmatch(slug):
        page = _publication_page_meta(
            page, lang,
            'Публикация не найдена - stakanyash' if lang == 'ru' else 'Publication not found - stakanyash',
            'Запрошенная публикация не найдена.' if lang == 'ru' else 'The requested publication was not found.',
            f'https://stakanyash.ru{prefix}/publications',
        )
        return HTMLResponse(page, status_code=404,
                            headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})
    with db_conn() as con:
        row = con.execute(
            "SELECT * FROM publications WHERE slug=? AND status='published'", (slug,)
        ).fetchone()
    if not row:
        page = _publication_page_meta(
            page, lang,
            'Публикация не найдена - stakanyash' if lang == 'ru' else 'Publication not found - stakanyash',
            'Запрошенная публикация не найдена.' if lang == 'ru' else 'The requested publication was not found.',
            f'https://stakanyash.ru{prefix}/publications',
        )
        return HTMLResponse(page, status_code=404,
                            headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow'})
    title = _publication_pick(row, 'title', lang)
    summary = _publication_pick(row, 'summary', lang)
    if not summary.strip():
        summary = _publication_summary_from_content(_publication_pick(row, 'content', lang))
    canonical = f'https://stakanyash.ru{prefix}/publication?slug={slug}'
    page = _publication_page_meta(
        page, lang, f'{title} - stakanyash' if title else 'Публикация - stakanyash',
        summary or title, canonical, cover=row['cover'], og_type='article',
    )
    return HTMLResponse(page, headers={'Cache-Control': 'no-cache'})


def _serve_publication_list_page(request: Request, lang: str, title: str,
                                 description: str, canonical: str):
    """Serve the publications list page with its published visual layout.

    The list itself stays fully data-driven: the baked HTML only carries the
    visual overlay (styles and the layout document), while cards, categories,
    tags and pagination are still requested from the publications API by the
    public script.
    """
    base_file = VISUAL_PAGE_FILES['publications']
    target = _generated_page_path('publications', lang)
    page = None
    try:
        if (target.is_file() and not target.is_symlink()
                and not _is_reparse_point(target)):
            page = target.read_text(encoding='utf-8')
            nonce = getattr(request.state, 'csp_nonce', '') or secrets.token_urlsafe(18)
            page = page.replace(
                f'nonce="{VISUAL_NONCE_PLACEHOLDER}"', f'nonce="{nonce}"'
            )
    except (OSError, RuntimeError):
        logger.exception('Could not read generated public page: %s', target)
        page = None
    if page is None:
        page = (SITE_ROOT / base_file).read_text(encoding='utf-8')
    page = _publication_page_meta(page, lang, title, description, canonical,
                                  og_type='website')
    return HTMLResponse(page, headers={'Cache-Control': 'no-cache'})


@app.get('/')
def public_home(request: Request):
    return _serve_public_page(request, 'home', 'ru', 'index.html')


@app.get('/index.html')
def legacy_index(request: Request): return _legacy_redirect('/', request)


@app.get('/projects')
def public_projects(request: Request):
    return _serve_public_page(request, 'catalog', 'ru', 'projects.html')


@app.get('/projects.html')
def legacy_projects(request: Request): return _legacy_redirect('/projects', request)


@app.get('/links')
def public_links(request: Request):
    return _serve_public_page(request, 'links', 'ru', 'links.html')


@app.get('/links.html')
def legacy_links(request: Request): return _legacy_redirect('/links', request)


@app.get('/publications')
def public_publications_page(request: Request):
    return _serve_publication_list_page(
        request, 'ru',
        'Публикации - stakanyash',
        'Публикации, заметки и обновления проектов stakanyash.',
        'https://stakanyash.ru/publications',
    )


@app.get('/publications.html')
def legacy_publications(request: Request): return _legacy_redirect('/publications', request)


@app.get('/publication')
def public_publication_page(request: Request, slug: str | None = None):
    return _serve_publication_shell('ru', slug)


@app.get('/publication.html')
def legacy_publication(request: Request): return _legacy_redirect('/publication', request)


@app.get('/tools')
def public_tools(): return FileResponse(SITE_ROOT / 'tools.html')


@app.get('/tools.html')
def legacy_tools(request: Request): return _legacy_redirect('/tools', request)


@app.get('/gamedev')
def public_gamedev(): return RedirectResponse('/projects#category-game', status_code=301)


@app.get('/gamedev.html')
def legacy_gamedev(request: Request): return _legacy_redirect('/gamedev', request)


@app.get('/admin.html')
def legacy_admin(request: Request): return _legacy_redirect('/admin', request)


@app.get('/en')
@app.get('/en/')
def public_home_en(request: Request):
    return _serve_public_page(request, 'home', 'en', 'index.html')


@app.get('/en/index.html')
def legacy_home_en(request: Request): return _legacy_redirect('/en', request)


@app.get('/en/projects')
def public_projects_en(request: Request):
    return _serve_public_page(request, 'catalog', 'en', 'projects.html')


@app.get('/en/projects.html')
def legacy_projects_en(request: Request): return _legacy_redirect('/en/projects', request)


@app.get('/en/gamedev')
def public_gamedev_en(): return RedirectResponse('/en/projects#category-game', status_code=301)


@app.get('/en/gamedev.html')
def legacy_gamedev_en(request: Request): return _legacy_redirect('/en/gamedev', request)


@app.get('/en/links')
def public_links_en(request: Request):
    return _serve_public_page(request, 'links', 'en', 'links.html')


@app.get('/en/links.html')
def legacy_links_en(request: Request): return _legacy_redirect('/en/links', request)


@app.get('/en/publications')
def public_publications_page_en(request: Request):
    return _serve_publication_list_page(
        request, 'en',
        'Publications - stakanyash',
        'Publications, notes and project updates by stakanyash.',
        'https://stakanyash.ru/en/publications',
    )


@app.get('/en/publications.html')
def legacy_publications_en(request: Request): return _legacy_redirect('/en/publications', request)


@app.get('/en/publication')
def public_publication_page_en(request: Request, slug: str | None = None):
    return _serve_publication_shell('en', slug)


@app.get('/en/publication.html')
def legacy_publication_en(request: Request): return _legacy_redirect('/en/publication', request)


@app.get('/project')
@app.get('/en/project')
def public_project_page(request: Request, id: str | None = None):
    lang = 'en' if request.url.path.startswith('/en/') else 'ru'
    project_id = id
    if project_id:
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id):
            return _serve_public_page(request, 'project', lang, 'project.html', status_code=404)
        con = db()
        try:
            row = con.execute('SELECT 1 FROM projects WHERE id=? AND published=1', (project_id,)).fetchone()
        finally:
            con.close()
        if not row:
            return _serve_public_page(request, 'project', lang, 'project.html', status_code=404)
    return _serve_public_page(request, 'project', lang, 'project.html')


@app.get('/project.html')
def legacy_project(request: Request): return _legacy_redirect('/project', request)


@app.get('/en/project.html')
def legacy_project_en(request: Request): return _legacy_redirect('/en/project', request)

for static_name in ('assets', 'scripts', 'styles'):
    static_dir = SITE_ROOT / static_name
    if static_dir.is_dir():
        app.mount(f'/{static_name}', StaticFiles(directory=str(static_dir)), name=static_name)
