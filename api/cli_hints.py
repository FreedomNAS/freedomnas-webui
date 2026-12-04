"""
How a route shows up in fnas-cli, kept with the route itself.

fnas-cli builds its commands from the OpenAPI schema: every /api/ route is a
command named after its function. A route may add, under `x-fnas-cli`:

    alias    short names: "pool list", or a list of them
    summary  the help line, when the docstring's first paragraph is not one
    hidden   true: not a command (first-run and restore routes)
    confirm  true: asks before running (DELETE always asks)
    rows     the key of the answer holding the list to print as a table
    columns  [[header, key, format], ...] for that table; key may be dotted
    pairs    [[label, key, format], ...] printed above the table, or alone
    tree     {"children": [key at depth 0, key below], "label": [keys]}:
             the rows' nested lists, indented in the `_label` column
    filter   a key of the rows: one more argument narrows them to those
             whose value is it, or a dataset or snapshot under it

Formats: size, percent, when, yesno, flag, words, addresses.
Community modules use it the same way: `openapi_extra=cli(...)`.
"""

KEY = "x-fnas-cli"


def cli(**hint) -> dict:
    return {KEY: hint}

HIDDEN = cli(hidden=True)
