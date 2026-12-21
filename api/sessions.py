"""
Browser sessions, kept by the server: the browser holds only a random token
in an HttpOnly cookie, never the password.

A session ends after IDLE_SECONDS without anything the person did (a request
the page sends on its own, such as a refresh every few seconds, does not
count: the page marks the requests that follow a click, a key or a touch
with ACTIVITY_HEADER), after MAX_SECONDS whatever happens, at sign-out, or
when the WebUI restarts.
"""

import secrets
import threading
import time
from typing import Dict, Optional

COOKIE = "fnas_session"
ACTIVITY_HEADER = "x-freedomnas-active"
IDLE_SECONDS = 15 * 60
MAX_SECONDS = 2 * 60 * 60

_lock = threading.Lock()
_sessions: Dict[str, dict] = {}


def _now() -> float:
    return time.monotonic()


def _alive(entry: dict, now: float) -> bool:
    return now - entry["last_active"] < IDLE_SECONDS and now - entry["created"] < MAX_SECONDS


def create(username: str) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    with _lock:
        for key in [k for k, v in _sessions.items() if not _alive(v, now)]:
            del _sessions[key]
        _sessions[token] = {"username": username, "created": now, "last_active": now}
    return token


def lookup(token: Optional[str], active: bool = False) -> Optional[str]:
    """The session's account, or None when it is unknown or over."""
    if not token:
        return None
    now = _now()
    with _lock:
        entry = _sessions.get(token)
        if entry is None:
            return None
        if not _alive(entry, now):
            del _sessions[token]
            return None
        if active:
            entry["last_active"] = now
        return entry["username"]


def remaining(token: Optional[str]) -> Optional[dict]:
    now = _now()
    with _lock:
        entry = _sessions.get(token or "")
        if entry is None or not _alive(entry, now):
            return None
        return {
            "username": entry["username"],
            "idle_seconds_left": int(IDLE_SECONDS - (now - entry["last_active"])),
            "seconds_left": int(MAX_SECONDS - (now - entry["created"])),
        }


def end(token: Optional[str]) -> None:
    with _lock:
        _sessions.pop(token or "", None)


def end_all(username: str) -> None:
    with _lock:
        for key in [k for k, v in _sessions.items() if v["username"] == username]:
            del _sessions[key]
