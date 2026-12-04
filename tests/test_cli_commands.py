"""fnas-cli's commands, made from the OpenAPI schema of the WebUI and its modules, and how answers are printed."""

import types

import pytest

import api.deps as deps
import api.main as main
from cli import __main__ as cli_main
from cli import render, run
from cli.catalogue import Catalogue, UsageError, help_text
from cli.client import Client


@pytest.fixture(scope="module")
def catalogue():
    return Catalogue.from_openapi(main.app.openapi())


@pytest.fixture
def as_admin(monkeypatch):
    monkeypatch.setattr(deps.pwd, "getpwuid", lambda uid: types.SimpleNamespace(pw_name="admin"))


@pytest.fixture
def local(local_socket, engine, config, as_admin):
    return Client(local_socket, timeout=10)


def names(catalogue, section):
    return {c.name: c for c in catalogue.sections()[section]}


@pytest.mark.parametrize("section, name, method, path", [
    ("storage", "list-pools", "GET", "/api/storage/pools"),
    ("storage", "pool-status", "GET", "/api/storage/pools/{pool_name}/status"),
    ("storage", "create-dataset", "POST", "/api/storage/datasets"),
    ("users", "list", "GET", "/api/users/"),
    ("users", "set-admin", "POST", "/api/users/{target}/admin"),
    ("users", "delete", "DELETE", "/api/users/{target}"),
    ("services", "action", "POST", "/api/services/{name}/{action}"),
    ("system", "info", "GET", "/api/system/info"),
    ("updates", "status", "GET", "/api/updates/status"),
])
def test_commands_are_named_after_their_functions(catalogue, section, name, method, path):
    command = names(catalogue, section)[name]
    assert (command.method, command.path) == (method, path)


def test_path_values_come_in_order_and_the_rest_is_key_value(catalogue):
    command = names(catalogue, "services")["action"]
    assert command.params == ["name", "action"]
    assert command.usage() == "NAME ACTION"
    history = names(catalogue, "storage")["pool-history"]
    assert history.query == ["internal"]
    assert history.usage() == "POOL_NAME [key=value ...]"


def test_first_run_and_restore_routes_are_not_commands(catalogue):
    sections = catalogue.sections()
    assert "setup" not in sections and "restore" not in sections
    assert "status" not in names(catalogue, "system")


def test_every_command_has_a_name_of_its_own(catalogue):
    for section, commands in catalogue.sections().items():
        assert len({c.name for c in commands}) == len(commands), section


def test_short_aliases_reach_their_routes(catalogue):
    for words, path in [("pool list", "/api/storage/pools"), ("pool status", "/api/storage/pools/{pool_name}/status"),
                        ("user list", "/api/users/"), ("whoami", "/api/account/me"),
                        ("module list", "/api/plugins/"), ("service", "/api/services/{name}/{action}")]:
        command, rest = catalogue.find(words.split() + ["x"])
        assert command.path == path and rest == ["x"]


def test_the_longest_alias_wins(catalogue):
    command, rest = catalogue.find(["service", "list"])
    assert command.path == "/api/services/" and rest == []
    command, rest = catalogue.find(["service", "smbd", "restart"])
    assert command.path == "/api/services/{name}/{action}" and rest == ["smbd", "restart"]


MODULE_SCHEMA = {"paths": {
    "/api/containers/containers": {"get": {"operationId": "list_containers_api_containers_containers_get"}},
    "/api/containers/containers/{name}/{action}": {"post": {
        "operationId": "container_action_api_containers_containers__name___action__post",
        "parameters": [{"name": "name", "in": "path"}, {"name": "action", "in": "path"}],
        "description": "Start, stop or restart a container.\n\nMore words."}},
    "/api/containers/apps/{name}/{action}": {"post": {
        "operationId": "app_action_api_containers_apps__name___action__post",
        "parameters": [{"name": "name", "in": "path"}, {"name": "action", "in": "path"}]}},
    "/api/vm/machines/{name}": {"delete": {"operationId": "remove_machine_api_vm_machines__name__delete",
                                           "parameters": [{"name": "name", "in": "path"}]}},
    "/api/vm/status": {"get": {"operationId": "status_api_vm_status_get",
                               "x-fnas-cli": {"alias": "vm"}}},
    "/dashboard/": {"get": {"operationId": "page_dashboard_dashboard__get"}},
}}


def test_a_modules_routes_become_commands_without_touching_the_cli():
    catalogue = Catalogue.from_openapi(MODULE_SCHEMA)
    assert set(catalogue.sections()) == {"containers", "vm"}
    assert set(names(catalogue, "containers")) == {"list", "action", "app-action"}
    assert names(catalogue, "containers")["action"].summary == "Start, stop or restart a container."
    assert names(catalogue, "vm")["remove-machine"].confirm
    assert catalogue.find(["vm"])[0].path == "/api/vm/status"


def test_short_names_that_would_clash_keep_the_whole_function_name():
    schema = {"paths": {
        "/api/users/a": {"get": {"operationId": "list_users_api_users_a_get"}},
        "/api/users/b": {"get": {"operationId": "user_list_api_users_b_get"}},
    }}
    assert set(names(Catalogue.from_openapi(schema), "users")) == {"list-users", "user-list"}


def test_arguments_become_the_request(catalogue):
    command = names(catalogue, "users")["create"]
    url, body, narrow = run.request(command, ["username=luca", "password=a long password", "groups=sudo",
                                              "groups=users", "admin=true", "uid=1005"])
    assert url == "/api/users/" and narrow is None
    assert body == {"username": "luca", "password": "a long password", "groups": ["sudo", "users"],
                    "admin": True, "uid": 1005}
    url, body, _ = run.request(names(catalogue, "storage")["pool-history"], ["tank", "internal=true"])
    assert url == "/api/storage/pools/tank/history?internal=true" and body is None
    url, _, _ = run.request(names(catalogue, "storage")["destroy-dataset"], ["tank/media files"])
    assert url == "/api/storage/datasets/tank%2Fmedia%20files"


@pytest.mark.parametrize("words, message", [
    (["frobnicate"], "unknown command"),
    (["storage"], "say what to do"),
    (["storage", "explode"], "no command explode"),
    (["pool", "status"], "usage: storage pool-status POOL_NAME"),
    (["pool", "list", "extra"], "unexpected argument"),
    (["pool", "list", "size=1"], "takes no size"),
])
def test_usage_mistakes(catalogue, words, message):
    with pytest.raises(UsageError, match=message):
        run.execute(None, catalogue, words)


def test_a_table_from_the_routes_own_columns(local, config, capsys):
    config.add_user({"username": "carla", "groups": ["sudo"], "uid": 1001})
    assert cli_main.run_one(local, ["user", "list"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["USER", "ADMIN", "UID", "GROUPS"]
    assert any(line.split()[:3] == ["carla", "yes", "1001"] for line in out[1:])
    assert cli_main.run_one(local, ["users", "list", "--json"]) == 0
    assert '"username": "carla"' in capsys.readouterr().out


def test_a_change_asks_first_and_runs_with_yes(local, engine, config, capsys, monkeypatch):
    config.add_user({"username": "admin", "groups": [], "admin": True})
    config.add_user({"username": "carla", "groups": []})
    monkeypatch.setattr(cli_main, "ask", lambda question: False)
    assert cli_main.run_one(local, ["users", "delete", "carla"]) == 2
    assert "add --yes" in capsys.readouterr().err
    assert engine.called("users", "delete") == []
    assert cli_main.run_one(local, ["users", "delete", "carla", "--yes"]) == 0
    assert [c.argv for c in engine.called("users", "delete")] == [["userdel", "-r", "carla"]]


def test_a_change_without_a_question_goes_straight_through(local, engine, config, capsys):
    config.add_user({"username": "carla", "groups": []})
    assert cli_main.run_one(local, ["users", "set-admin", "carla", "admin=true"]) == 0
    assert config.get_user("carla")["admin"] is True
    assert "admin" in capsys.readouterr().out


def test_the_schema_is_fetched_over_the_socket(local):
    catalogue = cli_main.load(local)
    assert catalogue.find(["pool", "list"])[0].path == "/api/storage/pools"


class FakeClient:
    def __init__(self, answers):
        self.answers = answers

    def request(self, method, url, body=None):
        return self.answers[url]


def test_pool_list_shows_sizes_for_people(catalogue):
    client = FakeClient({"/api/storage/pools": {"pools": [
        {"name": "tank", "health": "ONLINE", "size": 4 * 1024 ** 4, "used": 1024 ** 4, "free": 3 * 1024 ** 4,
         "used_pct": 25}]}})
    out = run.execute(client, catalogue, ["pool", "list"]).splitlines()
    assert out[1].split() == ["tank", "ONLINE", "4.0T", "1.0T", "3.0T", "25%"]


def test_pool_status_shows_the_device_tree(catalogue):
    client = FakeClient({"/api/storage/pools/tank/status": {
        "name": "tank", "state": "ONLINE", "status": "", "action": "", "error_count": 0,
        "scan": {"function": "SCRUB", "state": "FINISHED", "errors": 0},
        "groups": [{"role": "data", "vdevs": [{"name": "mirror-0", "state": "ONLINE", "read_errors": 0,
                                               "write_errors": 0, "checksum_errors": 0, "children": [
            {"name": "sda", "state": "ONLINE", "read_errors": 0, "write_errors": 0, "checksum_errors": 2,
             "children": []}]}]}]}})
    out = run.execute(client, catalogue, ["pool", "status", "tank"])
    assert "SCRUB" in out and "FINISHED" in out
    lines = out.splitlines()
    assert "    sda" in out and lines[-1].split() == ["sda", "ONLINE", "0", "0", "2"]
    assert lines[-3].split()[0] == "data"


def test_datasets_and_snapshots_can_be_narrowed_to_one_tree(catalogue):
    client = FakeClient({
        "/api/storage/datasets": {"datasets": [{"name": n} for n in ("tank", "tank/a", "tank/ab", "rpool")]},
        "/api/storage/snapshots": {"snapshots": [
            {"name": "tank/a@1", "dataset": "tank/a"}, {"name": "tank/ab@1", "dataset": "tank/ab"}]},
    })
    shown = run.execute(client, catalogue, ["dataset", "list", "tank/a"]).splitlines()[1:]
    assert [line.split()[0] for line in shown] == ["tank/a"]
    shown = run.execute(client, catalogue, ["snapshot", "list", "tank/a"]).splitlines()[1:]
    assert [line.split()[0] for line in shown] == ["tank/a@1"]


def test_network_list_shows_addresses_without_link_local_ones(catalogue):
    client = FakeClient({"/api/network/interfaces": {"interfaces": [
        {"ifname": "fnas_lan1", "operstate": "UP", "address": "52:54:00:12:34:56", "addr_info": [
            {"local": "10.0.2.15", "prefixlen": 24, "scope": "global"},
            {"local": "fe80::1", "prefixlen": 64}]}]}})
    out = run.execute(client, catalogue, ["network", "list"]).splitlines()
    assert out[1].split() == ["fnas_lan1", "UP", "52:54:00:12:34:56", "10.0.2.15/24"]


def test_a_route_without_hints_still_prints_sensibly():
    assert render.render({"pools": [{"size": 1, "name": "tank", "extra": {"x": 1}}]}).splitlines() == [
        "NAME  SIZE", "tank  1"]
    assert render.render({"hostname": "nas", "ok": True}) == "hostname  nas\nok        yes"
    assert render.render(None) == "Done."
    assert render.render({"jobs": [], "count": 0}).splitlines() == ["count  0", "", "jobs: none"]


def test_help_shows_shortcuts_sections_and_one_command(catalogue):
    text = help_text(catalogue)
    assert "pool list" in text and "storage" in text and "!shell" in text
    assert "storage pool-status POOL_NAME" in help_text(catalogue, ["storage"])
    full = help_text(catalogue, ["pool", "status"])
    assert full.startswith("storage pool-status POOL_NAME") and "GET /api/storage/pools/{pool_name}/status" in full
    assert "not answering" in help_text(None)


def test_completion_offers_sections_commands_and_aliases(catalogue):
    assert {"storage", "pool", "whoami", "help"} <= set(cli_main.completions(catalogue, []))
    assert "pool-status" in cli_main.completions(catalogue, ["storage"])
    assert cli_main.completions(catalogue, ["pool"]) == ["list", "status"]
    assert "storage" in cli_main.completions(catalogue, ["help"])
