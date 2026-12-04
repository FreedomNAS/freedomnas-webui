"""Turning an API answer into text: tables, label/value pairs, or what a route asks for (x-fnas-cli)."""

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence

PREFERRED = ("name", "id", "username", "ifname", "logical_name")


def size(value: Any) -> str:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return words(value)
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


def flag(value: Any) -> str:
    return "yes" if value else "no"


def when(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    return words(value)


def percent(value: Any) -> str:
    return "" if value is None else f"{value}%"


def words(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return yes_no(value)
    if isinstance(value, (list, tuple)):
        return ", ".join(words(v) for v in value)
    if isinstance(value, dict):
        return " ".join(f"{k}={words(v)}" for k, v in value.items() if v not in (None, "", [], {}))
    return str(value)


def addresses(value: Any) -> str:
    """ip -j style addr_info: the addresses with their prefix, link-local ones left out."""
    found = []
    for entry in value or []:
        local = entry.get("local") if isinstance(entry, dict) else None
        if not local or entry.get("scope") == "link" or local.lower().startswith("fe80:"):
            continue
        found.append(f"{local}/{entry.get('prefixlen')}" if entry.get("prefixlen") is not None else local)
    return ", ".join(found)


FORMATS: Dict[str, Callable[[Any], str]] = {
    "size": size, "percent": percent, "when": when, "yesno": yes_no, "flag": flag,
    "words": words, "addresses": addresses,
}


def lookup(row: Any, key: str) -> Any:
    value = row
    for part in key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _format(name: Optional[str]) -> Callable[[Any], str]:
    return FORMATS.get(name or "words", words)


def _scalar(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return all(not isinstance(v, (dict, list, tuple)) for v in value)
    return not isinstance(value, dict)


def auto_columns(rows: Sequence[dict]) -> List[list]:
    keys: List[str] = []
    for row in rows:
        for key, value in row.items():
            if key not in keys and _scalar(value):
                keys.append(key)
    keys.sort(key=lambda k: PREFERRED.index(k) if k in PREFERRED else len(PREFERRED))
    return [[k.replace("_", " "), k, "words"] for k in keys]


def table(rows: Sequence[Any], columns: Sequence[Sequence[str]]) -> str:
    if not rows:
        return "(none)"
    if not all(isinstance(r, dict) for r in rows):
        return "\n".join(words(r) for r in rows)
    cells = [[_format(c[2] if len(c) > 2 else None)(lookup(row, c[1])) for c in columns] for row in rows]
    heads = [c[0] for c in columns]
    widths = [max(len(h), *(len(cell[i]) for cell in cells)) for i, h in enumerate(heads)]
    lines = ["  ".join(h.upper().ljust(w) for h, w in zip(heads, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(cell, widths)).rstrip() for cell in cells]
    return "\n".join(lines)


def pairs(data: dict, spec: Optional[Sequence[Sequence[str]]] = None) -> str:
    if spec is None:
        spec = [[k.replace("_", " "), k, "words"] for k in data]
    shown = [(s[0], _format(s[2] if len(s) > 2 else None)(lookup(data, s[1]))) for s in spec]
    shown = [(label, text) for label, text in shown if text != ""]
    if not shown:
        return ""
    width = max(len(label) for label, _ in shown)
    return "\n".join(f"{label.ljust(width)}  {text}" for label, text in shown)


def _only_list(data: dict) -> Optional[str]:
    found = [k for k, v in data.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
    if len(found) == 1:
        return found[0]
    empty = [k for k, v in data.items() if isinstance(v, list)]
    return empty[0] if not found and len(empty) == 1 else None


def _flatten(rows: List[dict], tree: dict, depth: int = 0) -> List[dict]:
    children = tree.get("children") or []
    labels = tree.get("label") or ["name"]
    key = children[min(depth, len(children) - 1)] if children else None
    flat = []
    for row in rows:
        label = next((str(row[k]) for k in labels if row.get(k)), "")
        flat.append({**row, "_label": "  " * depth + label})
        if key and isinstance(row.get(key), list):
            flat += _flatten(row[key], tree, depth + 1)
    return flat


def narrow(data: Any, hint: dict, value: Optional[str]) -> Any:
    """Keep the rows whose filter key is value, or a dataset or snapshot under it."""
    key, rows_key = hint.get("filter"), hint.get("rows")
    if value is None or not key or not isinstance(data, dict) or not isinstance(data.get(rows_key), list):
        return data

    def under(text: Any) -> bool:
        text = str(text or "")
        return text == value or text.startswith(value + "/") or text.startswith(value + "@")
    return {**data, rows_key: [r for r in data[rows_key] if under(lookup(r, key))]}


def render(data: Any, hint: Optional[dict] = None) -> str:
    hint = hint or {}
    if data is None:
        return "Done."
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        return table(data, hint.get("columns") or auto_columns([r for r in data if isinstance(r, dict)]))
    if not isinstance(data, dict):
        return str(data)
    rows_key = hint.get("rows") or _only_list(data)
    if rows_key is None or not isinstance(data.get(rows_key), list):
        return pairs(data, hint.get("pairs")) or "(nothing)"
    rows = data[rows_key]
    if hint.get("tree"):
        rows = _flatten(rows, hint["tree"])
    parts = []
    if hint.get("pairs"):
        parts.append(pairs(data, hint["pairs"]))
    else:
        rest = {k: v for k, v in data.items() if k != rows_key and _scalar(v)}
        parts.append(pairs(rest) if rest else "")
    if rows:
        parts.append(table(rows, hint.get("columns") or auto_columns(rows)))
    else:
        parts.append(f"{rows_key.replace('_', ' ')}: none")
    return "\n\n".join(p for p in parts if p)
