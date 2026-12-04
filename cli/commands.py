"""What fnas-cli can do: each command is one API request and a way to print its answer."""

import ipaddress
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote

from cli.client import ApiError, Client


class UsageError(Exception):
    pass


def size(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "" if value is None else str(value)
    amount = float(value)
    for unit in ("B", "K", "M", "G", "T", "P"):
        if abs(amount) < 1024 or unit == "P":
            return f"{amount:.0f}{unit}" if unit == "B" else f"{amount:.1f}{unit}"
        amount /= 1024
    return str(value)


def yes_no(value: Any) -> str:
    if value is None:
        return ""
    return "yes" if value else "no"


def when(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    return "" if value is None else str(value)


def words(value: Any) -> str:
    if isinstance(value, bool):
        return yes_no(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return " ".join(f"{k}={v}" for k, v in value.items() if v not in (None, "", [], {}))
    return "" if value is None else str(value)


def percent(value: Any) -> str:
    return "" if value is None else f"{value}%"


def lookup(row: dict, key: str) -> Any:
    value: Any = row
    for part in key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


Column = Tuple[str, str, Callable[[Any], str]]


def table(rows: Sequence[dict], columns: Sequence[Column]) -> str:
    if not rows:
        return "(none)"
    cells = [[fmt(lookup(row, key)) for _, key, fmt in columns] for row in rows]
    heads = [head for head, _, _ in columns]
    widths = [max(len(h), *(len(c[i]) for c in cells)) for i, h in enumerate(heads)]
    lines = ["  ".join(h.upper().ljust(w) for h, w in zip(heads, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(cell, widths)).rstrip() for cell in cells]
    return "\n".join(lines)


def pairs(data: dict, keys: Optional[Sequence[Tuple[str, str, Callable[[Any], str]]]] = None) -> str:
    if keys is None:
        keys = [(k.replace("_", " "), k, words) for k in data]
    shown = [(label, fmt(lookup(data, key))) for label, key, fmt in keys]
    shown = [(label, text) for label, text in shown if text != ""]
    if not shown:
        return "(nothing)"
    width = max(len(label) for label, _ in shown)
    return "\n".join(f"{label.ljust(width)}  {text}" for label, text in shown)


@dataclass
class Command:
    section: str
    name: str
    summary: str
    run: Callable[[Client, List[str]], Tuple[Any, str]]
    usage: str = ""
    aliases: List[str] = field(default_factory=list)


def _no_args(args: List[str], usage: str = "") -> None:
    if args:
        raise UsageError(f"unexpected argument: {args[0]}" + (f" (usage: {usage})" if usage else ""))


def _one_optional(args: List[str], usage: str) -> Optional[str]:
    if len(args) > 1:
        raise UsageError(f"usage: {usage}")
    return args[0] if args else None


def _one(args: List[str], usage: str) -> str:
    if len(args) != 1:
        raise UsageError(f"usage: {usage}")
    return args[0]


def _under(name: str, prefix: Optional[str]) -> bool:
    return prefix is None or name == prefix or name.startswith(prefix + "/") or name.startswith(prefix + "@")


def system_info(client, args):
    _no_args(args)
    data = client.get("/api/system/info")
    return data, pairs(data, [
        ("hostname", "hostname", words), ("edition", "edition", words), ("version", "version", words),
        ("init system", "init_system", words), ("firmware", "firmware", words),
        ("timezone", "timezone", words), ("up since", "uptime_since", words),
    ])


def system_health(client, args):
    _no_args(args)
    data = client.get("/api/system/health")
    monitor = data.get("monitor") or {}
    head = "Module monitoring: " + ("running" if monitor.get("running") else
                                    f"not active (last check {monitor.get('updated_at') or 'never'})")
    return data, head + "\n\n" + table(data.get("modules") or [], [
        ("module", "id", words), ("state", "state", words), ("detail", "detail", words)])


def system_boot(client, args):
    _no_args(args)
    data = client.get("/api/system/boot")
    return data, pairs(data)


def pool_list(client, args):
    _no_args(args)
    data = client.get("/api/storage/pools")
    return data, table(data.get("pools") or [], [
        ("name", "name", words), ("health", "health", words), ("size", "size", size),
        ("used", "used", size), ("free", "free", size), ("used", "used_pct", percent)])


def _scan(scan: dict) -> str:
    if not scan or not scan.get("function"):
        return ""
    text = f"{scan['function'].lower()} {scan.get('state', '').lower()}".strip()
    if scan.get("percent") is not None and scan.get("state") == "SCANNING":
        text += f", {scan['percent']}% done"
    if scan.get("paused"):
        text += ", paused"
    if scan.get("errors"):
        text += f", {scan['errors']} errors"
    return text


def _vdev_rows(vdevs: list, depth: int = 1) -> List[dict]:
    rows = []
    for vdev in vdevs:
        rows.append({**vdev, "label": "  " * depth + (vdev.get("name") or "")})
        rows += _vdev_rows(vdev.get("children") or [], depth + 1)
    return rows


def pool_status(client, args):
    name = _one(args, "pool status POOL")
    data = client.get(f"/api/storage/pools/{quote(name, safe='')}/status")
    head = pairs({**data, "scan": _scan(data.get("scan") or {})}, [
        ("pool", "name", words), ("state", "state", words), ("status", "status", words),
        ("action", "action", words), ("scan", "scan", words), ("errors", "error_count", words)])
    rows = []
    for group in data.get("groups") or []:
        rows.append({"label": group.get("role") or data.get("name", "")})
        rows += _vdev_rows(group.get("vdevs") or [])
    return data, head + "\n\n" + table(rows, [
        ("device", "label", words), ("state", "state", words), ("read", "read_errors", words),
        ("write", "write_errors", words), ("cksum", "checksum_errors", words)])


def dataset_list(client, args):
    prefix = _one_optional(args, "dataset list [POOL|DATASET]")
    data = client.get("/api/storage/datasets")
    rows = [d for d in data.get("datasets") or [] if _under(d.get("name", ""), prefix)]
    return {"datasets": rows}, table(rows, [
        ("name", "name", words), ("used", "used", size), ("avail", "avail", size),
        ("refer", "refer", size), ("mountpoint", "mountpoint", words)])


def snapshot_list(client, args):
    prefix = _one_optional(args, "snapshot list [POOL|DATASET]")
    data = client.get("/api/storage/snapshots")
    rows = [s for s in data.get("snapshots") or [] if _under(s.get("dataset", ""), prefix)]
    return {"snapshots": rows}, table(rows, [
        ("name", "name", words), ("created", "creation", when), ("used", "used", size)])


def share_list(client, args):
    _no_args(args)
    smb = client.get("/api/shares/smb").get("shares") or []
    nfs = client.get("/api/shares/nfs").get("shares") or []
    rows = [{"kind": "SMB", **s, "who": s.get("members") or s.get("valid_users") or s.get("owner")} for s in smb]
    rows += [{"kind": "NFS", **s, "who": s.get("allowed_hosts")} for s in nfs]
    return {"smb": smb, "nfs": nfs}, table(rows, [
        ("type", "kind", words), ("name", "name", words), ("path", "path", words), ("access", "who", words)])


def user_list(client, args):
    _no_args(args)
    data = client.get("/api/users/")
    return data, table(data.get("users") or [], [
        ("user", "username", words), ("admin", "admin", lambda v: yes_no(bool(v))), ("uid", "uid", words),
        ("groups", "groups", words)])


def whoami(client, args):
    _no_args(args)
    data = client.get("/api/account/me")
    return data, pairs(data, [
        ("user", "username", words), ("administrator", "admin", yes_no), ("groups", "groups", words),
        ("host", "hostname", words), ("edition", "edition", words)])


def service_list(client, args):
    _no_args(args)
    data = client.get("/api/services/")
    return data, table(data.get("services") or [], [
        ("service", "name", words), ("running", "running", yes_no), ("at boot", "enabled", yes_no),
        ("role", "role", words)])


def _ip(text: str):
    try:
        return ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None


def _addresses(interface: dict) -> List[str]:
    return [f"{a.get('local')}/{a.get('prefixlen')}" for a in interface.get("addr_info") or []
            if a.get("local") and a.get("scope") != "link" and not getattr(_ip(a["local"]), "is_link_local", False)]


def _loopback(interface: dict) -> bool:
    if interface.get("link_type") == "loopback" or "LOOPBACK" in (interface.get("flags") or []):
        return True
    found = [_ip(a.get("local") or "") for a in interface.get("addr_info") or []]
    found = [ip for ip in found if ip is not None]
    return any(ip.is_loopback for ip in found) and all(ip.is_loopback or ip.is_link_local for ip in found)


def network_list(client, args):
    _no_args(args)
    live = client.get("/api/network/interfaces").get("interfaces") or []
    saved = client.get("/api/network/config").get("interfaces") or {}
    rows = [{**i, "addresses": _addresses(i), "settings": saved.get(i.get("ifname")) or {}}
            for i in live if not _loopback(i)]
    return {"interfaces": live, "saved": saved}, table(rows, [
        ("interface", "ifname", words), ("state", "operstate", words), ("mac", "address", words),
        ("addresses", "addresses", words), ("saved settings", "settings", words)])


def disk_list(client, args):
    _no_args(args)
    data = client.get("/api/storage/disks/")
    if not data.get("available", True):
        return data, "Disk health is not available on this system"
    return data, table(data.get("disks") or [], [
        ("disk", "name", words), ("model", "model", words), ("serial", "serial", words),
        ("size", "size", size), ("health", "health", words), ("temp", "temperature", words),
        ("pools", "pools", words)])


def update_status(client, args):
    _no_args(args)
    data = client.get("/api/updates/status")
    return data, pairs(data, [
        ("pending updates", "pending_updates", words), ("checked at", "checked_at", words),
        ("checking now", "refreshing", yes_no), ("error", "error", words),
        ("snapshot before updating", "auto_snapshot", yes_no)])


def module_list(client, args):
    _no_args(args)
    data = client.get("/api/plugins/")
    if not data.get("supported", True):
        return data, "Modules cannot be installed on this system"
    return data, table(data.get("modules") or [], [
        ("module", "id", words), ("installed", "installed", words), ("available", "available", words),
        ("loaded", "loaded", yes_no), ("description", "description", words)])


COMMANDS: List[Command] = [
    Command("system", "info", "Host name, edition, version, uptime", system_info),
    Command("system", "health", "State of the FreedomNAS modules", system_health),
    Command("system", "boot", "Boot state and automatic rollback", system_boot),
    Command("pool", "list", "ZFS pools with size and health", pool_list),
    Command("pool", "status", "zpool status of one pool", pool_status, "POOL"),
    Command("dataset", "list", "Datasets, all or under one pool or dataset", dataset_list, "[POOL|DATASET]"),
    Command("snapshot", "list", "Snapshots, all or of one pool or dataset", snapshot_list, "[POOL|DATASET]"),
    Command("share", "list", "SMB and NFS shares", share_list),
    Command("user", "list", "Accounts FreedomNAS manages", user_list),
    Command("user", "me", "The account you are logged in as", whoami, aliases=["whoami"]),
    Command("service", "list", "Services, running and at boot", service_list),
    Command("network", "list", "Network interfaces, their addresses and saved settings", network_list),
    Command("disk", "list", "Disks and their SMART health", disk_list),
    Command("update", "status", "Pending updates", update_status),
    Command("module", "list", "Installed and available modules", module_list),
]


def sections() -> Dict[str, List[Command]]:
    found: Dict[str, List[Command]] = {}
    for command in COMMANDS:
        found.setdefault(command.section, []).append(command)
    return found


def find(words_: List[str]) -> Tuple[Command, List[str]]:
    if not words_:
        raise UsageError("no command")
    for command in COMMANDS:
        if words_[0] in command.aliases:
            return command, words_[1:]
    group = sections().get(words_[0])
    if group is None:
        raise UsageError(f"unknown command: {words_[0]} (type 'help')")
    if len(words_) < 2:
        raise UsageError(f"{words_[0]}: say what to do: " + ", ".join(c.name for c in group))
    for command in group:
        if command.name == words_[1]:
            return command, words_[2:]
    raise UsageError(f"{words_[0]}: no command {words_[1]} (" + ", ".join(c.name for c in group) + ")")


def help_text(section: Optional[str] = None) -> str:
    groups = sections()
    if section is not None and section not in groups:
        raise UsageError(f"unknown command: {section}")
    chosen = [c for c in COMMANDS if section is None or c.section == section]
    lines = []
    for command in chosen:
        lines.append((f"{command.section} {command.name} {command.usage}".rstrip(), command.summary))
    width = max(len(left) for left, _ in lines)
    body = "\n".join(f"  {left.ljust(width)}  {right}" for left, right in lines)
    if section is not None:
        return body
    return (body + "\n\n"
            "  !shell" + " " * max(0, width - 6) + "  Open a shell; exit it to come back here\n"
            "  !COMMAND" + " " * max(0, width - 8) + "  Run one shell command\n"
            "  exit" + " " * max(0, width - 4) + "  Log out\n\n"
            "Add --json to any command for the API's own answer.")


def execute(client: Client, line_words: List[str]) -> str:
    as_json = "--json" in line_words
    line_words = [w for w in line_words if w != "--json"]
    command, args = find(line_words)
    data, text = command.run(client, args)
    return json.dumps(data, indent=2, sort_keys=True) if as_json else text


__all__ = ["ApiError", "COMMANDS", "UsageError", "execute", "find", "help_text", "sections"]
