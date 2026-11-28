import os, json, sqlite3, secrets, hashlib, hmac, time, re, asyncio, zipfile, mimetypes, ipaddress, shutil, tempfile, html, threading, stat
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from starlette.background import BackgroundTask
from datetime import datetime, timezone
from typing import Any
from functools import wraps
from contextlib import asynccontextmanager, closing
import httpx, markdown, nh3
from argon2 import PasswordHasher, Type as Argon2Type, extract_parameters, exceptions as argon2_exceptions
from fastapi import FastAPI, Request, HTTPException, Response, Depends, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, PlainTextResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.getenv('CMS_DB', '/data/cms.sqlite3'))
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
MAX_RESTORE_FILES = int(os.getenv('CMS_MAX_RESTORE_FILES', '10001'))
MAX_LOGIN_IPS = int(os.getenv('CMS_MAX_LOGIN_IPS', '10000'))
MAX_UPLOAD_FILES = int(os.getenv('CMS_MAX_UPLOAD_FILES', '10000'))
MAX_UPLOAD_TOTAL_BYTES = int(os.getenv('CMS_MAX_UPLOAD_TOTAL_MB', '1024')) * 1024 * 1024
_PROTECTED_UPLOAD_NAMES = {
    DB_PATH.name, DB_PATH.name + '-wal', DB_PATH.name + '-shm', DB_PATH.name + '-journal',
    RESTORE_MARKER.name, '.env',
}
_PROTECTED_UPLOAD_PREFIXES = ('cms-backup-', 'cms-restore-', DB_PATH.stem + '.pre-restore-')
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


def render_readme_markdown(source: str, lang: str = 'ru') -> str:
    """Render Markdown including GitHub-style blockquote alerts."""
    lines = normalize_nested_fenced_code(source).splitlines()
    output = []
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
        body_html = markdown.markdown(normalize_nested_fenced_code('\n'.join(body_lines)), extensions=['fenced_code','tables','sane_lists','md_in_html'])
        label = GITHUB_ALERT_TYPES[alert_type][1 if lang == 'en' else 0]
        output.append(
            f'<div class="markdown-alert markdown-alert-{alert_type.lower()}">'
            f'<p class="markdown-alert-title">{label}</p>{body_html}</div>'
        )
    return markdown.markdown(normalize_nested_fenced_code('\n'.join(output)), extensions=['fenced_code','tables','sane_lists','md_in_html'])


SCHEMA = '''CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, payload TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL); CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires_at INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS login_guard (id INTEGER PRIMARY KEY CHECK(id=1), failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS login_attempts (ip TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0, locked_until INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0); CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL); CREATE TABLE IF NOT EXISTS categories (tag TEXT PRIMARY KEY, name_ru TEXT NOT NULL, name_en TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0); INSERT OR IGNORE INTO login_guard(id, failures, locked_until) VALUES(1,0,0);'''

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

def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con=sqlite3.connect(DB_PATH)
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass
    con.row_factory=sqlite3.Row
    con.executescript(SCHEMA); return con


MAX_JSON_BODY = int(os.getenv('CMS_MAX_JSON_MB', '1')) * 1024 * 1024
MAX_TEXT = 20_000
MAX_LIST_ITEMS = 100
GITHUB_OWNER_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z')
GITHUB_REPO_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z')
if (MAX_JSON_BODY < 1 or MAX_UPLOAD_BYTES < 1 or MAX_RESTORE_ARCHIVE_BYTES < 1
        or MAX_RESTORE_TOTAL_BYTES < MAX_UPLOAD_BYTES or MAX_RESTORE_FILES < 1
        or MAX_LOGIN_IPS < 100 or MAX_UPLOAD_FILES < 1
        or MAX_UPLOAD_TOTAL_BYTES < MAX_UPLOAD_BYTES):
    raise RuntimeError('Invalid request/upload/restore limits')

async def read_json(request: Request, limit: int = MAX_JSON_BODY):
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(413, 'Request body too large')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, 'Invalid JSON')
    if not isinstance(value, dict):
        raise HTTPException(400, 'JSON object required')
    return value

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

def validate_text(value: Any, field: str, limit: int = MAX_TEXT, required: bool = False) -> str:
    if not isinstance(value, (str, int, float, bool)):
        raise HTTPException(400, f'Invalid {field}')
    result = str(value).strip()
    if required and not result:
        raise HTTPException(400, f'{field} is required')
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
    for item in p['downloads']:
        if not isinstance(item,dict): raise HTTPException(400,'Invalid release')
        downloads.append({k:validate_text(v,f'release {k}',1000 if k in ('url','file') else 300)
                          for k,v in item.items() if k in ('name','version','url','file','date','description','platform','size','notes','notes_ru','notes_en')})
    p['downloads']=downloads
    readme=p.get('readme') or {}
    if not isinstance(readme,dict): raise HTTPException(400,'Invalid README')
    p['readme']={**readme,
                 'markdown':validate_text(readme.get('markdown',''),'README',500_000),
                 'markdown_ru':validate_text(readme.get('markdown_ru',readme.get('markdown','')),'README RU',500_000),
                 'markdown_en':validate_text(readme.get('markdown_en',readme.get('markdown','')),'README EN',500_000)}
    return p

def public_project(row):
    p=json.loads(row['payload'])
    readme=p.get('readme')
    p['readme']={'has_content': bool((readme.get('markdown_ru') or readme.get('markdown_en') or readme.get('markdown')))} if isinstance(readme, dict) else {'has_content': False}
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
    con=db(); row=con.execute('SELECT * FROM sessions WHERE token_hash=?',(digest,)).fetchone(); con.close()
    if not row or row['expires_at'] < int(time.time()): raise HTTPException(401,'Session expired')
    csrf=request.headers.get('x-csrf-token','')
    if not hmac.compare_digest(csrf,row['csrf']): raise HTTPException(403,'CSRF validation failed')
    return row

async def sync_one_readme(project_id: str, allow_manual: bool = False):
    if RESTORE_IN_PROGRESS.is_set():
        return False
    async with async_data_lock():
        con=db()
        row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
        con.close()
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
                        if received > 500_000:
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
        con=db()
        latest=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
        if not latest:
            con.close()
            return False
        latest_project=json.loads(latest['payload'])
        latest_readme=latest_project.get('readme') or {}
        if latest_readme.get('source') == 'manual' and readme_has_content(latest_readme) and not allow_manual:
            con.close()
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
        con.commit(); con.close()
    return content is not None

async def readme_scheduler():
    while True:
        try:
            if RESTORE_IN_PROGRESS.is_set():
                await asyncio.sleep(1)
                continue
            async with async_data_lock():
                con=db(); rows=con.execute('SELECT id,payload FROM projects').fetchall(); con.close()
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
            print(f'[README scheduler] {type(exc).__name__}: {exc}', flush=True)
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
            os.replace(recovery_tmp, DB_PATH)
        finally:
            recovery_tmp.unlink(missing_ok=True)
    else:
        DB_PATH.unlink(missing_ok=True)

    _fsync_directory(UPLOAD_DIR.parent)
    _fsync_directory(DB_PATH.parent)
    RESTORE_MARKER.unlink()
    _fsync_directory(RESTORE_MARKER.parent)
    print('[restore recovery] Interrupted restore rolled back to the previous database and uploads.', flush=True)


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
    if DB_PATH.is_symlink() or UPLOAD_DIR.is_symlink():
        raise RuntimeError('CMS database and upload paths must not be symbolic links')
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    _recover_interrupted_restore()
    _cleanup_stale_temp_dirs()
    # Startup must never delete or rewrite user projects. A fresh database is
    # naturally empty; legacy records are preserved for explicit admin review.
    con=db()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(UPLOAD_DIR, 0o700)
    except OSError:
        pass
    con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('data_preservation_v1','done')")
    defaults = [('tool','Инструмент','Tool',10),('software','Программа','Software',20),('mod','Модификация','Mod',30),('game','Игра','Game',40)]
    con.executemany('INSERT OR IGNORE INTO categories(tag,name_ru,name_en,sort_order) VALUES(?,?,?,?)', defaults)
    con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('maintenance_enabled','0')")
    con.execute("INSERT OR IGNORE INTO app_meta(key,value) VALUES('maintenance_message','Сайт временно находится на техническом обслуживании.')")
    con.commit(); con.close()
    app.state.readme_task = asyncio.create_task(readme_scheduler())

@app.on_event('shutdown')
async def shutdown():
    task=getattr(app.state,'readme_task',None)
    if task: task.cancel()

def maintenance_state():
    con=db(); rows=dict((r['key'],r['value']) for r in con.execute("SELECT key,value FROM app_meta WHERE key IN ('maintenance_enabled','maintenance_message')")); con.close()
    return rows.get('maintenance_enabled') == '1', rows.get('maintenance_message','Сайт временно находится на техническом обслуживании.')


def site_setting(key: str, default: str = '') -> str:
    con=db(); row=con.execute('SELECT value FROM app_meta WHERE key=?',(key,)).fetchone(); con.close()
    return str(row['value']) if row else default

def maintenance_html(message: str, nonce: str):
    safe=__import__('html').escape(message).replace('\n','<br>')
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#171a1c"><meta name="description" content="Техническое обслуживание сайта stakanyash."><title>stakanyash</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin><link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap" rel="stylesheet"><style nonce="{nonce}">:root{{color-scheme:dark;--bg:#171a1c;--text:#f2eee8;--muted:#a9aaa5;--peach:#efa68e;--teal:#78b9b6}}*{{box-sizing:border-box}}html,body{{min-height:100%}}body{{min-height:100vh;margin:0;display:grid;place-items:center;overflow:auto;padding:28px;color:var(--text);background:radial-gradient(ellipse at 78% 12%,rgba(104,75,67,.2),transparent 34%),radial-gradient(ellipse at 12% 88%,rgba(69,128,126,.10),transparent 30%),var(--bg);font-family:'DM Sans',sans-serif;position:relative}}body:before,body:after{{content:'';position:fixed;pointer-events:none;border:1px solid rgba(239,166,142,.07);border-radius:50%}}body:before{{width:580px;height:580px;right:-310px;top:-290px}}body:after{{width:390px;height:390px;left:-260px;bottom:-240px;border-color:rgba(120,185,182,.08)}}main{{position:relative;z-index:1;text-align:center;max-width:760px;animation:appear .8s ease both}}h1{{margin:0;font:700 clamp(25px,4vw,42px)/1.25 Manrope,sans-serif;letter-spacing:-1.5px}}h1 span{{color:var(--peach)}}.message{{margin:22px auto 0;color:var(--muted);font-size:16px;line-height:1.8;white-space:normal}}.accent{{width:42px;height:2px;margin:25px auto 0;border-radius:2px;background:linear-gradient(90deg,var(--peach),var(--teal));opacity:.9}}.socials{{display:flex;justify-content:center;flex-wrap:wrap;gap:19px;margin-top:22px}}.socials a{{color:var(--muted);font:500 12px/1.5 'DM Sans',sans-serif;text-decoration:none;letter-spacing:.04em;transition:color .2s}}.socials a:hover,.socials a:focus-visible{{color:var(--peach)}}@keyframes appear{{from{{opacity:0;transform:translateY(9px)}}to{{opacity:1;transform:translateY(0)}}}}@media(prefers-reduced-motion:reduce){{*,*:before,*:after{{animation-duration:.01ms!important}}}}</style></head><body><main><h1>Сайт временно <span>недоступен.</span></h1><div class="accent" aria-hidden="true"></div><p class="message">{safe}</p><nav class="socials" aria-label="Социальные сети"><a href="https://github.com/stakanyash" target="_blank" rel="noopener noreferrer">GitHub</a><a href="https://www.youtube.com/@stakanyash" target="_blank" rel="noopener noreferrer">YouTube</a><a href="https://t.me/stakanyasher" target="_blank" rel="noopener noreferrer">Telegram</a><a href="https://discord.gg/asptBfyAWU" target="_blank" rel="noopener noreferrer">Discord</a><a href="https://vk.ru/stakanyash" target="_blank" rel="noopener noreferrer">VK</a></nav></main></body></html>'''

@app.middleware('http')
async def security_and_maintenance(request: Request, call_next):
    path = request.url.path
    if RESTORE_IN_PROGRESS.is_set() and path != '/health':
        return add_security_headers(JSONResponse({'detail':'Восстановление выполняется. Повтори запрос позже.'}, status_code=503))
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
        if content_type.startswith('application/json') and content_length > MAX_JSON_BODY:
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
    enabled, message = maintenance_state()
    allowed = (
    	path == '/admin'
    	or path.startswith('/api/admin/')
    	or path.startswith('/api/media/')
    	or path == '/health'
        or path == '/admin/project-preview'
        or path.startswith('/assets/')
        or path.startswith('/scripts/')
        or path.startswith('/styles/')
    )
    if enabled and not allowed:
        response = HTMLResponse(maintenance_html(message, request.state.csp_nonce), status_code=503,
                                headers={'Retry-After':'3600','Cache-Control':'no-store'})
    else:
        response = await call_next(request)
    if path == '/admin' or path.startswith('/api/admin/'):
        response.headers['Cache-Control'] = 'no-store'
    return add_security_headers(response, getattr(request.state, 'csp_nonce', None))

# Register after the path-aware middleware so Host validation executes first.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

def add_security_headers(response, nonce=None):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    response.headers.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
    response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    nonce = nonce or secrets.token_urlsafe(18)
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; img-src 'self' data: https:; font-src 'self' https://fonts.gstatic.com data:; "
        f"style-src 'self' 'nonce-{nonce}' https://fonts.googleapis.com; "
        f"script-src 'self' 'nonce-{nonce}'; connect-src 'self'; upgrade-insecure-requests"
    )
    if response.status_code >= 400:
        response.headers.setdefault('Cache-Control','no-store')
    return response

@app.get('/health')
def health(): return {'status':'ok'}

@app.get('/sitemap.xml')
def sitemap():
    from xml.etree.ElementTree import Element, SubElement, tostring
    root = Element('urlset', {'xmlns':'http://www.sitemaps.org/schemas/sitemap/0.9'})
    urls = [
        f'{PUBLIC_BASE_URL}/',
        f'{PUBLIC_BASE_URL}/projects',
        f'{PUBLIC_BASE_URL}/links',
        f'{PUBLIC_BASE_URL}/en',
        f'{PUBLIC_BASE_URL}/en/projects',
        f'{PUBLIC_BASE_URL}/en/links',
    ]
    con = db()
    rows = con.execute('SELECT id FROM projects WHERE published=1 ORDER BY id').fetchall()
    con.close()
    for row in rows:
        urls.append(f'{PUBLIC_BASE_URL}/project?id={row["id"]}')
        urls.append(f'{PUBLIC_BASE_URL}/en/project?id={row["id"]}')
    for url in urls:
        node = SubElement(root, 'url')
        SubElement(node, 'loc').text = url
    payload = b'<?xml version="1.0" encoding="UTF-8"?>' + tostring(root, encoding='utf-8')
    return Response(content=payload, media_type='application/xml; charset=utf-8')

@app.get('/api/categories')
def public_categories():
    con=db(); rows=[dict(r) for r in con.execute('SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag').fetchall()]; con.close(); return rows

@app.get('/api/site')
def public_site(response: Response):
    # The hero block only references a project id; the public app fetches the
    # actual project data from /api/projects so no copy can get out of date.
    response.headers['Cache-Control'] = 'no-store'
    return {'hero_project_id': site_setting('hero_project_id','')}

@app.get('/api/projects')
def list_projects():
    con=db(); rows=con.execute('SELECT * FROM projects WHERE published=1 ORDER BY json_extract(payload, "$.rank"), id').fetchall(); con.close()
    return [public_project(r) for r in rows]

@app.get('/api/projects/{project_id}/readme', response_class=HTMLResponse)
def public_readme(project_id:str, lang:str='ru'):
    if lang not in ('ru','en'):
        raise HTTPException(400,'Unsupported README language')
    con=db(); row=con.execute('SELECT payload FROM projects WHERE id=? AND published=1',(project_id,)).fetchone(); con.close()
    if not row: raise HTTPException(404,'Project not found')
    readme=json.loads(row['payload']).get('readme',{})
    raw=(readme.get('markdown_'+lang,'') if 'markdown_'+lang in readme else readme.get('markdown',''))
    if not raw.strip(): return HTMLResponse('<p>Подробное описание пока не добавлено.</p>' if lang=='ru' else '<p>No detailed description has been added yet.</p>')
    html=render_readme_markdown(raw,lang)
    allowed=['div','span','p','br','hr','h1','h2','h3','h4','h5','h6','strong','em','del','blockquote','ul','ol','li','pre','code','table','thead','tbody','tr','th','td','a','img']
    safe=nh3.clean(html, tags=set(allowed), attributes={'div':{'class'},'p':{'class'},'span':{'class'},'a':{'href','title'},'img':{'src','alt','title'},'code':{'class'},'th':{'align'},'td':{'align'}}, clean_content_tags={'script','style'}, url_schemes={'http','https','mailto'}, strip_comments=True, link_rel='noopener noreferrer')
    return HTMLResponse(safe)

@app.get('/api/admin/session')
def session_info(request: Request):
    raw=request.cookies.get('cms_session','')
    if not raw: return {'authenticated':False}
    con=db(); row=con.execute('SELECT * FROM sessions WHERE token_hash=?',(hashlib.sha256(raw.encode()).hexdigest(),)).fetchone(); con.close()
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
        con = db()
        guard = con.execute('SELECT failures, locked_until FROM login_attempts WHERE ip=?', (ip,)).fetchone()
        failures = guard['failures'] if guard else 0
        locked_until = guard['locked_until'] if guard else 0
        if locked_until > now:
            retry = locked_until - now
            con.close()
            raise HTTPException(429, f'Слишком много попыток. Попробуй снова через {retry} сек.')
        try:
            valid = await asyncio.to_thread(PASSWORD_HASHER.verify, ADMIN_PASSWORD_HASH, password)
        except (argon2_exceptions.VerifyMismatchError, argon2_exceptions.VerificationError,
                argon2_exceptions.InvalidHashError, TypeError):
            valid = False
        if not valid:
            failures += 1
            lock_until = now + LOGIN_LOCK_SECONDS if failures >= LOGIN_MAX_FAILURES else 0
            con.execute('INSERT INTO login_attempts(ip,failures,locked_until,updated_at) VALUES(?,?,?,?) '
                        'ON CONFLICT(ip) DO UPDATE SET failures=excluded.failures,locked_until=excluded.locked_until,updated_at=excluded.updated_at',
                        (ip, 0 if lock_until else failures, lock_until, now))
            con.execute('DELETE FROM login_attempts WHERE updated_at < ?', (now - 86400,))
            count = con.execute('SELECT COUNT(*) FROM login_attempts').fetchone()[0]
            if count > MAX_LOGIN_IPS:
                excess = count - MAX_LOGIN_IPS
                con.execute('DELETE FROM login_attempts WHERE ip IN (SELECT ip FROM login_attempts ORDER BY updated_at ASC LIMIT ?)', (excess,))
            con.commit()
            con.close()
            failed = True
        else:
            con.execute('DELETE FROM login_attempts WHERE ip=?', (ip,))
            raw = secrets.token_urlsafe(48)
            csrf = secrets.token_urlsafe(32)
            exp = now + SESSION_DAYS * 86400
            con.execute('DELETE FROM sessions WHERE expires_at < ?', (now,))
            con.execute('INSERT INTO sessions VALUES(?,?,?)',
                        (hashlib.sha256(raw.encode()).hexdigest(), csrf, exp))
            con.commit()
            con.close()
    if failed:
        await asyncio.sleep(0.25)
        raise HTTPException(401, 'Неверный пароль')
    response.set_cookie('cms_session', raw, httponly=True, secure=COOKIE_SECURE,
                        samesite='lax', max_age=SESSION_DAYS*86400, path='/')
    return {'authenticated':True,'csrf':csrf}

@app.post('/api/admin/logout')
@serialized_sync
def logout(response: Response, request: Request, _:sqlite3.Row=Depends(require_admin)):
    raw=request.cookies.get('cms_session',''); con=db(); con.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(raw.encode()).hexdigest(),)); con.commit(); con.close()
    response.delete_cookie('cms_session',path='/'); return {'ok':True}

@app.get('/api/admin/projects')
def admin_projects(_:sqlite3.Row=Depends(require_admin)):
    con=db(); rows=con.execute('SELECT * FROM projects ORDER BY json_extract(payload, "$.rank"), id').fetchall(); con.close()
    return [public_project(r) for r in rows]


@app.get('/api/admin/projects/{project_id}')
def admin_project_detail(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    con=db(); row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone(); con.close()
    if not row:
        raise HTTPException(404,'Project not found')
    p=json.loads(row['payload'])
    p['published']=bool(row['published']); p['updatedAt']=row['updated_at']
    return p

@app.put('/api/admin/projects/{project_id}')
async def save_project(project_id:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    async with async_data_lock():
        con=db()
        existing_row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone()
        if existing_row:
            existing=json.loads(existing_row['payload'])
            if 'readme' not in body:
                body['readme']=existing.get('readme',{})
            else:
                body['readme']=merge_readme(existing.get('readme'),body.get('readme'))
        con.close()
        p=clean_project(body)
        con_check=db()
        category_exists=con_check.execute('SELECT 1 FROM categories WHERE tag=?',(p.get('kind'),)).fetchone()
        con_check.close()
        if not category_exists:
            raise HTTPException(400,'Выбери существующую категорию')
        if p['id']!=project_id:
            raise HTTPException(400,'Project id mismatch')
        now=datetime.now(timezone.utc).isoformat()
        con=db()
        con.execute('INSERT INTO projects(id,payload,published,updated_at) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,published=excluded.published,updated_at=excluded.updated_at',
                    (p['id'],json.dumps(p,ensure_ascii=False),int(bool(p.get('published',True))),now))
        con.commit(); con.close()
    return {'ok':True,'project':p,'updatedAt':now}


@app.post('/api/admin/projects')
async def create_project(request:Request, _:sqlite3.Row=Depends(require_admin)):
    p=clean_project(await read_json(request))
    async with async_data_lock():
        con_check=db()
        category_exists=con_check.execute('SELECT 1 FROM categories WHERE tag=?',(p.get('kind'),)).fetchone()
        con_check.close()
        if not category_exists:
            raise HTTPException(400,'Выбери существующую категорию')
        now=datetime.now(timezone.utc).isoformat()
        con=db()
        try:
            con.execute('INSERT INTO projects(id,payload,published,updated_at) VALUES(?,?,?,?)',
                        (p['id'],json.dumps(p,ensure_ascii=False),int(bool(p.get('published',True))),now))
            con.commit()
        except sqlite3.IntegrityError:
            con.close()
            raise HTTPException(409,'Project id already exists')
        con.close()
    return {'ok':True,'project':p}


@app.delete('/api/admin/projects/{project_id}')
@serialized_sync
def delete_project(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    con=db()
    cur=con.execute('DELETE FROM projects WHERE id=?',(project_id,))
    if cur.rowcount:
        # Do not leave a dangling hero selection after the project is gone.
        con.execute("DELETE FROM app_meta WHERE key='hero_project_id' AND value=?",(project_id,))
    con.commit(); con.close()
    if not cur.rowcount: raise HTTPException(404,'Project not found')
    return {'ok':True}

@app.post('/api/admin/projects/{project_id}/sync-readme')
async def sync_readme(project_id:str, _:sqlite3.Row=Depends(require_admin)):
    con=db(); row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone(); con.close()
    if not row: raise HTTPException(404,'Project not found')
    p=json.loads(row['payload'])
    if not p.get('owner') or not p.get('repo'): raise HTTPException(400,'Для проекта не указаны GitHub owner/repository')
    ok=await sync_one_readme(project_id, allow_manual=True)
    con=db(); row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone(); con.close()
    result=json.loads(row['payload']).get('readme',{})
    if not ok: raise HTTPException(502,'Не удалось получить README. Предыдущая сохранённая версия не изменена; можно отредактировать её вручную.')
    return {'ok':True,'readme':result}

@app.put('/api/admin/projects/{project_id}/readme')
async def save_readme(project_id:str,request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    text=str(body.get('markdown',''))
    text_ru=str(body.get('markdown_ru',text))
    text_en=str(body.get('markdown_en',text))
    if max(map(len,(text,text_ru,text_en)))>500_000:
        raise HTTPException(413,'README too large')
    async with async_data_lock():
        con=db()
        row=con.execute('SELECT * FROM projects WHERE id=?',(project_id,)).fetchone()
        if not row:
            con.close()
            raise HTTPException(404,'Project not found')
        p=json.loads(row['payload'])
        previous=p.get('readme',{})
        p['readme']={'markdown':text,'markdown_ru':text_ru,'markdown_en':text_en,
                     'source':'manual','status':'manual',
                     'synced_at':previous.get('synced_at'),
                     'last_attempt_at':previous.get('last_attempt_at')}
        con.execute('UPDATE projects SET payload=?,updated_at=? WHERE id=?',
                    (json.dumps(p,ensure_ascii=False),datetime.now(timezone.utc).isoformat(),project_id))
        con.commit(); con.close()
    return {'ok':True}


@app.get('/api/admin/projects/{project_id}/readme-html')
def readme_html(project_id:str,lang:str='ru',_:sqlite3.Row=Depends(require_admin)):
    if lang not in ('ru','en'):
        raise HTTPException(400,'Unsupported README language')
    con=db(); row=con.execute('SELECT payload FROM projects WHERE id=?',(project_id,)).fetchone(); con.close()
    if not row: raise HTTPException(404,'Project not found')
    readme=json.loads(row['payload']).get('readme',{}); raw=(readme.get('markdown_'+lang,'') if 'markdown_'+lang in readme else readme.get('markdown',''))
    html=render_readme_markdown(raw,lang)
    allowed=['div','span','p','br','hr','h1','h2','h3','h4','h5','h6','strong','em','del','blockquote','ul','ol','li','pre','code','table','thead','tbody','tr','th','td','a','img']
    safe=nh3.clean(html, tags=set(allowed), attributes={'div':{'class'},'p':{'class'},'span':{'class'},'a':{'href','title'},'img':{'src','alt','title'},'code':{'class'},'th':{'align'},'td':{'align'}}, clean_content_tags={'script','style'}, url_schemes={'http','https','mailto'}, strip_comments=True, link_rel='noopener noreferrer')
    return HTMLResponse(safe)

@app.get('/api/admin/settings')
def admin_settings(_:sqlite3.Row=Depends(require_admin)):
    enabled,message=maintenance_state()
    con=db(); categories=[dict(r) for r in con.execute('SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag').fetchall()]; con.close()
    return {'maintenance_enabled':enabled,'maintenance_message':message,
            'hero_project_id':site_setting('hero_project_id',''),'categories':categories}

@app.put('/api/admin/settings')
async def update_settings(request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    updates={}
    if 'maintenance_message' in body:
        message=str(body.get('maintenance_message','')).strip()
        if len(message)>5000:
            raise HTTPException(413,'Текст заглушки слишком длинный')
        updates['maintenance_message']=message
    if 'hero_project_id' in body:
        hero=str(body.get('hero_project_id','')).strip()
        if hero and (len(hero)>64 or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}',hero)):
            raise HTTPException(400,'Некорректный ID проекта для Hero-блока')
        updates['hero_project_id']=hero
    if not updates:
        raise HTTPException(400,'Нет настроек для сохранения')
    async with async_data_lock():
        con=db()
        if updates.get('hero_project_id'):
            if not con.execute('SELECT 1 FROM projects WHERE id=?',(updates['hero_project_id'],)).fetchone():
                con.close()
                raise HTTPException(400,'Выбранный проект не найден')
        for key,value in updates.items():
            con.execute("INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))
        con.commit(); con.close()
    return {'ok':True,**updates}


@app.post('/api/admin/maintenance')
async def toggle_maintenance(request:Request,_:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    password=str(body.get('password',''))
    enabled=bool(body.get('enabled'))
    try:
        valid=await asyncio.to_thread(PASSWORD_HASHER.verify,ADMIN_PASSWORD_HASH,password)
    except (argon2_exceptions.VerifyMismatchError,argon2_exceptions.VerificationError,argon2_exceptions.InvalidHashError):
        valid=False
    if not valid:
        raise HTTPException(401,'Неверный пароль. Режим сайта не изменён.')
    async with async_data_lock():
        con=db()
        con.execute("INSERT INTO app_meta(key,value) VALUES('maintenance_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",('1' if enabled else '0',))
        con.commit(); con.close()
    return {'ok':True,'maintenance_enabled':enabled}


@app.post('/api/admin/categories')
async def create_category(request:Request,_:sqlite3.Row=Depends(require_admin)):
    b=await read_json(request)
    tag=str(b.get('tag','')).strip().lower()
    ru=str(b.get('name_ru','')).strip()
    en=str(b.get('name_en','')).strip()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,39}',tag) or not ru or not en or len(ru)>100 or len(en)>100:
        raise HTTPException(400,'Укажи корректный тег и названия RU/EN')
    sort_order=bounded_int(b.get('sort_order',100),'sort_order')
    async with async_data_lock():
        con=db()
        try:
            con.execute('INSERT INTO categories(tag,name_ru,name_en,sort_order) VALUES(?,?,?,?)',(tag,ru,en,sort_order))
            con.commit()
        except sqlite3.IntegrityError:
            con.close()
            raise HTTPException(409,'Категория с таким тегом уже существует')
        con.close()
    return {'ok':True}


@app.put('/api/admin/categories/{tag}')
async def update_category(tag:str,request:Request,_:sqlite3.Row=Depends(require_admin)):
    b=await read_json(request)
    ru=str(b.get('name_ru','')).strip()
    en=str(b.get('name_en','')).strip()
    if not ru or not en or len(ru)>100 or len(en)>100:
        raise HTTPException(400,'Названия RU и EN обязательны (до 100 символов)')
    sort_order=bounded_int(b.get('sort_order',100),'sort_order')
    async with async_data_lock():
        con=db()
        cur=con.execute('UPDATE categories SET name_ru=?,name_en=?,sort_order=? WHERE tag=?',(ru,en,sort_order,tag))
        con.commit(); con.close()
    if not cur.rowcount:
        raise HTTPException(404,'Категория не найдена')
    return {'ok':True}


@app.delete('/api/admin/categories/{tag}')
@serialized_sync
def delete_category(tag:str,_:sqlite3.Row=Depends(require_admin)):
    con=db()
    used=con.execute("SELECT COUNT(*) FROM projects WHERE json_extract(payload, '$.kind')=?",(tag,)).fetchone()[0]
    if used:
        con.close(); raise HTTPException(409,f'Категория используется в проектах: {used}. Сначала переназначь эти проекты.')
    cur=con.execute('DELETE FROM categories WHERE tag=?',(tag,)); con.commit(); con.close()
    if not cur.rowcount: raise HTTPException(404,'Категория не найдена')
    return {'ok':True}

@app.post('/api/admin/categories/{tag}/move')
async def move_category(tag:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    direction=str(body.get('direction',''))
    if direction not in ('up','down'):
        raise HTTPException(400,'direction must be up or down')
    async with async_data_lock():
        with closing(db()) as con:
            tags=[row['tag'] for row in con.execute('SELECT tag FROM categories ORDER BY sort_order,tag').fetchall()]
            if tag not in tags:
                raise HTTPException(404,'Категория не найдена')
            index=tags.index(tag)
            target=index-1 if direction=='up' else index+1
            if 0 <= target < len(tags):
                tags[index], tags[target] = tags[target], tags[index]
            for position, item in enumerate(tags):
                con.execute('UPDATE categories SET sort_order=? WHERE tag=?',((position+1)*10,item))
            con.commit()
    return {'ok':True}


@app.post('/api/admin/projects/{project_id}/move')
async def move_project(project_id:str, request:Request, _:sqlite3.Row=Depends(require_admin)):
    body=await read_json(request)
    direction=str(body.get('direction',''))
    if direction not in ('up','down'):
        raise HTTPException(400,'direction must be up or down')
    async with async_data_lock():
        with closing(db()) as con:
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
            con.commit()
    return {'ok':True}

@app.get('/admin',response_class=HTMLResponse)
def admin_page(request: Request):
    nonce = getattr(request.state, 'csp_nonce', '')
    html = (ROOT/'app/admin.html').read_text(encoding='utf-8')
    html = re.sub(r'<(script|style)(?=[\s>])', lambda m: f'<{m.group(1)} nonce="{nonce}"', html, flags=re.I)
    return HTMLResponse(html)


@app.post('/admin/project-preview', response_class=HTMLResponse)
async def admin_project_preview(request: Request):
    # Same-origin form POST opens the actual project page in a new tab without
    # saving the draft or making it available through the public catalogue.
    try:
        content_length = int(request.headers.get('content-length', '0') or 0)
    except ValueError:
        raise HTTPException(400, 'Invalid Content-Length')
    if content_length < 0 or content_length > MAX_JSON_BODY * 4 + 65536:
        raise HTTPException(413, 'Project preview data too large')
    form = await request.form()
    raw = request.cookies.get('cms_session', '')
    csrf = str(form.get('csrf', ''))
    if not raw:
        raise HTTPException(401, 'Authentication required')
    digest = hashlib.sha256(raw.encode()).hexdigest()
    con = db()
    session = con.execute('SELECT * FROM sessions WHERE token_hash=?', (digest,)).fetchone()
    if not session or session['expires_at'] < int(time.time()):
        con.close()
        raise HTTPException(401, 'Session expired')
    if not csrf or not hmac.compare_digest(csrf, session['csrf']):
        con.close()
        raise HTTPException(403, 'CSRF validation failed')
    categories = [dict(row) for row in con.execute(
        'SELECT tag,name_ru,name_en,sort_order FROM categories ORDER BY sort_order,tag'
    ).fetchall()]
    con.close()
    try:
        draft = json.loads(str(form.get('project', '')))
    except (ValueError, TypeError):
        raise HTTPException(400, 'Invalid project preview data')
    project = clean_project(draft)
    project['published'] = True

    page = (SITE_ROOT / 'project.html').read_text(encoding='utf-8')
    nonce = getattr(request.state, 'csp_nonce', '')
    project_json = json.dumps(project, ensure_ascii=False, separators=(',', ':'))
    categories_json = json.dumps(categories, ensure_ascii=False, separators=(',', ':'))
    csrf_json = json.dumps(csrf)
    def safe_json(value):
        return (value.replace('<', r'\u003c').replace('>', r'\u003e')
                     .replace('&', r'\u0026').replace('\u2028', r'\u2028')
                     .replace('\u2029', r'\u2029'))
    bootstrap = (
        '<base href="/">'
        '<meta name="robots" content="noindex,nofollow">'
        f'<script nonce="{nonce}">window.__CMS_PREVIEW_PROJECT__={safe_json(project_json)};'
        f'window.__CMS_PREVIEW_CATEGORIES__={safe_json(categories_json)};'
        f'window.__CMS_PREVIEW_CSRF__={csrf_json};</script>'
        '<style nonce="' + nonce + '">.cms-preview-banner{position:fixed;z-index:99999;top:12px;left:50%;transform:translateX(-50%);max-width:calc(100vw - 24px);padding:9px 15px;border:1px solid rgba(239,166,142,.45);border-radius:999px;background:rgba(23,26,28,.94);color:#f2eee8;font:600 12px/1.3 system-ui,sans-serif;letter-spacing:.02em;box-shadow:0 6px 24px rgba(0,0,0,.25);white-space:nowrap}</style>'
    )
    if '<head>' not in page or not re.search(r'<body[^>]*>', page, re.I):
        raise HTTPException(500, 'Project page template is invalid')
    page = page.replace('<head>', '<head>' + bootstrap, 1)
    page = re.sub(r'<body([^>]*)>', r'<body\1><div class="cms-preview-banner">Предпросмотр CMS · изменения не сохранены</div>', page, count=1, flags=re.I)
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
    async with async_data_lock():
        UPLOAD_DIR.mkdir(parents=True,exist_ok=True)
        current_files = [item for item in UPLOAD_DIR.rglob('*') if item.is_file() and not item.is_symlink()]
        current_total = sum(item.stat().st_size for item in current_files)
        if len(current_files) >= MAX_UPLOAD_FILES or current_total + len(data) > MAX_UPLOAD_TOTAL_BYTES:
            raise HTTPException(413, 'Достигнут общий лимит хранилища загрузок')
        safe_name=(re.sub(r'[^a-zA-Z0-9._-]+','-',Path(file.filename).name).strip('.-') or 'upload')[:180]
        target_name=f'{secrets.token_hex(8)}-{safe_name}'
        target=UPLOAD_DIR/target_name
        try:
            with target.open('xb') as output:
                output.write(data)
            os.chmod(target, 0o600)
        except FileExistsError:
            raise HTTPException(409, 'Не удалось создать уникальное имя файла')
    return {'ok':True,'url':f'/api/media/{target_name}','filename':target_name,'size':len(data)}

@app.get('/api/media/{filename}')
def media(filename:str):
    if filename != Path(filename).name or '..' in filename or not filename:
        raise HTTPException(404, 'Not found')
    root = UPLOAD_DIR.resolve()
    candidate = UPLOAD_DIR / filename
    try:
        if candidate.is_symlink():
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
        return resolved == DB_PATH.resolve() or resolved == RESTORE_MARKER.resolve()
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
    # are walked recursively. Categories and settings are included too, so a
    # file mentioned there is never considered unused.
    con = db()
    try:
        projects = con.execute('SELECT id,payload FROM projects').fetchall()
        categories = con.execute('SELECT tag,name_ru,name_en FROM categories').fetchall()
        meta = con.execute('SELECT value FROM app_meta').fetchall()
    finally:
        con.close()
    tokens = set()
    for row in projects:
        try:
            payload = json.loads(row['payload'])
        except (TypeError, ValueError) as exc:
            raise UploadUsageError(f'Не удалось прочитать данные проекта «{row["id"]}»') from exc
        if not isinstance(payload, dict):
            raise UploadUsageError(f'Некорректные данные проекта «{row["id"]}»')
        _collect_upload_tokens(payload, tokens)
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
    if any(not _UPLOAD_REL_PART_RE.fullmatch(part) for part in pure.parts):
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

@app.get('/api/admin/backup')
@serialized_sync
def backup(_:sqlite3.Row=Depends(require_admin)):
    # Build the archive on disk; do not hold the complete ZIP in process memory.
    temp_dir = Path(tempfile.mkdtemp(prefix='cms-backup-', dir=str(DB_PATH.parent)))
    try:
        backup_path = temp_dir / 'cms.sqlite3'
        con = db()
        dest = sqlite3.connect(backup_path)
        try:
            con.backup(dest)
        finally:
            dest.close()
            con.close()
        if backup_path.stat().st_size > 256 * 1024 * 1024:
            raise HTTPException(413, 'База данных превышает лимит размера, поддерживаемый восстановлением')
        upload_files = []
        upload_total = 0
        if UPLOAD_DIR.exists():
            for item in UPLOAD_DIR.rglob('*'):
                if item.is_symlink():
                    raise HTTPException(400, 'В хранилище загрузок обнаружена символическая ссылка')
                if item.is_file():
                    upload_files.append(item)
                    upload_total += item.stat().st_size
        if len(upload_files) > MAX_UPLOAD_FILES or upload_total > MAX_UPLOAD_TOTAL_BYTES:
            raise HTTPException(413, 'Хранилище загрузок превышает лимиты резервного копирования')
        if len(upload_files) + 1 > MAX_RESTORE_FILES or backup_path.stat().st_size + upload_total > MAX_RESTORE_TOTAL_BYTES:
            raise HTTPException(413, 'Объём данных превышает лимиты восстановления')
        archive_path = temp_dir / 'stakanyash-cms-backup.zip'
        with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(backup_path, 'cms.sqlite3')
            for item in upload_files:
                z.write(item, f'uploads/{item.relative_to(UPLOAD_DIR).as_posix()}')
        if archive_path.stat().st_size > MAX_RESTORE_ARCHIVE_BYTES:
            raise HTTPException(413, 'Резервная копия превышает максимальный размер архива восстановления')
        backup_path.unlink(missing_ok=True)
        return FileResponse(
            archive_path,
            media_type='application/zip',
            filename='stakanyash-cms-backup.zip',
            background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
        )
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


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
    found_db = False

    for info in infos:
        # ZIP member paths are POSIX paths regardless of the host OS.
        raw_name = info.filename
        member = PurePosixPath(raw_name)
        if (not raw_name or '\x00' in raw_name or member.is_absolute() or '\\' in raw_name
                or any(part in ('', '.', '..') for part in member.parts)
                or (info.external_attr >> 16) & 0o170000 == 0o120000):
            if info.is_dir() and raw_name.endswith('/') and not member.is_absolute() and '..' not in member.parts:
                continue
            raise HTTPException(400, 'Недопустимый путь внутри архива')
        normalized = member.as_posix().rstrip('/')
        if normalized in seen:
            raise HTTPException(400, 'В архиве обнаружены повторяющиеся пути')
        seen.add(normalized)
        if info.is_dir():
            continue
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

        if normalized == 'cms.sqlite3':
            if found_db:
                raise HTTPException(400, 'В архиве несколько файлов базы данных')
            if info.file_size > 256 * 1024 * 1024:
                raise HTTPException(413, 'Файл базы данных слишком большой')
            found_db = True
            target = staged_db
        elif normalized.startswith('uploads/'):
            rel = PurePosixPath(normalized).relative_to('uploads')
            if (not rel.parts or any(
                    not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,254}', part)
                    for part in rel.parts)):
                raise HTTPException(400, 'Некорректный путь файла')
            if info.file_size > MAX_UPLOAD_BYTES:
                raise HTTPException(413, 'Файл в архиве превышает допустимый размер')
            uploads_count += 1
            uploads_unpacked += info.file_size
            if uploads_count > MAX_UPLOAD_FILES or uploads_unpacked > MAX_UPLOAD_TOTAL_BYTES:
                raise HTTPException(413, 'Файлы в архиве превышают общий лимит хранилища загрузок')
            target = staged_uploads.joinpath(*rel.parts)
        else:
            raise HTTPException(400, 'В архиве присутствуют неизвестные элементы')

        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        written = 0
        with archive.open(info, 'r') as src, target.open('xb') as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > info.file_size or written > MAX_RESTORE_TOTAL_BYTES:
                    raise HTTPException(413, 'Размер распакованного файла превышает лимит')
                dst.write(chunk)
        if written != info.file_size:
            raise HTTPException(400, 'Размер файла в архиве не совпадает с заявленным')
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass

    if not found_db or not staged_db.is_file():
        raise HTTPException(400, 'В архиве отсутствует cms.sqlite3')
    return staged_db, staged_uploads


def _validate_restore_database(staged_db: Path):
    check = sqlite3.connect(staged_db)
    try:
        result = check.execute('PRAGMA integrity_check').fetchone()
        if not result or result[0] != 'ok':
            raise HTTPException(400, 'Резервная копия SQLite повреждена')
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {'projects', 'sessions', 'app_meta', 'categories', 'login_attempts', 'login_guard'}
        if not required.issubset(tables):
            raise HTTPException(400, 'Резервная копия имеет неподдерживаемую структуру')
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
        # Validate that project payloads are JSON objects and IDs match their rows.
        for project_id, payload in check.execute('SELECT id,payload FROM projects'):
            try:
                decoded = json.loads(payload)
            except (TypeError, ValueError):
                raise HTTPException(400, 'В резервной копии обнаружены некорректные данные проекта')
            if (not isinstance(project_id, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id)
                    or not isinstance(decoded, dict) or decoded.get('id') != project_id):
                raise HTTPException(400, 'В резервной копии обнаружена несовместимая запись проекта')
    finally:
        check.close()
    try:
        os.chmod(staged_db, 0o600)
    except OSError:
        pass


@app.post('/api/admin/restore')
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
            current = db()
            safety_tmp = temp_dir / 'current-before-restore.sqlite3'
            snapshot = sqlite3.connect(safety_tmp)
            try:
                current.backup(snapshot)
            finally:
                snapshot.close()
                current.close()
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
            os.replace(staged_db, DB_PATH)
            os.replace(staged_uploads, UPLOAD_DIR)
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
                print(f'[restore recovery] rollback deferred until restart: {type(recovery_error).__name__}: {recovery_error}', flush=True)
            raise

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


@app.get('/')
def public_home(): return FileResponse(SITE_ROOT / 'index.html')


@app.get('/index.html')
def legacy_index(request: Request): return _legacy_redirect('/', request)


@app.get('/projects')
def public_projects(): return FileResponse(SITE_ROOT / 'projects.html')


@app.get('/projects.html')
def legacy_projects(request: Request): return _legacy_redirect('/projects', request)


@app.get('/links')
def public_links(): return FileResponse(SITE_ROOT / 'links.html')


@app.get('/links.html')
def legacy_links(request: Request): return _legacy_redirect('/links', request)


@app.get('/gamedev')
def public_gamedev(): return FileResponse(SITE_ROOT / 'gamedev.html')


@app.get('/gamedev.html')
def legacy_gamedev(request: Request): return _legacy_redirect('/gamedev', request)


@app.get('/admin.html')
def legacy_admin(request: Request): return _legacy_redirect('/admin', request)


@app.get('/en')
@app.get('/en/')
def public_home_en(): return FileResponse(SITE_ROOT / 'index.html')


@app.get('/en/index.html')
def legacy_home_en(request: Request): return _legacy_redirect('/en', request)


@app.get('/en/projects')
def public_projects_en(): return FileResponse(SITE_ROOT / 'projects.html')


@app.get('/en/projects.html')
def legacy_projects_en(request: Request): return _legacy_redirect('/en/projects', request)


@app.get('/en/gamedev')
def public_gamedev_en(): return RedirectResponse('/en/projects#games', status_code=301)


@app.get('/en/gamedev.html')
def legacy_gamedev_en(request: Request): return _legacy_redirect('/en/gamedev', request)


@app.get('/en/links')
def public_links_en(): return FileResponse(SITE_ROOT / 'links.html')


@app.get('/en/links.html')
def legacy_links_en(request: Request): return _legacy_redirect('/en/links', request)


@app.get('/project')
@app.get('/en/project')
def public_project_page(request: Request, id: str | None = None):
    project_id = id
    if project_id:
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,63}', project_id):
            return FileResponse(PROJECT_TEMPLATE, status_code=404)
        con = db()
        row = con.execute('SELECT 1 FROM projects WHERE id=? AND published=1', (project_id,)).fetchone()
        con.close()
        if not row:
            return FileResponse(PROJECT_TEMPLATE, status_code=404)
    return FileResponse(PROJECT_TEMPLATE)


@app.get('/project.html')
def legacy_project(request: Request): return _legacy_redirect('/project', request)


@app.get('/en/project.html')
def legacy_project_en(request: Request): return _legacy_redirect('/en/project', request)

for static_name in ('assets', 'scripts', 'styles'):
    static_dir = SITE_ROOT / static_name
    if static_dir.is_dir():
        app.mount(f'/{static_name}', StaticFiles(directory=str(static_dir)), name=static_name)
