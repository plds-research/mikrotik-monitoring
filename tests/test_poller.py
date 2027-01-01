"""A poll that hangs on the router."""

import subprocess
import time

import pytest

from routeros_ssh_exporter.poller import Poller

# Hangs for up to 10 s, or until the close command creates the file $1.
HANG = 'i=0; while [ ! -e "$1" ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done'


@pytest.mark.parametrize("signals_denied", [False, True])
def test_hung_poll_is_reported_down(tmp_path, monkeypatch, signals_denied):
    closed = tmp_path / "closed"

    if signals_denied:
        # What AppArmor's containers-default profile answers on Debian 13.
        def denied(*_):
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(subprocess.Popen, "send_signal", denied)

    poller = Poller(["sh", "-c", HANG, "sh", str(closed)], ["touch", str(closed)], timeout=0.5)
    started = time.monotonic()
    text, error = poller.poll()

    assert time.monotonic() - started < 3
    assert "timed out" in error
    assert "routeros_ssh_up 0.0" in text
    assert closed.exists() == signals_denied
