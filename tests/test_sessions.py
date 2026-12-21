"""Browser sessions: /api/auth/*, the session cookie, and when a session ends."""

import json

import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from api import sessions
from conftest import ACCOUNTS, EXPIRED

ADMIN = ("admin", ACCOUNTS["admin"][0])


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(sessions, "_now", lambda: now[0])
    sessions._sessions.clear()
    yield now
    sessions._sessions.clear()


def login(anonymous, username="admin", password=ADMIN[1]):
    return anonymous.post("/api/auth/login", {"username": username, "password": password})


def cookie_of(response):
    return response.headers["set-cookie"].split(";")[0]


def signed_in(anonymous, path, cookie, active=False):
    headers = {"Cookie": cookie}
    if active:
        headers[sessions.ACTIVITY_HEADER] = "1"
    return anonymous.get(path, headers=headers)


def test_signing_in_sets_an_httponly_cookie_and_keeps_no_password(anonymous, engine, config):
    r = login(anonymous)
    assert r.status == 200
    assert r.body["username"] == "admin" and r.body["administrator"] is True
    assert (r.body["idle_seconds"], r.body["max_seconds"]) == (15 * 60, 2 * 60 * 60)
    flags = r.headers["set-cookie"].lower()
    assert "httponly" in flags and "secure" in flags and "samesite=strict" in flags
    assert ADMIN[1] not in r.headers["set-cookie"]
    assert signed_in(anonymous, "/api/users/", cookie_of(r)).status == 200


def test_a_wrong_password_gets_no_session(anonymous, engine, config):
    r = login(anonymous, password="wrong")
    assert r.status == 401 and "set-cookie" not in r.headers
    assert signed_in(anonymous, "/api/users/", "fnas_session=made-up").status == 401


def test_a_temporary_password_has_to_be_changed_first(anonymous, engine, config):
    EXPIRED.add("admin")
    try:
        r = login(anonymous)
    finally:
        EXPIRED.discard("admin")
    assert (r.status, r.body["detail"]) == (401, "Password expired")


def test_signing_out_ends_the_session_on_the_server(anonymous, engine, config):
    cookie = cookie_of(login(anonymous))
    r = anonymous.post("/api/auth/logout", headers={"Cookie": cookie})
    assert r.status == 200
    assert signed_in(anonymous, "/api/users/", cookie).status == 401


def test_fifteen_minutes_without_activity_end_the_session(anonymous, engine, config, clock):
    cookie = cookie_of(login(anonymous))
    clock[0] += 14 * 60
    assert signed_in(anonymous, "/api/users/", cookie).status == 200
    clock[0] += 2 * 60
    assert signed_in(anonymous, "/api/users/", cookie).status == 401


def test_only_what_the_person_does_keeps_the_session_alive(anonymous, engine, config, clock):
    cookie = cookie_of(login(anonymous))
    clock[0] += 10 * 60
    assert signed_in(anonymous, "/api/users/", cookie, active=True).status == 200
    clock[0] += 10 * 60
    assert signed_in(anonymous, "/api/users/", cookie).status == 200
    clock[0] += 6 * 60
    assert signed_in(anonymous, "/api/users/", cookie).status == 401


def test_typing_reported_by_the_page_counts_as_activity(anonymous, engine, config, clock):
    cookie = cookie_of(login(anonymous))
    clock[0] += 10 * 60
    r = signed_in(anonymous, "/api/auth/session", cookie, active=True)
    assert r.status == 200 and r.body["idle_seconds_left"] == 15 * 60
    clock[0] += 10 * 60
    assert signed_in(anonymous, "/api/users/", cookie).status == 200


def test_two_hours_end_the_session_whatever_happens(anonymous, engine, config, clock):
    cookie = cookie_of(login(anonymous))
    for _ in range(11):
        clock[0] += 10 * 60
        assert signed_in(anonymous, "/api/users/", cookie, active=True).status == 200
    clock[0] += 10 * 60
    assert signed_in(anonymous, "/api/users/", cookie, active=True).status == 401


def test_the_session_route_tells_who_and_how_long(anonymous, engine, config, clock):
    cookie = cookie_of(login(anonymous))
    clock[0] += 60
    r = signed_in(anonymous, "/api/auth/session", cookie)
    assert r.status == 200
    assert r.body["username"] == "admin" and r.body["administrator"] is True
    assert r.body["idle_seconds_left"] == 14 * 60 and r.body["seconds_left"] == 2 * 60 * 60 - 60
    assert anonymous.get("/api/auth/session").status == 401


def test_a_session_of_someone_else_is_not_an_administrator(anonymous, engine, config):
    cookie = cookie_of(login(anonymous, "mario", ACCOUNTS["mario"][0]))
    assert signed_in(anonymous, "/api/users/", cookie).status == 403
    assert signed_in(anonymous, "/api/account/me", cookie).status == 200


def test_a_new_password_ends_the_sessions_of_the_account(anonymous, client, engine, config, monkeypatch):
    monkeypatch.setitem(ACCOUNTS, "mario", ("vecchia-password-1", ["mario"]))
    cookie = cookie_of(login(anonymous, "mario", "vecchia-password-1"))
    r = anonymous.post("/api/account/password", {"username": "mario", "password": "vecchia-password-1",
                                                 "new_password": "una-nuova-password"})
    assert r.status == 200
    assert signed_in(anonymous, "/api/account/me", cookie).status == 401


def test_signing_in_works_before_the_setup(anonymous, engine, fresh_config):
    r = login(anonymous)
    assert r.status == 200
    assert signed_in(anonymous, "/api/users/", cookie_of(r)).status == 503
    assert signed_in(anonymous, "/api/setup/whoami", cookie_of(r)).status == 200


def test_the_update_terminal_takes_the_session_cookie(server, anonymous, engine, config, monkeypatch):
    import websocket.terminal as terminal
    monkeypatch.setattr(terminal, "AUTH_TIMEOUT_SECONDS", 0.3)
    cookie = cookie_of(login(anonymous, "mario", ACCOUNTS["mario"][0]))
    messages = []
    with connect(f"ws://{server}/ws/updates/terminal", open_timeout=5,
                 additional_headers={"Cookie": cookie}) as ws:
        try:
            while True:
                messages.append(json.loads(ws.recv(timeout=5)))
        except ConnectionClosed as closed:
            code = closed.rcvd.code if closed.rcvd else None
    assert code == 4403 and "not an administrator" in messages[-1]["line"]
