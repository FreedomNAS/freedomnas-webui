"""
/api/auth/* — browser sessions (api/sessions.py).

POST /login   — {username, password}: checked by PAM with the same lockout as
                Basic; sets the session cookie. 401 "Password expired" for a
                temporary password, which /api/account/password changes.
POST /logout  — ends the session on the server and clears the cookie.
GET  /session — who the cookie signs in, whether that account administers,
                and how long the session has left; 401 without one. With
                the activity header it also counts as something the person
                did (the page sends it while they type into a long form).

Scripts can keep sending Basic credentials: PAM checks them on every request.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from api import sessions
from api.deps import PASSWORD_EXPIRED, is_administrator, samba_account, signin_state

router = APIRouter()


def _cookie(response: JSONResponse, token: str, max_age: int) -> JSONResponse:
    response.set_cookie(sessions.COOKIE, token, max_age=max_age, path="/",
                        httponly=True, secure=True, samesite="strict")
    return response


@router.post("/login")
async def login(body: dict):
    username = str((body or {}).get("username") or "").strip()
    password = (body or {}).get("password")
    if not username or not isinstance(password, str) or not password:
        return JSONResponse(status_code=422, content={"detail": "username and password are required"})
    state = signin_state(username, password)
    if state == "expired":
        return JSONResponse(status_code=401, content={"detail": PASSWORD_EXPIRED})
    if state != "ok":
        return JSONResponse(status_code=401, content={"detail": "Invalid credentials"})
    samba_account(username, password)
    token = sessions.create(username)
    body = {"username": username, "administrator": is_administrator(username),
            "idle_seconds": sessions.IDLE_SECONDS, "max_seconds": sessions.MAX_SECONDS}
    return _cookie(JSONResponse(content=body), token, sessions.MAX_SECONDS)


@router.post("/logout")
async def logout(request: Request):
    sessions.end(request.cookies.get(sessions.COOKIE))
    return _cookie(JSONResponse(content={"detail": "Signed out"}), "", 0)


@router.get("/session")
async def session(request: Request):
    token = request.cookies.get(sessions.COOKIE)
    sessions.lookup(token, active=request.headers.get(sessions.ACTIVITY_HEADER) == "1")
    left = sessions.remaining(token)
    if left is None:
        return JSONResponse(status_code=401, content={"detail": "Not signed in"})
    return dict(left, administrator=is_administrator(left["username"]))
