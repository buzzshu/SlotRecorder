"""Gate for BLIND taps (grid sweeps that skip animations / resolve pick bonuses without knowing what is under them).

2026-12-12 incident: a stuck-screen sweep tapped by a stale frame hit a quest offer's "$160.00 BUY NOW" and a Google
Play payment sheet opened. Blind taps are now allowed only while a FRESH judgment says the screen is safe:
  - the game's own activity is in front (not Play / an ad / another app), and
  - OCR finds no price / BUY / ad / sign-in text below the top bar (ocr.blind_tap_unsafe).
A judgment is trusted for `ttl` seconds counted from the moment its frame was GRABBED (a screencap here takes
0.3-1.7 s and OCR ~0.6 s, so per-tap checks are not affordable); the focus is re-checked every `focus_every` taps
(~0.1 s each) so taps stop right after something opens on top. After an unsafe verdict nothing is tapped and the screen
is not re-judged for `backoff` seconds (once=True: never again -> abort the burst). Any error while judging = unsafe.
"""
import time
from . import device as d
from . import ocr


class BlindGate:
    def __init__(self, activity, ttl=1.5, backoff=2.0, focus_every=3, once=False, log=None):
        self.activity = activity; self.ttl = ttl; self.backoff = backoff; self.focus_every = focus_every
        self.once = once; self.log = log or d.log
        self.ok = False; self.t = None; self.why = 'not judged'; self.w = self.h = 0
        self.unsafe_since = None                       # when the current unsafe stretch began (None while safe / unjudged)
        self.n = 0; self.blocked = 0; self._last_why = None

    def _set(self, ok, why, t):
        self.ok, self.why, self.t = ok, why, t
        if not ok:
            self.blocked += 1
            if self.unsafe_since is None: self.unsafe_since = t
            if why != self._last_why: self.log(f'blind taps paused: {why}')
        else:
            if self._last_why is not None: self.log('blind taps resumed')
            self.unsafe_since = None
        self._last_why = None if ok else why
        return ok

    def _foreign(self):
        f = d.focus()
        return None if f.endswith(self.activity) else f'another app in front ({f or "focus unknown"})'

    def judge(self, im=None, t_frame=None):
        """judge the screen now -> True if blind taps are safe. im = a frame grabbed at t_frame (else grab one now).
        Pass a frame only if it is seconds-fresh: the verdict is trusted for ttl from t_frame."""
        t0 = time.time()
        try:
            why = self._foreign()
            if why: return self._set(False, why, t0)
            if im is None: t_frame = time.time(); im = d.grab()
            self.h, self.w = im.shape[:2]
            why = ocr.blind_tap_unsafe(im)
            return self._set(not why, f'unsafe screen ("{why}")' if why else 'ok', t_frame if t_frame is not None else t0)
        except d.StopRequested: raise
        except Exception as e:                         # grab / OCR failure -> unsafe, logged once, backed off
            return self._set(False, f'judge error {e!r}', t0)

    def ready(self):
        """call right before EACH blind tap. -> True = tap now."""
        now = time.time()
        if not self.ok:
            if self.t is not None and (self.once or now - self.t < self.backoff): return False
            return self.judge()
        if now - self.t >= self.ttl: return self.judge()
        self.n += 1
        if self.focus_every and self.n % self.focus_every == 0:
            why = self._foreign()
            if why: return self._set(False, why, now)
        return True
