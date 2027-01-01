"""Command line and HTTP server: one exporter process per router.

    routeros-ssh-exporter --target 192.0.2.1 --user monitoring \\
        --identity /etc/routeros-ssh-exporter/id_ed25519 \\
        --known-hosts /etc/routeros-ssh-exporter/known_hosts --listen 0.0.0.0:9436

Each scrape of /metrics runs one batched, read-only RouterOS script over a
persistent SSH connection.  A failed poll answers HTTP 503.
"""

from __future__ import annotations

import argparse
import http.server
import os

from . import __version__
from .poller import Poller, SshTarget, close_command, ssh_command
from .script import build_script


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="routeros-ssh-exporter",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    parser.add_argument("--target", required=True, help="router address or name")
    parser.add_argument("--port", type=int, default=22, help="router SSH port (default 22)")
    parser.add_argument("--user", required=True, help="RouterOS account")
    parser.add_argument("--identity", required=True, help="SSH private key")
    parser.add_argument("--known-hosts", required=True, help="file with the router's pinned host key")
    parser.add_argument(
        "--control-path",
        default=os.path.join(os.environ.get("RUNTIME_DIRECTORY", "/tmp"), "ssh-%C"),
        help="ControlMaster socket (default $RUNTIME_DIRECTORY/ssh-%%C or /tmp/ssh-%%C)",
    )

    parser.add_argument(
        "--listen", default="127.0.0.1:9436",
        help="HTTP address (default 127.0.0.1:9436; [::1]:9436 for IPv6)",
    )
    # Below a 25 s scrape_timeout: a hung poll reports routeros_ssh_up 0
    # instead of failing the whole scrape.  A router with full views needs
    # seconds per poll while its routing process recalculates.
    parser.add_argument(
        "--timeout", type=float, default=20,
        help="seconds per poll; keep it below the scrape timeout (default 20)",
    )
    parser.add_argument(
        "--count-advertised", metavar="REGEX",
        help="count advertised routes only for BGP sessions whose name (connection-N) "
             "matches this RouterOS regex; default: every session",
    )

    return parser.parse_args(argv)


def make_handler(poller: Poller) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] != "/metrics":
                self.send_error(404)
                return

            body, error = poller.poll()
            if error:
                self.log_message("poll failed: %s", error)

            # As snmp_exporter does: a failed poll is a failed scrape, so
            # `up` means "router polled" for every consumer.
            data = body.encode()
            self.send_response(200 if error is None else 503)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_request(self, code="-", size="-"):
            pass

    return Handler


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    target = SshTarget(
        host=args.target,
        port=args.port,
        user=args.user,
        identity=args.identity,
        known_hosts=args.known_hosts,
        control_path=args.control_path,
    )
    script = build_script(args.count_advertised)
    poller = Poller(ssh_command(target, script), close_command(target), timeout=args.timeout)

    host, port = args.listen.rsplit(":", 1)
    server = http.server.ThreadingHTTPServer((host.strip("[]"), int(port)), make_handler(poller))
    server.serve_forever()
