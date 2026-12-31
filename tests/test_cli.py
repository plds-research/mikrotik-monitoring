"""The SSH command line and the HTTP endpoint."""

import http.client
import threading
from http.server import ThreadingHTTPServer

import pytest

from routeros_ssh_exporter.cli import make_handler, parse_args
from routeros_ssh_exporter.poller import Poller, SshTarget, ssh_command

TARGET = SshTarget(
    host="192.0.2.1",
    port=2222,
    user="monitoring",
    identity="/keys/id_ed25519",
    known_hosts="/keys/known_hosts",
    control_path="/run/ssh-%C",
)


def test_ssh_command_pins_the_host_key_and_multiplexes():
    command = ssh_command(TARGET, "SCRIPT")

    assert command[:8] == ["ssh", "-T", "-i", "/keys/id_ed25519", "-l", "monitoring", "-p", "2222"]
    assert command[-2:] == ["192.0.2.1", "SCRIPT"]

    options = command[9:-2:2]
    assert "StrictHostKeyChecking=yes" in options
    assert "UserKnownHostsFile=/keys/known_hosts" in options
    assert "BatchMode=yes" in options
    assert "ControlMaster=auto" in options
    assert "ControlPath=/run/ssh-%C" in options


def test_defaults():
    args = parse_args(["--target", "r1", "--user", "u", "--identity", "k", "--known-hosts", "kh"])

    assert args.port == 22
    assert args.listen == "127.0.0.1:9436"
    assert args.timeout == 20
    assert args.count_advertised is None


class FakePoller(Poller):
    def __init__(self, error):
        self.error = error

    def poll(self):
        return "routeros_ssh_up 0.0\n", self.error


@pytest.fixture
def serve():
    servers = []

    def start(poller):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(poller))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)

    yield start

    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("error, status", [(None, 200), ("ssh exit 255", 503)])
def test_failed_poll_is_a_failed_scrape(serve, error, status):
    connection = serve(FakePoller(error))

    connection.request("GET", "/metrics")
    response = connection.getresponse()

    assert response.status == status
    assert response.read() == b"routeros_ssh_up 0.0\n"


def test_other_paths_are_not_found(serve):
    connection = serve(FakePoller(None))

    connection.request("GET", "/")
    assert connection.getresponse().status == 404
