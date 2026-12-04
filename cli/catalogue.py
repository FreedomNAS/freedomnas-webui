"""
fnas-cli's commands, made from the WebUI's OpenAPI schema: the WebUI's own
routes and those of every community module it loaded.

Each /api/<section>/... route is `<section> <name>`, its name the route's
function with the words that repeat the section left out (`list_users`
under users is `users list`, `pool_status` under storage stays
`storage pool-status`). A route's `x-fnas-cli` (api/cli_hints.py) adds
short aliases, hides it, or says how its answer is printed.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

HINT = "x-fnas-cli"
METHODS = ("get", "post", "put", "patch", "delete")
PREFIX = "/api/"


class UsageError(Exception):
    pass


@dataclass
class Command:
    section: str
    name: str
    method: str
    path: str
    params: List[str]
    query: List[str]
    body: bool
    summary: str
    description: str
    hint: dict
    aliases: List[str] = field(default_factory=list)

    @property
    def words(self) -> str:
        return f"{self.section} {self.name}"

    @property
    def confirm(self) -> bool:
        return self.method == "DELETE" or bool(self.hint.get("confirm"))

    def usage(self) -> str:
        parts = [p.upper() for p in self.params]
        if self.hint.get("filter"):
            parts.append(f"[{self.hint['filter'].upper()}]")
        if self.body or self.query:
            parts.append("[key=value ...]")
        return " ".join(parts)


def function_name(path: str, method: str, operation: dict) -> str:
    """The route's function: FastAPI's operationId is <function><path as \\w>_<method>."""
    suffix = re.sub(r"\W", "_", path) + "_" + method
    operation_id = operation.get("operationId") or ""
    if operation_id.endswith(suffix) and len(operation_id) > len(suffix):
        return operation_id[:-len(suffix)]
    summary = operation.get("summary") or ""
    return re.sub(r"\W+", "_", summary.strip().lower()) or method


def short_name(section: str, function: str) -> str:
    parts = function.split("_")
    singular = section[:-1] if section.endswith("s") else section
    kept = [w for w in parts if w not in (section, singular)]
    return "-".join(kept or parts)


def _first_paragraph(text: str) -> str:
    return " ".join(text.strip().split("\n\n")[0].split()) if text else ""


def _aliases(hint: dict) -> List[str]:
    alias = hint.get("alias") or []
    return [alias] if isinstance(alias, str) else [a for a in alias if isinstance(a, str)]


class Catalogue:
    def __init__(self, commands: List[Command]):
        self.commands = commands
        self.aliases: Dict[Tuple[str, ...], Command] = {}
        for command in commands:
            for alias in command.aliases:
                self.aliases.setdefault(tuple(alias.split()), command)

    @classmethod
    def from_openapi(cls, schema: dict) -> "Catalogue":
        found = []
        for path, item in sorted((schema.get("paths") or {}).items()):
            if not path.startswith(PREFIX):
                continue
            section = path[len(PREFIX):].split("/", 1)[0]
            if not section or "{" in section:
                continue
            for method in METHODS:
                operation = item.get(method)
                if not isinstance(operation, dict):
                    continue
                hint = operation.get(HINT) or {}
                if not isinstance(hint, dict) or hint.get("hidden"):
                    continue
                parameters = operation.get("parameters") or []
                order = re.findall(r"{(\w+)", path)
                found.append(Command(
                    section=section,
                    name=function_name(path, method, operation),
                    method=method.upper(),
                    path=path,
                    params=[p for p in order if any(x.get("name") == p and x.get("in") == "path" for x in parameters)],
                    query=[p["name"] for p in parameters if p.get("in") == "query"],
                    body="requestBody" in operation,
                    summary=hint.get("summary") or _first_paragraph(operation.get("description") or "")
                    or operation.get("summary") or "",
                    description=(operation.get("description") or "").strip(),
                    hint=hint,
                    aliases=_aliases(hint),
                ))
        return cls(_named(found))

    def sections(self) -> Dict[str, List[Command]]:
        grouped: Dict[str, List[Command]] = {}
        for command in self.commands:
            grouped.setdefault(command.section, []).append(command)
        return grouped

    def find(self, words: List[str]) -> Tuple[Command, List[str]]:
        if not words:
            raise UsageError("no command")
        for size in range(len(words), 0, -1):
            command = self.aliases.get(tuple(words[:size]))
            if command is not None:
                return command, words[size:]
        group = self.sections().get(words[0])
        if group is None:
            raise UsageError(f"unknown command: {words[0]} (type 'help')")
        names = ", ".join(c.name for c in group)
        if len(words) < 2:
            raise UsageError(f"{words[0]}: say what to do: {names}")
        for command in group:
            if command.name == words[1]:
                return command, words[2:]
        raise UsageError(f"{words[0]}: no command {words[1]} (type 'help {words[0]}')")


def _named(commands: List[Command]) -> List[Command]:
    """Short names where they stay unique in their section, the whole function name where not."""
    shorts: Dict[Tuple[str, str], int] = {}
    for command in commands:
        key = (command.section, short_name(command.section, command.name))
        shorts[key] = shorts.get(key, 0) + 1
    for command in commands:
        short = short_name(command.section, command.name)
        command.name = short if shorts[(command.section, short)] == 1 else command.name.replace("_", "-")
    seen: Dict[Tuple[str, str], int] = {}
    for command in commands:
        key = (command.section, command.name)
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            command.name = f"{command.name}-{command.method.lower()}"
    return commands


BUILTINS = [
    ("!shell", "Open a shell; exit it to come back here"),
    ("!COMMAND", "Run one shell command"),
    ("help SECTION", "The commands of one section"),
    ("help COMMAND", "One command in full"),
    ("exit", "Log out"),
]


def _columns(lines: List[Tuple[str, str]]) -> str:
    width = max(len(left) for left, _ in lines)
    return "\n".join(f"  {left.ljust(width)}  {right}".rstrip() for left, right in lines)


def help_text(catalogue: Optional["Catalogue"], words: Optional[List[str]] = None) -> str:
    words = words or []
    if catalogue is None:
        return ("The commands come from the WebUI, which is not answering.\n\n" + _columns(BUILTINS))
    if not words:
        shortcuts = sorted((alias, c) for c in catalogue.commands for alias in c.aliases)
        lines = ["Shortcuts:", _columns([(f"{a} {c.usage()}".rstrip(), c.summary) for a, c in shortcuts]),
                 "", "Sections (help SECTION lists their commands):",
                 _columns([(s, f"{len(cs)} commands") for s, cs in sorted(catalogue.sections().items())]),
                 "", _columns(BUILTINS), "",
                 "Arguments: values in CAPITALS go in order; key=value sets anything else "
                 "(true/false, numbers, JSON lists; repeat a key for a list).",
                 "Add --json for the API's own answer, --yes to skip the question before a change."]
        return "\n".join(lines)
    group = catalogue.sections().get(words[0])
    if group is not None and len(words) == 1:
        return _columns([(f"{c.words} {c.usage()}".rstrip(), c.summary) for c in group])
    command, _ = catalogue.find(words)
    lines = [f"{command.words} {command.usage()}".rstrip()]
    if command.aliases:
        lines.append("also: " + ", ".join(command.aliases))
    lines.append(f"{command.method} {command.path}")
    if command.query:
        lines.append("options: " + ", ".join(f"{q}=" for q in command.query))
    if command.description:
        lines += ["", command.description]
    elif command.summary:
        lines += ["", command.summary]
    return "\n".join(lines)
