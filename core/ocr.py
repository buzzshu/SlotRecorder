"""OCR fallback: find a *safe* dismiss/continue button by its text. Never taps purchase / ad / exit buttons.
Backend: rapidocr-onnxruntime (light, CPU). Falls back to easyocr if that is what is installed."""
import re

SAFE = ['TAP TO CONTINUE', 'SKIP ALL', 'CONTINUE', 'FINISH', 'CLAIM ALL', 'CLAIM', 'COLLECT ALL', 'GREAT', 'OK', 'OKAY', 'GOT IT',
        'DONE', 'NEXT', 'MAYBE LATER', 'LATER', 'NO THANKS', 'NOT NOW', 'CLOSE', 'SKIP', 'COOL', 'AWESOME',
        "LET'S GO", 'LETS GO', 'GO GO GO', 'END TUTORIAL', 'SKIP TUTORIAL', 'START', 'COLLECT', 'UPGRADE',
        # Chinese apps (包你發...). 綁定 / 前往 / 購買 are never in this list
        '領取', '收下', '確定', '確認', '我知道了', '知道了', '繼續', '下一步', '跳過導引', '跳過', '開始', '關閉',
        '稍後再說', '下次再說', '以後再說', '取消', '否']   # priority order: earlier wins
REFUSE = {'NO THANKS', 'MAYBE LATER', 'NOT NOW', 'LATER', 'CLOSE', 'END TUTORIAL', 'SKIP TUTORIAL',
          '關閉', '取消', '稍後再說', '下次再說', '以後再說', '否'}   # only these on a page that shows DANGER text
# "tap anywhere to continue" texts: matched when the read text STARTS with one of these (the text itself is tapped)
ALIAS = {'確': '確認'}                     # OCR sometimes keeps only the first character of a 2-character button
PREFIX = ['點擊任一地方', '點擊任一處', '點擊任意處', '點擊畫面', '點擊螢幕', '輕觸任一處']
# OCR models mostly output simplified characters -> compare in traditional
_TRAD = str.maketrans('领确认关闭继续过开说后购买储绑级务费时间击处画点戏游体验厅码发现进选择机规览页钮区运闯圣宝动场赢万礼欢导计帐号订单值请输领银际奖励册离黄国娱稳传帮电楼退删隐条网连线',
                      '領確認關閉繼續過開說後購買儲綁級務費時間擊處畫點戲遊體驗廳碼發現進選擇機規覽頁鈕區運闖聖寶動場贏萬禮歡導計帳號訂單值請輸領銀際獎勵冊離黃國娛穩傳幫電樓退刪隱條網連線')
# "$4.99" / "$5" = price -> danger;  "$500,000M" jackpot meter and "UNLOCK AT LEVEL 30" banner are not (88F shows them in every slot)
DANGER = re.compile(r'\$\s?\d{1,4}(?:[.,]\d\d)?\b(?![.,]?\d|[KMBT])|\$\s*$|USD|BUY|UNLOCK(?!\s*AT\s*(?:LEVEL|LVL))|PURCHASE|SHOP|WATCH|PAY|PRICE|SUBSCRIBE|TRIAL|OFFER|VIP|INSTALL|QUIT|EXIT|'
                    r'LOG ?OUT|SIGN ?OUT|DELETE|\d+[.,]\d\d\b|\bS\d|'
                    r'購買|儲值|付款|首儲|NT\$|TWD|\d\s*元|升級VIP|升級金卡|特惠|限購|加值|充值|綁定|登出|刪除|退出遊|離開遊|要離開|'
                    r'離開|退出|結束遊戲|支付|付費|商城|禮包|月卡|首充|台幣|註銷|NT\s*[S$5]?\s*\d')
# forced-update screens ("UPDATE TO PLAY / Please update now to play! [OK]"): tapping OK only opens the Play Store,
# which cannot update a sideloaded / signed-out emulator -> recognise it and run the update flow instead (app.py).
# Only phrases that mean "this version can no longer play"; profile 'update_keywords' adds per-game ones.
UPDATE = re.compile(r'UPDATE\s*TO\s*PLAY|UPDATE\s*NOW|PLEASE\s*UPDATE(?!\s*(?:YOUR|THE)?\s*(?:PROFILE|INFO|EMAIL|NAME|DETAIL|PAYMENT|ADDRESS))|'
                    r'UPDATE\s*REQUIRED|REQUIRED\s*UPDATE|NEW\s*VERSION\s*(?:IS\s*)?AVAILABLE|'
                    r'VERSION\s*(?:IS\s*)?(?:OUT\s*OF\s*DATE|OUTDATED|NO\s*LONGER\s*SUPPORTED)|'
                    r'請(?:先)?更新(?:至|到|為)?(?:最新|新版|版本|APP|遊戲|後)|版本過舊|版本過低|強制更新|更新(?:至最新版本)?後(?:才能|再)')
# an update screen that also offers 'later' is OPTIONAL: dismiss it normally (tap LATER), it does not stop the game
UPDATE_OPTIONAL = {'LATER', 'MAYBE LATER', 'NOT NOW', 'NO THANKS', 'SKIP', '稍後再說', '下次再說', '以後再說', '取消', '跳過'}
_UPDATE_EXTRA = []
def set_update_words(words):
    """extra forced-update phrases from an app profile (update_keywords); matched case-insensitively as plain text"""
    global _UPDATE_EXTRA
    _UPDATE_EXTRA = [w.upper() for w in words if w]

def update_text(im):
    """-> the text that says 'this version must be updated' on this screen, or None (uses the cached OCR read)"""
    import unicodedata
    res = [(t, p) for _, t, p in _read_safe(im) if p > 0.4]
    hit = None
    for t, _ in res:
        u = unicodedata.normalize('NFKC', t).upper().translate(_TRAD)
        if UPDATE.search(u) or any(w in u for w in _UPDATE_EXTRA): hit = t; break
    if hit and any(_label(t) in UPDATE_OPTIONAL for t, _ in res): return None     # optional update: has a 'later' button
    return hit
CONFIRM = {'確定', '確認'}
NEGATIVE = {'否', '取消', '關閉', '稍後再說', '下次再說', '以後再說'}   # a Chinese dialog offering both -> always the negative one
_BASE = list(SAFE)
_SAFE_KEY = {s.replace(' ', '').replace("'", ''): s for s in SAFE}
_PREFIX_KEY = {p: p for p in PREFIX}
def set_extra(words):
    """extra safe button words from an app profile (ocr_safe_extra), lowest priority"""
    global SAFE, _SAFE_KEY
    SAFE = _BASE + [w.upper() for w in words if w.upper() not in _BASE]
    _SAFE_KEY = {_key(s): s for s in SAFE}

_engine = None
_broken = False
def _read(im):
    """-> list of (box[4 points], text, confidence)"""
    global _engine
    if _engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            r = RapidOCR(); _engine = ('rapid', r)
        except ImportError:
            import easyocr
            _engine = ('easy', easyocr.Reader(['en'], gpu=True, verbose=False))
    kind, eng = _engine
    if kind == 'rapid':
        res, _ = eng(im)
        return [(b, t, float(p)) for b, t, p in (res or [])]
    return [(b, t, float(p)) for b, t, p in eng.readtext(im)]

_last = (None, None)                     # (key of the last image read, its result): the update check + button search share one read
def _read_safe(im):
    global _broken, _last
    if _broken: return []
    try:
        import hashlib
        key = (im.shape, hashlib.md5(im.tobytes()).digest())
        if _last[0] == key: return _last[1]
        res = _read(im); _last = (key, res); return res
    except Exception as e:
        _broken = True
        try: print('OCR unavailable:', repr(e), flush=True)
        except OSError: pass
        return []

def available():
    try: _read(__import__('numpy').zeros((32, 32, 3), 'uint8')); return True
    except Exception: return False

def _key(t): return re.sub(r'[^A-Z\u4e00-\u9fff]', '', t.upper().translate(_TRAD))   # letters + Chinese characters

def _label(t):
    k = _key(t)
    if k in _SAFE_KEY: return _SAFE_KEY[k]
    if k in ALIAS: return ALIAS[k]
    return next((p for p in PREFIX if k.startswith(p) and len(k) <= len(p) + 12), None)

def _pick(res, exclude=(), ignore=()):
    """choose the best safe button among OCR results (coords in the image that was read).
    exclude: labels already tapped without effect (e.g. a button behind a dialog) -> try the next one
    ignore: [x0, y0, x1, y1] boxes whose text is not read at all (balance with decimals, VIP badge, news ticker...)"""
    def centre(b): return (int(sum(q[0] for q in b) / 4), int(sum(q[1] for q in b) / 4))
    res = [(b, t, p) for b, t, p in res if p > 0.4
           and not any(x0 <= centre(b)[0] <= x1 and y0 <= centre(b)[1] <= y1 for x0, y0, x1, y1 in ignore)]
    import unicodedata
    danger = [centre(b) for b, t, _ in res if DANGER.search(unicodedata.normalize('NFKC', t).upper().translate(_TRAD))]
    cands = []
    for b, t, p in res:
        if re.search(r'\d', t): continue                  # misread prices ("COLLECT 4.99") never qualify
        label = _label(t)
        if not label or label in exclude: continue
        if danger and label not in REFUSE: continue       # purchase / ad / exit page: only explicit "no" buttons
        c = centre(b)
        if any(abs(c[0] - dx) < 120 and abs(c[1] - dy) < 50 for dx, dy in danger): continue   # text sits on a paid button
        cands.append((SAFE.index(label) if label in SAFE else len(SAFE), c, label))
    if not cands: return None, None, bool(danger)
    labels = {l for _, _, l in cands}
    if labels & CONFIRM and labels & NEGATIVE:               # 確定 / 否: never confirm when we could decline
        cands = [x for x in cands if x[2] not in CONFIRM]
    _, c, label = min(cands)
    return c, label, bool(danger)

SIGNIN = re.compile(r'SIGN\s*IN|LOG\s*IN|FACEBOOK|GOOGLE|GUEST|登入')

def _blind_pattern():
    """DANGER tuned for blind (grid) taps, where a false alarm costs a whole pick / feature sweep (2026-12-12 review):
    - bare UNLOCK dropped: Hold & Spin shows 'N MORE OR ... TO UNLOCK' over the reels. A paid unlock shows a price:
      'UNLOCK $66.00' (OCR: 'UNLOCK$66.0O') is still caught - by UNLOCK + price, and by the price once blind_tap_unsafe
      turns a letter O after a digit back into 0.
    - a price without '$' only as a SHORT number with a decimal POINT ('4.99'): a meter whose last digit OCR dropped
      ('2,533,928,974,05', TOTAL BET '10,000' read as '10,00') is not one. Extra shapes the original misses or that the
      narrowing would drop: '$1,299.99', '1,490.00', '€4,99', '4,99 €', '¥150'. Not caught: a bare '4,99' (no currency).
    - 'S' misread for '$' only in a price shape: 'S4.99' / 'S5' yes, the season date 'S23NOV-7DEC' no."""
    s = DANGER.pattern
    extra = (r'\$\s?\d{1,3}(?:,\d{3})+\.\d\d\b(?![.,]?\d)|'                 # '$1,299.99' '$12,345.00' (not '$500,000,000' meters)
             r'(?<![\d.,])\d{1,3}(?:,\d{3})+\.\d\d\b(?![.,]?\d)|'               # '1,490.00'
             r'[€£¥￥]\s?\d|\d\s?[€£]|(?<![\d.,])\d{1,4},\d\d\s?[€£]|')                 # '€4,99' '4,99 €' '¥150'
    for old, new in ((r'UNLOCK(?!\s*AT\s*(?:LEVEL|LVL))|', ''),
                     (r'\d+[.,]\d\d\b', r'(?<![\d.,])\d{1,4}\.\d\d\b(?![.,]?\d)'),
                     (r'\bS\d', r'\bS\d{1,4}(?:[.,]\d\d)?\b(?![.,]?\d|[KMBT])|UNLOCK\W*[$S]\s?\d')):
        if old not in s: raise RuntimeError(f'ocr.DANGER changed: update _blind_pattern ({old!r} not found)')
        s = s.replace(old, new, 1)
    return re.compile(extra + s)
BLIND_DANGER = _blind_pattern()

def blind_tap_unsafe(im, top=0.18):
    """-> why blind (grid) taps are NOT safe on this screen: a price / BUY / ad / sign-in text, or OCR unavailable;
    None = safe. Text above `top` (top bar: BUY / SALE / VIP badge, balance, timers) is not read: the grid only taps
    y >= 0.28. The bottom IS read: offer pages carry 'Purchases subject to ... Purchases optional' there (gem-priced
    'CLAIM & RESPIN' buttons have no price text of their own). Portrait screens with little readable text are also read
    rotated 90 deg both ways (a landscape popup shown sideways covers the game and reads as nothing) - rotated text is checked everywhere.
    2026-12-12: a stuck-screen sweep tapped a quest offer's "$160.00 BUY NOW" -> Google Play payment sheet opened."""
    import unicodedata, cv2
    def bad(t):
        u = unicodedata.normalize('NFKC', t).upper().translate(_TRAD)
        n = re.sub(r'(?<=[\d.,])[OQD]+', lambda m: '0' * len(m[0]), u)   # '$66.0O' / '$160.OO' -> '$66.00' / '$160.00'
        return BLIND_DANGER.search(u) or BLIND_DANGER.search(n) or SIGNIN.search(u)
    def cy(b): return sum(q[1] for q in b) / 4
    H, W = im.shape[:2]
    res = [(b, t) for b, t, p in _read_safe(im) if p > 0.4]
    if _broken: return 'OCR unavailable'
    for b, t in res:
        if cy(b) >= top * H and bad(t): return t
    if H > W and len(res) < 4:                     # a game screen always shows several texts (TOTAL BET, jackpots...)
        for rot in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
            for _, t, p in _read_safe(cv2.rotate(im, rot)):
                if p > 0.4 and bad(t): return t
            if _broken: return 'OCR unavailable'
    return None

LAST_DANGER = False
def safe_button(im, exclude=(), ignore=()):
    """-> ((x, y), label) of the best safe button, or (None, None).
    Portrait screens are also read rotated 90 deg both ways: some games show landscape popups on a portrait screen."""
    global LAST_DANGER
    if ignore:                                               # blank the ignored parts: also hidden from the rotated reads
        im = im.copy()
        for x0, y0, x1, y1 in ignore: im[max(0, y0):y1, max(0, x0):x1] = 0
    c, label, danger = _pick(_read_safe(im), exclude); LAST_DANGER = bool(danger and not c)
    if c or danger or im.shape[0] <= im.shape[1]: return c, label
    import cv2
    H, W = im.shape[:2]
    for rot in (cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
        c, label, danger = _pick(_read_safe(cv2.rotate(im, rot)), exclude)
        if danger: LAST_DANGER = not c
        if danger and not c: return None, None
        if c:
            x, y = c        # map back to the original (portrait) coordinates
            return ((y, H - 1 - x) if rot == cv2.ROTATE_90_CLOCKWISE else (W - 1 - y, x)), label
    return None, None

# ---------------- numbers (balance / bet / win meters) ----------------
_SUFFIX = {'K': 10**3, 'M': 10**6, 'B': 10**9, 'T': 10**12}
_FIX = str.maketrans({'O': '0', 'o': '0', 'D': '0', 'Q': '0', 'I': '1', 'l': '1', '|': '1', 'S': '5', 's': '5', 'B': '8', 'Z': '2'})

def parse_number(t):
    """'90,414,000,000' -> 90414000000 ; '1.25M' -> 1250000 ; garbage -> None.
    Thousands separators are checked (groups of 3) so a dropped / extra digit is rejected instead of misread."""
    t = re.sub(r'^[^0-9OoIlSZDQ]+|[^0-9OoIlSZDQKMBT]+$', '', t.strip().replace(' ', '').replace('$', ''))   # stray arrows / icons at the ends
    m = re.fullmatch(r'([0-9OoIl|SsZDQ.,]+?)([KMBT])?', t)
    if not m: return None
    real = sum(ch.isdigit() for ch in m.group(1)); fixed = sum(ch.isalpha() or ch == '|' for ch in m.group(1))
    if real == 0 or fixed * 3 > real: return None           # mostly letters -> not a number ('Coarwa' -> 0 is wrong)
    body, suf = m.group(1).translate(_FIX), m.group(2)
    if suf:
        try: return int(round(float(body.replace(',', '')) * _SUFFIX[suf]))
        except ValueError: return None
    body = body.replace('.', ',')                      # OCR often turns ',' into '.'; meters show whole coins
    parts = body.split(',')
    if not parts[0] or not parts[0].isdigit() or len(parts[0]) > 3 and len(parts) > 1: return None
    if any(len(p) != 3 or not p.isdigit() for p in parts[1:]): return None
    return int(''.join(parts))

def read_number(crop, min_conf=0.6):
    """read one meter (crop = BGR or gray box around the digits only) -> int or None. ~10 ms (recognition only)"""
    global _engine
    if _broken or crop is None or crop.size == 0: return None
    try:
        if _engine is None: _read_safe(__import__('numpy').zeros((32, 32, 3), 'uint8'))
        if _engine is None or _engine[0] != 'rapid': return None
        if crop.ndim == 2:
            import cv2; crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
        res, _ = _engine[1](crop, use_det=False, use_cls=False, use_rec=True)
    except Exception: return None
    if not res: return None
    t, p = res[0][0], float(res[0][1])
    return parse_number(t) if p >= min_conf else None

def read_box(im, box, min_conf=0.6):
    """box = [x0, y0, x1, y1] in screen coordinates (portrait game layout)"""
    if box is None or im is None: return None
    x0, y0, x1, y1 = box
    if im.shape[0] < y1 or im.shape[1] < x1: return None
    return read_number(im[y0:y1, x0:x1], min_conf)

if __name__ == '__main__':
    import sys, cv2
    for f in sys.argv[1:]: print(f, safe_button(cv2.imread(f)))
