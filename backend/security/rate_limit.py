"""
In-process sliding-window rate limiting (no external service).

  * login:      failed attempts per username and per client IP (brute force); a locked
                key gets HTTP 429 until its window passes, even with the right password
  * chat:       requests per authenticated user
  * sensitive:  audit / data-inspection / governance endpoints per authenticated user

Limits come from settings (RATE_LIMIT_*). State is per process: with several API workers
each enforces its own window (documented limitation; a shared store such as Redis would
be needed for multi-process deployments).
"""
import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict

from fastapi import Depends, HTTPException, Request, status

from backend.core.config import settings
from backend.security.auth_schemas import UserContext
from backend.security.authentication import get_current_user


class SlidingWindow:
    def __init__(self):
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, window: float, now: float) -> Deque[float]:
        q = self._hits[key]
        while q and now - q[0] > window:
            q.popleft()
        return q

    def count(self, key: str, window: float) -> int:
        with self._lock:
            return len(self._trim(key, window, time.time()))

    def hit(self, key: str, window: float) -> int:
        with self._lock:
            now = time.time()
            q = self._trim(key, window, now)
            q.append(now)
            return len(q)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()


login_failures = SlidingWindow()
requests = SlidingWindow()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_login_allowed(username: str, ip: str) -> None:
    if not settings.RATE_LIMIT_ENABLED:
        return
    w = settings.RATE_LIMIT_LOGIN_WINDOW_SECONDS
    if (login_failures.count(f"user:{username.lower()}", w) >= settings.RATE_LIMIT_LOGIN_FAILURES_PER_USER
            or login_failures.count(f"ip:{ip}", w) >= settings.RATE_LIMIT_LOGIN_FAILURES_PER_IP):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many failed login attempts. Try again later.",
                            headers={"Retry-After": str(w)})


def record_login_failure(username: str, ip: str) -> None:
    w = settings.RATE_LIMIT_LOGIN_WINDOW_SECONDS
    login_failures.hit(f"user:{username.lower()}", w)
    login_failures.hit(f"ip:{ip}", w)


def record_login_success(username: str) -> None:
    login_failures.reset(f"user:{username.lower()}")


def check_guest_allowed(ip: str, kind: str = "guest", per_minute: int = 30) -> None:
    """Unauthenticated endpoints (guest sessions, forgot-password): requests per client IP."""
    if settings.RATE_LIMIT_ENABLED and requests.hit(f"{kind}:{ip}", 60) > per_minute:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Too many requests. Try again in a minute.", headers={"Retry-After": "60"})


def _limit(kind: str, setting: str):
    def dependency(current_user: UserContext = Depends(get_current_user)) -> UserContext:
        per_minute = int(getattr(settings, setting))  # read per request, so config changes apply
        if settings.RATE_LIMIT_ENABLED and requests.hit(f"{kind}:{current_user.user_id}", 60) > per_minute:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail=f"Rate limit exceeded ({per_minute} {kind} requests per minute).",
                                headers={"Retry-After": "60"})
        return current_user
    return dependency


def chat_limit():
    return _limit("chat", "RATE_LIMIT_CHAT_PER_MINUTE")


def sensitive_limit():
    return _limit("sensitive", "RATE_LIMIT_SENSITIVE_PER_MINUTE")


def history_limit():
    return _limit("history", "RATE_LIMIT_HISTORY_PER_MINUTE")
