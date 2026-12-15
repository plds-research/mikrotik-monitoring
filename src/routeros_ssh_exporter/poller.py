"""Running the script on the router over a persistent OpenSSH connection."""

from __future__ import annotations

import subprocess
import threading
import time
from typing import NamedTuple

from .collect import parse
from .metrics import Samples, render


class SshTarget(NamedTuple):
    host: str
    port: int
    user: str
    identity: str
    known_hosts: str
    control_path: str


def ssh_command(target: SshTarget, script: str) -> list[str]:
    """The ssh command line that runs the script once.

    ControlMaster keeps one login open for as long as the master lives; each
    poll is a new channel on it.  A changed host key fails the poll, it is
    never accepted silently.
    """
    options = {
        "IdentitiesOnly": "yes",
        "BatchMode": "yes",
        "UserKnownHostsFile": target.known_hosts,
        "StrictHostKeyChecking": "yes",
        "ControlPath": target.control_path,
        "ControlMaster": "auto",
        "ControlPersist": "yes",
        "ServerAliveInterval": "10",
        "ServerAliveCountMax": "3",
        "ConnectTimeout": "5",
    }

    command = ["ssh", "-T", "-i", target.identity, "-l", target.user, "-p", str(target.port)]
    for name, value in options.items():
        command += ["-o", f"{name}={value}"]

    return command + [target.host, script]


class Poller:
    """Polls one router on demand, one poll at a time."""

    def __init__(self, command: list[str], timeout: float):
        self.command = command
        self.timeout = timeout

        # Concurrent scrapes queue instead of opening more channels.
        self.lock = threading.Lock()

    def _run(self) -> tuple[Samples | None, str | None]:
        """Run the script once: (samples, None) or (None, error)."""
        try:
            done = subprocess.run(self.command, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired as error:
            return None, str(error)

        if done.returncode != 0:
            return None, done.stderr.strip() or f"ssh exit {done.returncode}"

        try:
            return parse(done.stdout), None
        except ValueError as error:
            return None, str(error)

    def poll(self) -> tuple[str, str | None]:
        """One poll: (metrics text, error or None)."""
        with self.lock:
            started = time.monotonic()
            samples, error = self._run()
            elapsed = time.monotonic() - started

        out = Samples()
        out.add("routeros_ssh_up", 1 if error is None else 0)
        out.add("routeros_ssh_poll_seconds", elapsed)

        return render(out + (samples or [])), error
