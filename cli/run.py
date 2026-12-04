"""One command line: its arguments into a request, the answer into text."""

import json
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode

from cli import render
from cli.catalogue import Catalogue, Command, UsageError
from cli.client import Client

FLAGS = {"--json", "--yes", "-y"}


def value(text: str) -> Any:
    lowered = text.lower()
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    if lowered in ("null", "none"):
        return None
    if text[:1] in ("[", "{"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            pass
    return text


def split(args: List[str]) -> Tuple[List[str], Dict[str, Any]]:
    positional, named = [], {}
    for arg in args:
        key, sep, rest = arg.partition("=")
        if sep and key and key.replace("_", "").replace("-", "").isalnum():
            given = value(rest)
            if key in named:
                named[key] = (named[key] if isinstance(named[key], list) else [named[key]]) + [given]
            else:
                named[key] = given
        else:
            positional.append(arg)
    return positional, named


def request(command: Command, args: List[str]) -> Tuple[str, Optional[dict], Optional[str]]:
    """(url, JSON body or None, the filter value or None) for this command and its arguments."""
    positional, named = split(args)
    if len(positional) < len(command.params):
        raise UsageError(f"usage: {command.words} {command.usage()}")
    url = command.path
    for name, given in zip(command.params, positional):
        url = url.replace("{" + name + "}", quote(given, safe=""), 1)
    extra = positional[len(command.params):]
    narrow = None
    if extra and command.hint.get("filter") and len(extra) == 1:
        narrow = extra[0]
    elif extra:
        raise UsageError(f"unexpected argument: {extra[0]} (usage: {command.words} {command.usage()})")
    query = {k: v for k, v in named.items() if k in command.query}
    body = {k: v for k, v in named.items() if k not in command.query}
    if body and not command.body:
        raise UsageError(f"{command.words} takes no {', '.join(sorted(body))}")
    if query:
        url += "?" + urlencode({k: json.dumps(v) if isinstance(v, bool) else v for k, v in query.items()})
    return url, (body if command.body else None), narrow


def execute(client: Client, catalogue: Catalogue, words: List[str],
            ask: Optional[Callable[[str], bool]] = None) -> str:
    flags = {w for w in words if w in FLAGS}
    words = [w for w in words if w not in FLAGS]
    command, args = catalogue.find(words)
    url, body, narrow = request(command, args)
    if command.confirm and not flags & {"--yes", "-y"}:
        question = f"{command.method} {url}" + (f" {json.dumps(body)}" if body else "")
        if ask is None or not ask(f"{command.words}: {question}"):
            raise UsageError("not done (add --yes to run it without asking)")
    data = render.narrow(client.request(command.method, url, body), command.hint, narrow)
    if "--json" in flags:
        return json.dumps(data, indent=2, sort_keys=True)
    return render.render(data, command.hint)
