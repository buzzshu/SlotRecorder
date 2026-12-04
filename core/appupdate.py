"""The app demands a newer version (forced-update screen) -> find one, install it, verify it, or stop cleanly.

Sources, first that works wins:
  1. another emulator on this PC that already has a newer version (batch.refresh_cache -> apk_cache)
  2. the intranet APK hub (core/hub.py; filled by the master PC whose emulator Play auto-updates)
  3. the Play Store on an emulator signed in to Google: open the app's page, tap 更新 / Update, wait for it
Success = installed versionCode is higher than before (the recorder then re-enters the game; if the game still shows
the update screen the batch stops with rc 3). The new version is then cached (apk_cache) and, on the master PC with
apk_hub_token, published to the hub, so every other emulator / PC upgrades itself via ensure_app.

Failure -> logs/update_required_<package>.json (why, what was tried, what to do). While that flag stands and nothing
newer appeared, every new job for that app stops at once with rc 3 instead of retrying for 15 minutes each time.
Never fills in account passwords and never accepts terms of service on anyone's behalf.

    python -m core.appupdate --app lightning_link [--emu 0]     run the flow now (manual test)
"""
import json, os, time
from . import device as d
from .config import ROOT, adv
from .device import log

LOG_DIR = os.path.join(ROOT, 'logs')
PLAY_CURRENT = ('開始玩', '開啟', 'Play', 'Open', 'PLAY', 'OPEN')
PLAY_SIGNIN = ('登入', 'Sign in', 'SIGN IN')                     # exact button labels
PLAY_SIGNIN_TEXT = ('請登入', '需要驗證', '登入後即可', 'Authentication is required', 'sign in to', 'Sign in to')   # parts of a message


def flag_path(pkg):
    return os.path.join(LOG_DIR, f'update_required_{pkg}.json')


def flag(pkg):
    try:
        with open(flag_path(pkg), encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError): return None


def clear_flag(pkg):
    try: os.remove(flag_path(pkg))
    except OSError: pass


def set_flag(app, before, why, tried, advice):
    os.makedirs(LOG_DIR, exist_ok=True)
    j = {'package': app.p['package'], 'app': app.id, 'name': app.p['name'], 'installed': before,
         'cached': d.cached_version(app.p['package']), 'why': why, 'tried': tried, 'advice': advice,
         'emulator': d.IDX, 'time': time.strftime('%F %T')}
    tmp = flag_path(app.p['package']) + f'.tmp{os.getpid()}'
    for k in range(5):                                        # the GUI / another job may hold the file for a moment
        try:
            with open(tmp, 'w', encoding='utf-8') as f: json.dump(j, f, ensure_ascii=False, indent=1)
            os.replace(tmp, flag_path(app.p['package'])); return
        except OSError as e:
            if k == 4: log('could not write the update flag', repr(e))
            time.sleep(1)


def busy_emulators():
    """indexes of emulators another running job is recording on (logs/job_*.json: pid alive, not finished)"""
    import glob
    out = set()
    for f in glob.glob(os.path.join(LOG_DIR, 'job_*.json')):
        try:
            with open(f, encoding='utf-8') as fh: j = json.load(fh)
            if j.get('pid') != os.getpid() and not j.get('finished') and d.pid_alive(j.get('pid')): out.add(int(j.get('emulator')))
        except (OSError, ValueError, TypeError): pass
    return out


def blocked(app, say=log):
    """True while an earlier job found 'needs an update, none available' and nothing newer has appeared since
    (installed and cached versions both still <= what was installed then). Something newer -> flag cleared."""
    pkg = app.p['package']; f = flag(pkg)
    if not f: return False
    have = max(d.app_version(pkg) or 0, d.cached_version(pkg) or 0)
    if have > (f.get('installed') or 0):
        say(f'{app.p["name"]}：之前判定需要更新，現在已有較新版本 {have} -> 解除暫停'); clear_flag(pkg); return False
    return True


def play_update(app, before, say=log):
    """update via the Play Store on an emulator signed in to Google. -> serial that now has a newer version, or None"""
    from .config import serial_for
    pkg = app.p['package']; notes = []
    busy = busy_emulators()                                   # never drive the store on an emulator another job is recording on
    cands = [d.SER] + [serial_for(i) for i, _, run in d.instances() if run and serial_for(i) != d.SER and i not in busy]
    for s in cands:
        if not d.installed(pkg, serial=s): notes.append(f'{s} 沒裝這個 app'); continue
        if not d.google_account(serial=s): notes.append(f'{s} 沒登入 Google'); continue
        v0 = d.app_version(pkg, serial=s) or 0
        say(f'Play 商店：在 {s} 開 {pkg} 的頁面找「更新」（目前 {v0}）')
        d.adb('shell', 'am', 'start', '-a', 'android.intent.action.VIEW', '-d', f'market://details?id={pkg}', '-p', 'com.android.vending', serial=s)
        tapped = False; t0 = time.time()
        while time.time() - t0 < 60:
            time.sleep(4); d.check_stop()
            nodes = d.ui_nodes(serial=s)
            up = next((c for t, cd, c in nodes if (t or cd).strip() in d.PLAY_UPDATE_LABELS), None)
            if up:
                d.adb('shell', 'input', 'tap', str(up[0]), str(up[1]), serial=s); tapped = True; say('  已按「更新」，等待下載安裝'); break
            labels = {(t or cd).strip() for t, cd, _ in nodes}
            if labels & set(PLAY_SIGNIN) or any(x in l for l in labels for x in PLAY_SIGNIN_TEXT) or 'Unauthenticated' in d.focus(s):
                notes.append(f'{s} 的 Play 商店沒登入或帳號需要重新驗證'); break
            if labels & set(PLAY_CURRENT):
                notes.append(f'{s} 的 Play 商店顯示已是最新（{v0}）'); break
        else:
            if not tapped: notes.append(f'{s} 的 Play 商店頁面 60 秒內沒出現「更新」或「開始玩」')
        if tapped:
            t1 = time.time()
            while time.time() - t1 < 900:                         # download + install of ~300 MB
                time.sleep(10); d.check_stop()
                v = d.app_version(pkg, serial=s) or 0
                if v > v0:
                    say(f'  Play 商店更新完成：{v0} -> {v}'); d.adb('shell', 'input', 'keyevent', '3', serial=s); return s, notes
                if int(time.time() - t1) % 60 < 10: say(f'  Play 下載安裝中…（{int(time.time() - t1)}s）')
            notes.append(f'{s} 按了更新但 15 分鐘內沒裝好')
        d.adb('shell', 'input', 'keyevent', '3', serial=s)          # leave the store
    return None, notes


def run_update(app, say=log, why=''):
    """-> (ok, message). ok = the app on this emulator now has a higher versionCode than before."""
    from .batch import refresh_cache
    from . import hub
    pkg = app.p['package']; name = app.p['name']
    before = 0
    for _ in range(3):                                        # one adb hiccup must not read as 'not installed' (0 -> anything = 'updated')
        before = d.app_version(pkg) or 0
        if before: break
        time.sleep(3)
    if not before:
        say(f'UPDATE FLOW {name}: 讀不到已安裝版本（app 沒裝或 adb 沒回應）-> 不判定，交給下次開錄的安裝流程')
        return False, f'{name} 沒安裝或讀不到版本'
    say(f'UPDATE FLOW {name}: 已安裝 {before}，快取 {d.cached_version(pkg) or "-"}；原因：{why or "?"}')
    tried = []

    def installed_newer(src):
        cv = d.cached_version(pkg) or 0
        if cv > before:
            if not d.install_cached(pkg, d.SER, say): tried.append(f'{src}：有新版 {cv} 但安裝失敗（簽章不符或空間不足）'); return False
        after = d.app_version(pkg) or 0
        if after > before:
            say(f'UPDATE OK via {src}: {before} -> {after}'); return True
        if cv > before: tried.append(f'{src}：裝完版本沒有變大（{after}）')
        return False

    ok = False
    try:
        refresh_cache(app, say)                                       # 1. any emulator here that is already newer
        ok = installed_newer('其他模擬器')
        if not ok: tried.append('本機其他模擬器：沒有更新的版本')
        if not ok and hub.url():                                      # 2. intranet hub (its own try: a hub problem must not skip Play)
            try:
                m = hub.manifest(say=say)
                if m is None: tried.append(f'內網安裝檔站（{hub.url()}）：連不上')
                else:
                    hv = hub.remote_version(pkg, m) or 0
                    pulled = hub.pull(pkg, say, m)
                    ok = installed_newer('內網安裝檔站')
                    if not ok:
                        tried.append(f'內網安裝檔站：有 {hv} 但下載或簽章檢查沒過（看上面的 log）' if hv > before and not pulled
                                     else f'內網安裝檔站：最新是 {hv or "（沒有這個 app）"}，沒有比已安裝的新')
            except d.StopRequested: raise
            except Exception as e: tried.append(f'內網安裝檔站出錯：{e!r}')
        if not ok and adv('play_update'):                             # 3. Play Store on a signed-in emulator
            s, notes = play_update(app, before, say)
            if s:
                d.cache_apk(pkg, s, say, force=True)
                ok = installed_newer('Play 商店')
            if not ok: tried.append('Play 商店：' + ('；'.join(notes) or '沒有任何模擬器登入 Google'))
    except d.StopRequested: raise
    except Exception as e:
        tried.append(f'更新流程出錯：{e!r}'); say('update flow error', repr(e))

    if ok:
        clear_flag(pkg)
        try: hub.push(pkg, say)                                      # master PC: share the new version with every PC
        except Exception as e: say('hub push skipped', repr(e))
        app.restart(wait=60)
        return True, f'{name} 已更新到 {d.app_version(pkg)}'

    advice = (f'請擇一：(1) 在主更新台（已登入 Google Play 的模擬器）更新 {name}，它會自動上傳到內網安裝檔站；'
              f'(2) 在這台的任一模擬器登入 Google，從 Play 商店更新 {name}（帳密請自己輸入，工具不會代填）；'
              f'(3) 從已更新的電腦複製 apk_cache\\{pkg}\\ 過來。做完重新開始錄影即可。')
    set_flag(app, before, why, tried, advice)
    say(f'✘ UPDATE FAILED {name}：需要更新但找不到可用的新版 -> 暫停這款，不再自動重試')
    for t in tried: say('   - ' + t)
    say('   建議：' + advice)
    return False, advice


def status(app):
    """versions for the GUI: installed on the current emulator / apk_cache / hub (None = unknown) + the stop flag"""
    from . import hub
    pkg = app.p['package']
    return {'installed': d.app_version(pkg) if d.connect() else None, 'cached': d.cached_version(pkg),
            'hub': hub.remote_version(pkg), 'flag': flag(pkg)}


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument('--app', required=True); ap.add_argument('--emu', type=int)
    a = ap.parse_args()
    if a.emu is not None: d.use(a.emu)
    from .app import App
    print(run_update(App(a.app), why='manual'))
