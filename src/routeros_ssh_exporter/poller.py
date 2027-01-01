"""Running the script on the router over a persistent OpenSSH connection."""

from __future__ import annotations

import os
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


def close_command(target: SshTarget) -> list[str]:
    """The ssh command line that closes the shared connection."""
    return ["ssh", "-o", f"ControlPath={target.control_path}", "-O", "exit", target.host]


class Poller:
    """Polls one router on demand, one poll at a time."""

    def __init__(self, command: list[str], close: list[str], timeout: float):
        self.command = command
        self.close = close
        self.timeout = timeout

        # Concurrent scrapes queue instead of opening more channels.
        self.lock = threading.Lock()

    def _stop(self, process: subprocess.Popen) -> None:
        """End a hung ssh without ever waiting long for it."""
        try:
            process.kill()
        except PermissionError:
            # AppArmor can deny signals even between processes of one container
            # (Debian 13, podman with crun).  Closing the shared connection over
            # its control socket needs no signal.
            subprocess.Popen(
                self.close,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass

        process.stdout.close()
        process.stderr.close()

    @staticmethod
    def _reap() -> None:
        """Collect ended children: as PID 1 we also inherit the ssh masters."""
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass

    def _run(self) -> tuple[Samples | None, str | None]:
        """Run the script once: (samples, None) or (None, error)."""
        self._reap()
        process = subprocess.Popen(
            self.command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        try:
            stdout, stderr = process.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self._stop(process)
            return None, f"poll timed out after {self.timeout:g} s"

        if process.returncode != 0:
            return None, stderr.strip() or f"ssh exit {process.returncode}"

        try:
            return parse(stdout), None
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
