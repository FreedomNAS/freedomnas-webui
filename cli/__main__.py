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

from cli import commands, shell
from cli.client import ApiError, Client, socket_path

HISTORY = ".fnas_cli_history"
EXIT_WORDS = {"exit", "quit", "logout"}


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

    def banner(self) -> str:
        try:
            info = self.client.get("/api/account/me")
            who = f"{info.get('username')} on {info.get('hostname') or self.host} ({info.get('edition') or 'FreedomNAS'})"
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
        before = line.split()
        if not before:
            options = sorted(set(commands.sections()) | {"help", "exit", "!shell"}
                             | {a for c in commands.COMMANDS for a in c.aliases})
        elif len(before) == 1 and before[0] in commands.sections():
            options = [c.name for c in commands.sections()[before[0]]]
        elif before[0] == "help" and len(before) == 1:
            options = sorted(commands.sections())
        else:
            options = ["--json"]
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
                print(commands.help_text(words[1] if len(words) > 1 else None))
            except commands.UsageError as exc:
                print(f"fnas-cli: {exc}", file=sys.stderr)
            return None
        run_one(self.client, words)
        return None

    def loop(self) -> int:
        self._readline()
        print(self.banner())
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


def run_one(client: Client, words: List[str]) -> int:
    try:
        print(commands.execute(client, words))
        return 0
    except commands.UsageError as exc:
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
            print(commands.help_text(args[1] if len(args) > 1 else None))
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
