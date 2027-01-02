"""M42400: bounded HTTP admission for the isolated M42390 candidate only.

Process-local limits are synthetic test parameters, not a production policy.
No client-provided identity, IP, proxy header or credential becomes a quota key.
"""
import asyncio
from collections import deque
from threading import Lock
from time import monotonic_ns

from app.m42390_http_session_candidate import (
    MAX_BODY, PREFIX, create_ci_app, gate, response,
)

WINDOW_NS = 10_000_000_000
BODY_SECONDS = 2.0
# (rolling-window admissions, concurrent requests); logout has its own lane.
LIMITS = {
    "challenge": (12, 4), "login": (8, 2), "context": (32, 4),
    "logout": (8, 2), "other": (16, 2),
}
ROUTES = {PREFIX + "/" + lane: lane for lane in LIMITS if lane != "other"}


class Admission:
    def __init__(self, clock=monotonic_ns):
        self.clock = clock
        self.lock = Lock()
        self.history = {lane: deque() for lane in LIMITS}
        self.active = {lane: 0 for lane in LIMITS}
        self.last = None

    def acquire(self, lane):
        if lane not in LIMITS:
            return False
        with self.lock:
            now = self.clock()
            if type(now) is not int or now < 0 or (
                self.last is not None and now < self.last
            ):
                return False
            self.last = now
            history = self.history[lane]
            cap, parallel = LIMITS[lane]
            while history and now - history[0] >= WINDOW_NS:
                history.popleft()
            if len(history) >= cap or self.active[lane] >= parallel:
                return False
            history.append(now)
            self.active[lane] += 1
            return True

    def release(self, lane):
        with self.lock:
            if self.active[lane] <= 0:
                raise RuntimeError("M42400_UNBALANCED_ADMISSION")
            self.active[lane] -= 1


class BoundedHTTP:
    def __init__(self, app, admission=None):
        self.app = app
        self.admission = admission if admission is not None else Admission()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            gate()
        except RuntimeError:
            await response({"error": "unavailable"}, 503)(scope, receive, send)
            return
        lane = ROUTES.get(scope.get("path"), "other") if scope.get("method") == "POST" else "other"
        if not self.admission.acquire(lane):
            out = response({"error": "busy"}, 429)
            out.headers["Retry-After"] = "10"
            await out(scope, receive, send)
            return
        try:
            # Bound the total receive time, not just the interval between chunks.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + BODY_SECONDS
            body = bytearray()
            while True:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    await response({"error": "timeout"}, 408)(scope, receive, send)
                    return
                try:
                    event = await asyncio.wait_for(receive(), remaining)
                except asyncio.TimeoutError:
                    await response({"error": "timeout"}, 408)(scope, receive, send)
                    return
                if event["type"] == "http.disconnect":
                    return
                if event["type"] != "http.request":
                    await response({"error": "invalid_request"}, 400)(scope, receive, send)
                    return
                chunk = event.get("body", b"")
                if type(chunk) is not bytes or len(chunk) > MAX_BODY - len(body):
                    await response({"error": "invalid_request"}, 400)(scope, receive, send)
                    return
                body.extend(chunk)
                if not event.get("more_body", False):
                    break
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            # Keep the slot until downstream work actually returns. Do not time
            # out a DB thread and then admit another while it is still running.
            await self.app(scope, replay, send)
        finally:
            self.admission.release(lane)


def create_bounded_ci_app(*, issue, redeem, session_action):
    gate()
    return BoundedHTTP(create_ci_app(issue=issue, redeem=redeem, session_action=session_action))
