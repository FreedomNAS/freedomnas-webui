"""
fnas-cli entry point.

    fnas-cli                    interactive, the administrators' login shell
    fnas-cli pool list          one command, then exit
    fnas-cli -c 'COMMAND'       the edition's shell runs COMMAND (sshd, su -c)

Without a terminal and without a command, standard input goes to the
edition's shell too: that is how `ssh host < script` and rsync-style tools
reach it.
"""

import os
import shlex
import socket
import sys
import traceback
from pathlib import Path
from typing import List, Optional

from cli import run, shell
from cli.catalogue import Catalogue, UsageError, help_text
from cli.client import ApiError, Client, socket_path

HISTORY = ".fnas_cli_history"
EXIT_WORDS = {"exit", "quit", "logout"}


def load(client: Client) -> Catalogue:
    return Catalogue.from_openapi(client.get("/openapi.json"))


def ask(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"{question}\nGo ahead? [y/N] ").strip().lower() in ("y", "yes", "s", "si", "sì")
    except EOFError:
        return False


def _engine():
    try:
        from freedomnas.engine import get_engine
        return get_engine()
    except Exception:
        return None


class Repl:
    def __init__(self, client: Client, real_shell: str, login: bool):
        self.client = client
        self.real_shell = real_shell
        self.login = login
        self.user = _username()
        self.host = socket.gethostname().split(".")[0]
        self.catalogue: Optional[Catalogue] = None

    def commands(self) -> Optional[Catalogue]:
        if self.catalogue is None:
            try:
                self.catalogue = load(self.client)
            except ApiError:
                return None
        return self.catalogue

    def banner(self) -> str:
        try:
            info = self.client.get("/api/account/me")
            host = info.get("hostname") or self.host
            who = f"{info.get('username')} on {host} ({info.get('edition') or 'FreedomNAS'})"
            note = "" if info.get("admin") else "\nYou are not an administrator: most commands will be refused."
        except ApiError as exc:
            who = f"{self.user} on {self.host}"
            note = f"\n{exc.detail}\nType !shell for a shell."
        return (f"FreedomNAS CLI: {who}\n"
                f"Type 'help' for the commands, '!shell' for a shell, 'exit' to log out.{note}")

    def prompt(self) -> str:
        return f"fnas {self.user}@{self.host}> "

    def complete(self, text: str, state: int) -> Optional[str]:
        import readline
        line = readline.get_line_buffer()[:readline.get_begidx()]
        options = completions(self.catalogue, line.split())
        matches = [o for o in options if o.startswith(text)]
        return matches[state] + " " if state < len(matches) else None

    def _readline(self) -> None:
        try:
            import readline
        except ImportError:
            return
        readline.set_completer(self.complete)
        readline.set_completer_delims(" \t")
        readline.parse_and_bind("tab: complete")
        history = Path.home() / HISTORY
        try:
            readline.read_history_file(history)
        except OSError:
            pass
        import atexit
        atexit.register(_save_history, readline, history)

    def handle(self, line: str) -> Optional[int]:
        """One line typed at the prompt; an exit code when the session is over."""
        line = line.strip()
        if not line or line.startswith("#"):
            return None
        if line.startswith("!"):
            rest = line[1:].strip()
            if rest in ("", "shell"):
                print(f"Opening {self.real_shell}: type exit to come back to fnas-cli.")
                shell.run(self.real_shell, [], login=True)
            else:
                shell.run(self.real_shell, ["-c", rest])
            return None
        try:
            words = shlex.split(line)
        except ValueError as exc:
            print(f"fnas-cli: {exc}", file=sys.stderr)
            return None
        if words[0] in EXIT_WORDS:
            return 0
        if words[0] in ("help", "?"):
            try:
                print(help_text(self.commands(), words[1:]))
            except UsageError as exc:
                print(f"fnas-cli: {exc}", file=sys.stderr)
            return None
        run_one(self.client, words, self.commands())
        return None

    def loop(self) -> int:
        self._readline()
        print(self.banner())
        self.commands()
        while True:
            try:
                line = input(self.prompt())
            except EOFError:
                print()
                return 0
            except KeyboardInterrupt:
                print()
                continue
            try:
                code = self.handle(line)
            except KeyboardInterrupt:
                print()
                continue
            if code is not None:
                return code


def _save_history(readline, history: Path) -> None:
    try:
        readline.set_history_length(1000)
        readline.write_history_file(history)
    except OSError:
        pass


def _username() -> str:
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError):
        return str(os.getuid())


def completions(catalogue: Optional[Catalogue], before: List[str]) -> List[str]:
    builtins = {"help", "exit", "!shell"}
    if catalogue is None:
        return sorted(builtins) if not before else []
    sections = catalogue.sections()
    aliases = [a for a in catalogue.aliases]
    if not before:
        return sorted(builtins | set(sections) | {a[0] for a in aliases})
    if before[0] == "help":
        return sorted(sections) if len(before) == 1 else (
            [c.name for c in sections.get(before[1], [])] if len(before) == 2 else [])
    found = {a[len(before)] for a in aliases if len(a) > len(before) and list(a[:len(before)]) == before}
    if len(before) == 1 and before[0] in sections:
        found |= {c.name for c in sections[before[0]]}
    return sorted(found) or ["--json", "--yes"]


def run_one(client: Client, words: List[str], catalogue: Optional[Catalogue] = None) -> int:
    try:
        if catalogue is None:
            catalogue = load(client)
        print(run.execute(client, catalogue, words, ask))
        return 0
    except UsageError as exc:
        print(f"fnas-cli: {exc}", file=sys.stderr)
        return 2
    except ApiError as exc:
        if exc.status == 403:
            print("fnas-cli: only administrators may do this", file=sys.stderr)
        else:
            print(f"fnas-cli: {exc.detail}", file=sys.stderr)
        return 1


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args = argv[1:]
    if args[:1] in (["-l"], ["--login"]):
        args = args[1:]
    login = not args
    engine = _engine()
    real = shell.real_shell(engine)
    if args[:1] == ["-c"] or (not args and not sys.stdin.isatty()):
        shell.replace_with(real, args, login)
    try:
        client = Client(socket_path(engine))
    except Exception as exc:
        print(f"fnas-cli: cannot find the WebUI's socket ({exc})", file=sys.stderr)
        if args:
            return 1
        shell.replace_with(real, [], login)
    if args:
        if args[0] in ("-h", "--help", "help"):
            try:
                catalogue = load(client)
            except ApiError:
                catalogue = None
            try:
                print(help_text(catalogue, args[1:]))
            except UsageError as exc:
                print(f"fnas-cli: {exc}", file=sys.stderr)
                return 2
            return 0
        return run_one(client, args)
    try:
        return Repl(client, real, login).loop()
    except Exception:
        traceback.print_exc()
        print(f"fnas-cli stopped on an error: opening {real}.", file=sys.stderr)
        shell.replace_with(real, [], login)
    return 1


if __name__ == "__main__":
    sys.exit(main())
