"""The edition's own shell, behind fnas-cli."""

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import List

LAST_RESORT = "/bin/sh"


def real_shell(engine=None) -> str:
    """users.login_shell from the profile; POSIX sh when the profile cannot be read."""
    try:
        if engine is None:
            from freedomnas.engine import get_engine
            engine = get_engine()
        shell = engine.get_profile_value("users", "login_shell") or ""
    except Exception:
        shell = ""
    if not shell or not os.access(shell, os.X_OK) or Path(shell).name == "fnas-cli":
        return LAST_RESORT
    return shell


def _argv0(shell: str, login: bool) -> str:
    return ("-" if login else "") + Path(shell).name


def replace_with(shell: str, args: List[str], login: bool) -> None:
    """Become the shell: what sshd runs for scp, sftp, rsync and `ssh host command`."""
    os.environ["SHELL"] = shell
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(shell, [_argv0(shell, login), *args])


def _default_sigint() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def run(shell: str, args: List[str], login: bool = False) -> int:
    """The shell as a child, fnas-cli waiting for it to end."""
    env = {**os.environ, "SHELL": shell}
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return subprocess.call([_argv0(shell, login), *args], executable=shell, env=env,
                               preexec_fn=_default_sigint)
    finally:
        signal.signal(signal.SIGINT, previous)
