"""fnas-cli: the local socket, who the kernel says is asking, and the shell behind the CLI."""

import io
import os
import socket
import types

import pytest

import api.deps as deps
import api.serve as serve
from cli import __main__ as cli_main
from cli import shell
from cli.client import ApiError, Client
from conftest import ACCOUNTS


@pytest.fixture
def as_account(monkeypatch):
    """Make the uid at the other end of the socket belong to the named account."""
    def choose(name):
        def getpwuid(uid):
            if name is None:
                raise KeyError(uid)
            return types.SimpleNamespace(pw_name=name)
        monkeypatch.setattr(deps.pwd, "getpwuid", getpwuid)
    return choose


@pytest.fixture
def local(local_socket, engine, config):
    return Client(local_socket, timeout=10)


def test_the_kernel_names_the_peer():
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with left, right:
        assert serve.peer_uid(left) == os.getuid()


def test_the_socket_is_open_to_every_local_account(tmp_path):
    sock = serve.local_socket(tmp_path / "run" / "api.sock")
    with sock:
        assert (tmp_path / "run" / "api.sock").stat().st_mode & 0o777 == 0o666


def test_a_stale_socket_is_replaced(tmp_path):
    path = tmp_path / "api.sock"
    path.write_text("left over")
    with serve.local_socket(path):
        assert path.is_socket()


def test_an_administrator_needs_no_password_on_the_socket(local, as_account):
    as_account("admin")
    me = local.get("/api/account/me")
    assert me["username"] == "admin" and me["admin"] is True
    assert "users" in local.get("/api/users/")


def test_an_ordinary_account_on_the_socket_is_refused_what_only_administrators_do(local, as_account, engine):
    as_account("mario")
    assert local.get("/api/account/me")["admin"] is False
    with pytest.raises(ApiError) as err:
        local.request("DELETE", "/api/users/admin")
    assert err.value.status == 403
    assert ("users", "delete") not in engine.actions()


def test_a_uid_without_an_account_is_401(local, as_account):
    as_account(None)
    with pytest.raises(ApiError) as err:
        local.get("/api/account/me")
    assert err.value.status == 401


def test_the_port_still_wants_a_password(anonymous, config, as_account):
    as_account("admin")
    assert anonymous.get("/api/users/").status == 401


def test_a_command_prints_a_table(local, as_account, config, capsys):
    as_account("admin")
    config.add_user({"username": "carla", "groups": ["sudo"], "uid": 1001})
    assert cli_main.run_one(local, ["user", "list"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["USER", "ADMIN", "UID", "GROUPS"]
    assert any(line.split()[:3] == ["carla", "yes", "1001"] for line in out[1:])


def test_json_gives_the_api_answer(local, as_account, capsys):
    as_account("admin")
    assert cli_main.run_one(local, ["user", "me", "--json"]) == 0
    assert '"username": "admin"' in capsys.readouterr().out


def test_a_refusal_is_said_plainly(local, as_account, capsys):
    as_account("mario")
    assert cli_main.run_one(local, ["user", "list"]) == 1
    assert "only administrators" in capsys.readouterr().err


def test_no_webui_is_an_error_not_a_crash(tmp_path, capsys):
    assert cli_main.run_one(Client(tmp_path / "missing.sock", timeout=1), ["pool", "list"]) == 1
    assert "not answering" in capsys.readouterr().err


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise SystemExit(0)


@pytest.fixture
def replaced(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(shell, "replace_with", recorder)
    monkeypatch.setattr(shell, "real_shell", lambda engine=None: "/bin/bash")
    return recorder


def test_a_command_from_sshd_goes_to_the_real_shell(replaced):
    with pytest.raises(SystemExit):
        cli_main.main(["fnas-cli", "-c", "rsync --server -e.LsfxC . /tank"])
    assert replaced.calls == [(("/bin/bash", ["-c", "rsync --server -e.LsfxC . /tank"], False), {})]


def test_no_terminal_and_no_command_goes_to_the_real_shell(replaced, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("echo hi\n"))
    with pytest.raises(SystemExit):
        cli_main.main(["fnas-cli"])
    assert replaced.calls == [(("/bin/bash", [], True), {})]


def test_one_command_from_the_shell_runs_without_the_prompt(monkeypatch, capsys):
    monkeypatch.setattr(cli_main, "socket_path", lambda engine=None: "/nonexistent")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli_main.main(["fnas-cli", "help"]) == 0
    assert "!shell" in capsys.readouterr().out


def test_bang_shell_opens_a_login_shell_and_comes_back(monkeypatch):
    calls = []
    monkeypatch.setattr(shell, "run", lambda real, args, login=False: calls.append((real, args, login)) or 0)
    repl = cli_main.Repl(Client("/nonexistent"), "/bin/bash", login=True)
    assert repl.handle("!shell") is None
    assert repl.handle("!") is None
    assert repl.handle("!zpool list -v") is None
    assert calls == [("/bin/bash", [], True), ("/bin/bash", [], True), ("/bin/bash", ["-c", "zpool list -v"], False)]
    assert repl.handle("exit") == 0


def test_the_real_shell_comes_from_the_profile(engine):
    assert shell.real_shell(engine) == "/bin/bash"


def test_a_missing_or_looping_real_shell_falls_back_to_sh(monkeypatch):
    for value in ("/nonexistent/bash", "/usr/bin/fnas-cli", ""):
        fake = types.SimpleNamespace(get_profile_value=lambda c, k, v=value: v)
        assert shell.real_shell(fake) == shell.LAST_RESORT


def test_accounts_used_by_these_tests_exist():
    assert {"admin", "mario"} <= set(ACCOUNTS)


@pytest.fixture
def shells_set(monkeypatch):
    import api.routes.users as users_routes
    calls = []
    monkeypatch.setattr(users_routes.loginshell, "ensure",
                        lambda engine, name, admin, cli=True: calls.append((name, admin, cli)))
    return calls


def test_a_new_administrator_gets_the_cli_and_an_ordinary_account_is_left_alone(client, config, shells_set):
    assert client.post("/api/users/", {"username": "carla", "password": "a long password",
                                       "groups": ["sudo"]}).status == 200
    assert client.post("/api/users/", {"username": "luca", "password": "a long password"}).status == 200
    assert shells_set == [("carla", True, True), ("luca", False, True)]


def test_the_shell_follows_the_administrator_role(client, engine, config, shells_set):
    config.add_user({"username": "admin", "groups": [], "admin": True})
    config.add_user({"username": "carla", "groups": []})
    assert client.post("/api/users/carla/admin", {"admin": True}).status == 200
    config.add_user({**config.get_user("carla"), "cli": False})
    engine.outputs[("users", "list_groups")] = "carla sudo"
    assert client.post("/api/users/carla/admin", {"admin": False}).status == 200
    assert shells_set == [("carla", True, True), ("carla", False, False)]
