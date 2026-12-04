"""Requests to the WebUI's API over its local Unix socket."""

import http.client
import json
import os
import socket
from pathlib import Path
from typing import Any, Optional

SOCKET_NAME = "api.sock"
SOCKET_ENV = "FNAS_CLI_SOCKET"
TIMEOUT = 300


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def socket_path(engine=None) -> Path:
    given = os.environ.get(SOCKET_ENV)
    if given:
        return Path(given)
    from freedomnas import paths
    return paths.run_dir(engine) / SOCKET_NAME


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.unix_path = str(path)

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.unix_path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


class Client:
    def __init__(self, path: Path, timeout: float = TIMEOUT):
        self.path = path
        self.timeout = timeout

    def request(self, method: str, url: str, body: Optional[Any] = None) -> Any:
        conn = _UnixConnection(self.path, self.timeout)
        headers = {"Accept": "application/json"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, url, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError(0, f"The FreedomNAS WebUI is not answering on {self.path}: {exc}")
        finally:
            conn.close()
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = raw.decode(errors="replace")
        if response.status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else data
            raise ApiError(response.status, str(detail or response.reason))
        return data

    def get(self, url: str) -> Any:
        return self.request("GET", url)
