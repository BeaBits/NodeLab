"""Who may use the app, and limits that keep it responsive.

NodeLab only answers the computer it runs on. Each browser tab has its own session: a random
name that the page keeps in sessionStorage, which belongs to one port, and sends as a header.
Cookies are not used, because browsers send them to every program on 127.0.0.1. Requiring the
header also stops other web pages, since browsers do not let them add it.
"""
import secrets
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from ipaddress import ip_address

from fastapi import HTTPException, Request, Response

SESSION = "x-nodelab-session"


def loopback(host):
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def local_name(request):
    """A web site can point its own name at 127.0.0.1. The Host header reveals that."""
    host = request.headers.get("host", "")
    return host.rsplit(":", 1)[0] in ("127.0.0.1", "localhost")


async def guard(request: Request, call_next):
    """Runs before every request, static files included."""
    if not (request.client and loopback(request.client.host) and local_name(request)):
        return Response("NodeLab är bara öppet på den egna datorn.", 403)
    if request.url.path.startswith("/api/"):
        sid = request.headers.get(SESSION, "")
        if not (len(sid) == 32 and all(c in "0123456789abcdef" for c in sid)):
            return Response("Öppna NodeLab i webbläsaren och ladda om sidan.", 403)
        request.state.session = sid
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    # Page files are checked at every visit. Otherwise the browser may show an older version after an update.
    r.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return r


# ---- limits ----

class Store:
    """Results in memory: a few per session and a hard total. The one unused for longest goes first."""

    def __init__(self, per_session, total):
        self.per_session, self.total = per_session, total
        self.items, self.lock = OrderedDict(), threading.Lock()

    def add(self, session, value):
        rid = secrets.token_hex(8)
        with self.lock:
            self.items[session, rid] = value
            mine = [k for k in self.items if k[0] == session]
            for k in mine[:-self.per_session]:
                del self.items[k]
            while len(self.items) > self.total:
                self.items.popitem(last=False)
        return rid

    def get(self, session, rid):
        with self.lock:
            if (session, rid) in self.items:
                self.items.move_to_end((session, rid))
            return self.items.get((session, rid))


class Jobs:
    """One simulation at a time and a short queue, so memory and CPU stay bounded."""

    def __init__(self, waiting=4, patience=30):
        self.slot, self.room, self.patience = threading.Semaphore(1), threading.Semaphore(waiting + 1), patience

    @contextmanager
    def run(self):
        busy = HTTPException(503, "Många simulerar just nu. Försök igen om en stund.")
        if not self.room.acquire(blocking=False):
            raise busy
        try:
            if not self.slot.acquire(timeout=self.patience):
                raise busy
            try:
                yield
            finally:
                self.slot.release()
        finally:
            self.room.release()


class Rate:
    """At most `n` calls per minute for the whole server, to be kind to the data sources."""

    def __init__(self, n, now=time.monotonic):
        self.n, self.now, self.calls, self.lock = n, now, deque(), threading.Lock()

    def check(self):
        with self.lock:
            while self.calls and self.now() - self.calls[0] > 60:
                self.calls.popleft()
            if len(self.calls) >= self.n:
                raise HTTPException(429, "Många hämtar data just nu. Vänta en minut och försök igen.")
            self.calls.append(self.now())
