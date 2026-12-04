"""Client of the intranet APK hub (apk_hub/serve_apk.py): pull the newest app installers into apk_cache, and — on the
master PC that has the upload token — publish newer ones there.

    python -m core.hub status            versions: installed (emulator) / apk_cache / hub
    python -m core.hub pull [pkg]        hub -> apk_cache when the hub has a newer version (signature checked)
    python -m core.hub push [pkg]        apk_cache -> hub when the cache is newer (needs apk_hub_token in config.json)

Every pull is checked: SHA-256 of every file, and the signer certificate must equal the one of the apks we already
have in apk_cache (refused + both fingerprints logged otherwise). Never raises: a hub problem must not stop a recording.
"""
import hashlib, http.client, json, os, shutil, socket, time, urllib.parse
from .config import CFG, adv
from . import device as d
from .device import log

_down = {'t': 0.0}                       # hub unreachable recently -> don't wait for the timeout on every call


def url():
    return (adv('apk_hub_url') or '').rstrip('/')


def token():
    return (os.environ.get('SLOTREC_HUB_TOKEN') or adv('apk_hub_token') or '').strip()


def _conn(timeout):
    u = urllib.parse.urlsplit(url())
    cls = http.client.HTTPSConnection if u.scheme == 'https' else http.client.HTTPConnection
    return cls(u.hostname, u.port or (443 if u.scheme == 'https' else 80), timeout=timeout), u.path.rstrip('/')


def manifest(timeout=6, say=log):
    """{package: entry} from the hub, or None (no hub configured / unreachable)"""
    if not url() or time.time() - _down['t'] < 60: return None
    try:
        c, base = _conn(timeout); c.request('GET', base + '/manifest.json'); r = c.getresponse()
        if r.status != 200: raise OSError(f'HTTP {r.status}')
        return json.loads(r.read().decode('utf-8'))
    except Exception as e:                                   # also a URL typed without http:// (TypeError) or a bad reply
        _down['t'] = time.time(); say(f'內網安裝檔站連不上（{url()}）：{e!r}'); return None


def remote_version(pkg, m=None):
    m = manifest() if m is None else m
    try: return int((m or {})[pkg]['version'])
    except (KeyError, TypeError, ValueError): return None


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest()


def pull(pkg, say=log, m=None):
    """hub -> apk_cache when the hub has a NEWER version than the cache. -> True when the cache was updated."""
    m = manifest(say=say) if m is None else m
    e = (m or {}).get(pkg); v = remote_version(pkg, m)
    if not e or not v or v <= (d.cached_version(pkg) or 0): return False
    lock = os.path.join(d.APK_CACHE, f'.hubpull_{pkg}.lock'); os.makedirs(d.APK_CACHE, exist_ok=True); t0 = time.time()
    while True:                                              # group run: one process downloads, the others wait for it
        try: fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY); break
        except FileExistsError:
            if time.time() - os.path.getmtime(lock) > 900: os.remove(lock); continue     # stale (crashed downloader)
            if time.time() - t0 > 900: say('  等別台下載逾時'); return False
            d.check_stop(); time.sleep(5)
    try:
        if v <= (d.cached_version(pkg) or 0): return True      # the other process already brought it in
        return _pull(pkg, e, v, say)
    finally:
        os.close(fd)
        try: os.remove(lock)
        except OSError: pass


def _pull(pkg, e, v, say):
    from . import apksig
    cv = d.cached_version(pkg) or 0
    say(f'內網安裝檔站有較新的 {pkg}（{v} > 快取 {cv}）-> 下載')
    tmp = os.path.join(d.APK_CACHE, f'{pkg}.hub{os.getpid()}'); shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    try:
        for f in e['files']:
            name = os.path.basename(f['name']); dst = os.path.join(tmp, name)
            c, base = _conn(120)
            c.request('GET', f"{base}/files/{pkg}/{v}/{urllib.parse.quote(name)}"); r = c.getresponse()
            if r.status != 200: say(f'  下載 {name} 失敗：HTTP {r.status}'); return False
            h = hashlib.sha256()
            with open(dst, 'wb') as fh:
                for b in iter(lambda: r.read(1 << 20), b''): fh.write(b); h.update(b)
            if os.path.getsize(dst) != f['size'] or h.hexdigest() != f['sha256']:
                say(f'  {name} 下載不完整或檢查碼不符 -> 放棄'); return False
        new = sorted(os.path.join(tmp, x) for x in os.listdir(tmp) if x.endswith('.apk'))
        ref = d.cache_apks(pkg)
        if ref:
            ok, nc, rc = apksig.same_signer(new, ref)
            if not ok:
                say(f'✘ 拒絕安裝：內網的 {pkg} {v} 簽章跟快取裡的舊版不同（可能被換過）')
                say(f'  新版憑證 SHA-256 {nc}'); say(f'  舊版憑證 SHA-256 {rc}'); return False
        else:                                               # nothing to compare with yet: trust the hub's own continuity check
            certs = {apksig.cert_sha256(x) for x in new}
            if certs != {e.get('cert')}:
                say(f'✘ 拒絕安裝：{pkg} {v} 的簽章讀不到或和站上紀錄不同 {sorted(map(str, certs))} vs {e.get("cert")}'); return False
            say(f'  快取沒有舊版可比對簽章 -> 以內網站紀錄的憑證為準 {e.get("cert")}')
        with open(os.path.join(tmp, 'version.txt'), 'w') as fh: fh.write(str(v))
        ok = d.swap_into_cache(pkg, tmp, v, say)
        say(f'內網 -> apk_cache {pkg} {v}: ' + ('ok' if ok else 'FAILED')); return ok
    except Exception as ex:
        say(f'  從內網下載 {pkg} 失敗：{ex!r}'); _down['t'] = time.time(); return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def push(pkg, say=log, m=None):
    """apk_cache -> hub when the cache is NEWER than the hub (master PC only: needs apk_hub_token). -> True if published."""
    tok = token()
    if not tok or not url(): return False
    cv = d.cached_version(pkg); apks = d.cache_apks(pkg)
    if not cv or not apks: return False
    from .pack import _play_protected
    if _play_protected(os.path.dirname(apks[0])): return False   # Play-protected (anti-sideload): useless on other PCs
    m = manifest(say=say) if m is None else m
    if m is None: return False
    hv = remote_version(pkg, m) or 0
    if hv >= cv: return False
    refused = os.path.join(d.APK_CACHE, f'.hub_refused_{pkg}')
    try:
        if open(refused).read().strip() == str(cv): return False   # the hub refused exactly this version before
    except OSError: pass
    say(f'上傳 {pkg} {cv} 到內網安裝檔站（站上 {hv or "沒有"}）')
    files = []
    try:
        for a in apks:
            name = os.path.basename(a); size = os.path.getsize(a); sha = _sha(a)
            c, base = _conn(300)
            c.putrequest('PUT', f'{base}/upload/{pkg}/{cv}/{urllib.parse.quote(name)}')
            for k, v in (('Content-Length', str(size)), ('X-Token', tok), ('X-Sha256', sha), ('Content-Type', 'application/octet-stream')):
                c.putheader(k, v)
            c.endheaders()
            with open(a, 'rb') as fh:
                for b in iter(lambda: fh.read(1 << 20), b''): c.send(b)
            r = c.getresponse(); body = r.read().decode('utf-8', 'replace')
            if r.status != 200: say(f'  上傳 {name} 失敗：HTTP {r.status} {body[:200]}'); return False
            files.append({'name': name, 'size': size, 'sha256': sha})
        c, base = _conn(120)
        body = json.dumps({'files': files, 'by': socket.gethostname()}).encode()
        c.request('POST', f'{base}/commit/{pkg}/{cv}', body=body, headers={'X-Token': tok, 'Content-Type': 'application/json'})
        r = c.getresponse(); txt = r.read().decode('utf-8', 'replace')
        if r.status != 200:
            say(f'  發布失敗：HTTP {r.status} {txt[:300]}')
            if r.status == 409:                                  # signature mismatch / not newer: don't retry this version
                with open(refused, 'w') as fh: fh.write(str(cv))
            return False
        say(f'內網安裝檔站已更新 {pkg} -> {cv}'); return True
    except Exception as ex:
        say(f'  上傳 {pkg} 失敗：{ex!r}'); return False


def sync(pkg, say=log):
    """job start: bring apk_cache and the hub in line (pull if the hub is newer, push if the cache is newer). Never raises."""
    try:
        m = manifest(say=say)
        if m is None: return
        if not pull(pkg, say, m): push(pkg, say, m)
    except Exception as e: say('hub sync skipped', repr(e))


def cached_pkgs():
    if not os.path.isdir(d.APK_CACHE): return []
    import re
    return sorted(p for p in os.listdir(d.APK_CACHE) if '.' in p and not re.search(r'\.(tmp|old|hub)\d+$', p) and d.apk_cached(p))


if __name__ == '__main__':
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    pkgs = sys.argv[2:] or None
    m = manifest()
    if cmd == 'status':
        print(f'hub {url() or "(off)"}: ' + ('reachable' if m is not None else 'NOT reachable') + (' | upload token set' if token() else ''))
        for p in sorted(set(cached_pkgs()) | set(m or {})):
            print(f'  {p:42s} cache {d.cached_version(p) or "-":>12}  hub {remote_version(p, m) or "-":>12}')
    elif cmd in ('pull', 'push'):
        for p in pkgs or sorted(set(cached_pkgs()) | set(m or {})):
            print(p, (pull if cmd == 'pull' else push)(p, print, m))
