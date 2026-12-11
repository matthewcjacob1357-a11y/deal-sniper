"""Memory hygiene for the 512 MB Render free instance.

* glibc: cap malloc arenas (every thread otherwise gets its own arena, and freed memory stays
  stranded in them) and hand freed heap pages back to the OS after heavy work (malloc_trim).
* Coordination between the background scanner and visitor image searches: a scan pauses its
  photo analysis while a live search runs, and waits COOLDOWN seconds after one finishes so
  RAM settles before the next heavy step.
Everything is best-effort and a no-op where glibc isn't available."""
import ctypes, ctypes.util, gc, os, threading, time

COOLDOWN = float(os.environ.get("DS_SEARCH_COOLDOWN_SEC", "20"))
_M_ARENA_MAX = -8
_libc = None
try:
    _libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
except OSError:
    _libc = None

_state = {"active": 0, "last_end": 0.0}
_lock = threading.Lock()


def limit_arenas(n=None):
    n = int(n or os.environ.get("DS_MALLOC_ARENAS", "2"))
    try:
        return bool(_libc and _libc.mallopt(_M_ARENA_MAX, n))
    except (AttributeError, OSError):
        return False


def trim():
    """gc + give free heap back to the OS. Returns RSS (MB) afterwards, or None."""
    gc.collect()
    try:
        if _libc is not None:
            _libc.malloc_trim(0)
    except (AttributeError, OSError):
        pass
    from .vision import rss_mb
    return rss_mb()


def search_started():
    with _lock:
        _state["active"] += 1


def search_finished():
    with _lock:
        _state["active"] = max(0, _state["active"] - 1)
        _state["last_end"] = time.time()


def search_active():
    return _state["active"] > 0


def settling(now=None):
    """True while a visitor search runs or just finished (scanner should hold off)."""
    now = now or time.time()
    return search_active() or now - _state["last_end"] < COOLDOWN


def wait_until_settled(max_wait=180, poll=1.0, sleep=time.sleep):
    """Block the scanner while a search runs / cools down. Returns seconds waited."""
    t0 = time.time()
    waited = 0.0
    while settling() and waited < max_wait:
        sleep(poll)
        waited = time.time() - t0 if sleep is time.sleep else waited + poll
    return waited
