"""SlotRecorder 內網安裝檔站 (APK hub): the newest app installers for every SlotRecorder PC on the office network.

usage (on the always-on intranet PC):  python serve_apk.py [port]        default port 8790
    http://<this PC's IP>:<port>/              status page (which app, which version, when)
    GET  /manifest.json                         {package: {version, files:[{name,size,sha256}], cert, uploaded_at, by}}
    GET  /files/<package>/<version>/<file>      one apk (HTTP Range supported)
    PUT  /upload/<package>/<version>/<file>     upload one apk   (header X-Token + X-Sha256)
    POST /commit/<package>/<version>            publish the uploaded set as the newest version (header X-Token)

Why: a PC whose emulators are not signed in to Google Play cannot update a game by itself. The 'master' PC (Play
auto-update) publishes every new version here; the others pull it from here automatically (SlotRecorder core/hub.py).

Safety:
- only Python 3.8+ standard library; files live in ./data, nothing else is served (no listings, no paths outside data)
- uploads need the token in ./upload_token.txt (created on first start; give it only to the master PC's config.json)
- a new version is only published when it is NEWER and signed with the SAME certificate as the version before it
  (otherwise refused, both certificate fingerprints in the reply + this window); the PCs check the signature again
- keeps the newest KEEP versions of each app, deletes older ones
"""
import hashlib, html, json, os, re, secrets, shutil, sys, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', 'core')]          # apksig.py next to this file (deployed) or in ../core (repo)
import apksig  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8790
DATA = os.path.join(HERE, 'data')
TOKEN_FILE = os.path.join(HERE, 'upload_token.txt')
KEEP = 2                                                         # versions kept per app
MAX_FILE = 4 * 2**30
PKG = re.compile(r'^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$')
NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,150}\.apk$')
VER = re.compile(r'^\d{1,19}$')
LOCK = threading.Lock()


def log(*a):
    print(time.strftime('%F %T'), *a, flush=True)


def token():
    if not os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, 'w') as f: f.write(secrets.token_urlsafe(24))
    return open(TOKEN_FILE).read().strip()


def latest(pkg):
    try:
        with open(os.path.join(DATA, pkg, 'latest.json'), encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError): return None


def manifest():
    out = {}
    if os.path.isdir(DATA):
        for p in sorted(os.listdir(DATA)):
            m = PKG.match(p) and latest(p)
            if m: out[p] = m
    return out


def prune(pkg):
    base = os.path.join(DATA, pkg)
    vers = sorted((int(v) for v in os.listdir(base) if VER.match(v)), reverse=True)
    for v in vers[KEEP:]: shutil.rmtree(os.path.join(base, str(v)), ignore_errors=True)
    for n in os.listdir(base):                                   # abandoned uploads
        p = os.path.join(base, n)
        if n.startswith('.incoming_') and time.time() - os.path.getmtime(p) > 86400: shutil.rmtree(p, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    server_version = 'SlotApkHub'
    timeout = 120

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        b = body if isinstance(body, bytes) else (json.dumps(body, ensure_ascii=False, indent=1) if not isinstance(body, str) else body).encode('utf-8')
        self.send_response(code); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.send_header('X-Robots-Tag', 'noindex, nofollow'); self.end_headers()
        if self.command != 'HEAD': self.wfile.write(b)

    def _err(self, code, msg):
        if code >= 400 and code != 404: log(f'{self.client_address[0]} {self.command} {self.path} -> {code} {msg}')
        self._send(code, {'error': msg})

    def _authed(self):
        t = token()                                              # an emptied token file must never mean 'no password'
        return bool(t) and secrets.compare_digest(self.headers.get('X-Token', ''), t)

    def _parts(self, prefix):
        p = self.path.split('?')[0]
        if not p.startswith(prefix): return None
        parts = p[len(prefix):].split('/')
        return parts

    # ---------------- read ----------------
    def do_GET(self):
        p = self.path.split('?')[0]
        if p in ('/', '/index.html'): return self._send(200, self._page(), 'text/html; charset=utf-8')
        if p == '/manifest.json': return self._send(200, manifest())
        parts = self._parts('/files/')
        if parts and len(parts) == 3 and PKG.match(parts[0]) and VER.match(parts[1]) and NAME.match(parts[2]):
            return self._file(os.path.join(DATA, *parts))
        self._err(404, 'not found')

    do_HEAD = do_GET

    def _file(self, path):
        if not os.path.isfile(path): return self._err(404, 'not found')
        size = os.path.getsize(path); start, end = 0, size - 1
        m = re.match(r'bytes=(\d+)-(\d*)$', (self.headers.get('Range') or '').strip())
        if m:
            start = int(m.group(1)); end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
            if start > end: self.send_response(416); self.send_header('Content-Range', f'bytes */{size}'); self.end_headers(); return
            self.send_response(206); self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        else: self.send_response(200)
        self.send_header('Content-Type', 'application/vnd.android.package-archive')
        self.send_header('Content-Length', str(end - start + 1)); self.send_header('Accept-Ranges', 'bytes'); self.end_headers()
        if self.command == 'HEAD': return
        try:
            with open(path, 'rb') as f:
                f.seek(start); left = end - start + 1
                while left > 0:
                    buf = f.read(min(1 << 20, left))
                    if not buf: break
                    self.wfile.write(buf); left -= len(buf)
        except (ConnectionError, OSError): pass                  # client went away

    def _page(self):
        rows = ''.join(f'<tr><td>{html.escape(p)}</td><td>{m["version"]}</td><td>{len(m["files"])}</td>'
                       f'<td>{sum(x["size"] for x in m["files"]) / 2**20:.0f} MB</td><td>{html.escape(m.get("uploaded_at", ""))}</td>'
                       f'<td>{html.escape(m.get("by", ""))}</td><td><code>{m.get("cert", "")[:16]}…</code></td></tr>' for p, m in manifest().items())
        return ('<!doctype html><meta charset="utf-8"><meta name="robots" content="noindex"><title>SlotRecorder 安裝檔站</title>'
                '<style>body{font-family:"Microsoft JhengHei",sans-serif;margin:2em}td,th{padding:.3em .8em;border-bottom:1px solid #ddd;text-align:left}</style>'
                '<h2>SlotRecorder 內網安裝檔站</h2><p>錄影工具會自動從這裡拿最新的遊戲安裝檔，不用手動下載。</p>'
                '<table><tr><th>App</th><th>版本</th><th>檔案數</th><th>大小</th><th>上傳時間</th><th>來源電腦</th><th>簽章</th></tr>'
                + (rows or '<tr><td colspan=7>（還沒有任何安裝檔）</td></tr>') + '</table>')

    # ---------------- write (token) ----------------
    def do_PUT(self):
        parts = self._parts('/upload/')
        if not (parts and len(parts) == 3 and PKG.match(parts[0]) and VER.match(parts[1]) and NAME.match(parts[2])): return self._err(404, 'bad path')
        if not self._authed(): return self._err(403, 'bad token')
        try: n = int(self.headers.get('Content-Length', ''))
        except ValueError: return self._err(411, 'Content-Length required')
        want = (self.headers.get('X-Sha256') or '').lower()
        if not (0 < n <= MAX_FILE) or not re.fullmatch(r'[0-9a-f]{64}', want): return self._err(400, 'size / X-Sha256 missing')
        inc = os.path.join(DATA, parts[0], f'.incoming_{parts[1]}'); os.makedirs(inc, exist_ok=True)
        dst = os.path.join(inc, parts[2]); part = dst + '.part'; h = hashlib.sha256(); left = n
        try:
            with open(part, 'wb') as f:
                while left > 0:
                    buf = self.rfile.read(min(1 << 20, left))
                    if not buf: break
                    f.write(buf); h.update(buf); left -= len(buf)
        except (ConnectionError, OSError) as e:
            return self._err(500, f'write failed {e!r}')
        if left or h.hexdigest() != want:
            os.remove(part); return self._err(400, 'upload incomplete or sha256 mismatch')
        os.replace(part, dst); self._send(200, {'ok': True, 'name': parts[2], 'size': n})

    def do_POST(self):
        parts = self._parts('/commit/')
        if not (parts and len(parts) == 2 and PKG.match(parts[0]) and VER.match(parts[1])): return self._err(404, 'bad path')
        if not self._authed(): return self._err(403, 'bad token')
        try: body = json.loads(self.rfile.read(min(int(self.headers.get('Content-Length', '0')), 1 << 20)) or b'{}')
        except ValueError: return self._err(400, 'bad json')
        pkg, ver = parts[0], int(parts[1]); inc = os.path.join(DATA, pkg, f'.incoming_{ver}')
        files = body.get('files') or []
        with LOCK:
            prev = latest(pkg)
            if prev and int(prev['version']) >= ver: return self._err(409, f'not newer: hub has {prev["version"]}, got {ver}')
            if not files or not all(isinstance(x, dict) and NAME.match(str(x.get('name', ''))) and isinstance(x.get('size'), int)
                                    and re.fullmatch(r'[0-9a-f]{64}', str(x.get('sha256', ''))) for x in files): return self._err(400, 'bad file list')
            for x in files:
                p = os.path.join(inc, x['name'])
                if not os.path.isfile(p) or os.path.getsize(p) != x['size']: return self._err(400, f'missing / wrong size: {x["name"]}')
                h = hashlib.sha256()
                with open(p, 'rb') as fh:
                    for b in iter(lambda: fh.read(1 << 20), b''): h.update(b)
                if h.hexdigest() != x['sha256']: return self._err(400, f'sha256 mismatch: {x["name"]}')
            certs = {apksig.cert_sha256(os.path.join(inc, x['name'])) for x in files}
            cert = next(iter(certs)) if len(certs) == 1 else None
            if not cert: return self._err(400, f'unreadable or mixed signer certificates: {sorted(map(str, certs))}')
            if prev and prev.get('cert') and prev['cert'] != cert:
                return self._err(409, f'SIGNATURE MISMATCH: refused. previous version {prev["version"]} cert {prev["cert"]}, new {ver} cert {cert}')
            dst = os.path.join(DATA, pkg, str(ver))
            if os.path.isdir(dst): shutil.rmtree(dst)
            os.replace(inc, dst)
            for f in os.listdir(dst):                              # only the declared files are published
                if f not in {x['name'] for x in files}: os.remove(os.path.join(dst, f))
            m = {'package': pkg, 'version': ver, 'cert': cert, 'files': [{k: x[k] for k in ('name', 'size', 'sha256')} for x in sorted(files, key=lambda x: x['name'])],
                 'uploaded_at': time.strftime('%F %T'), 'by': str(body.get('by', ''))[:80]}
            tmp = os.path.join(DATA, pkg, 'latest.json.tmp')
            with open(tmp, 'w', encoding='utf-8') as f: json.dump(m, f, ensure_ascii=False, indent=1)
            os.replace(tmp, os.path.join(DATA, pkg, 'latest.json'))
            prune(pkg)
        log(f'published {pkg} {ver} ({len(files)} apk) from {m["by"] or self.client_address[0]}')
        self._send(200, {'ok': True, 'published': m})

    def log_message(self, fmt, *args):                       # quiet: errors are logged by _err
        pass


if __name__ == '__main__':
    os.makedirs(DATA, exist_ok=True)
    t = token()
    print(f'SlotRecorder APK hub: serving {DATA}\n  -> http://0.0.0.0:{PORT}/   (Ctrl+C to stop)\n'
          f'  upload token (only for the master PC config.json "apk_hub_token"): {TOKEN_FILE}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', PORT), Handler).serve_forever()
