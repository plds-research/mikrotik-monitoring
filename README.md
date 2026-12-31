# mikrotik-monitoring

Monitoring for MikroTik RouterOS 7 routers with Prometheus:

- **`routeros-ssh-exporter`**, a Prometheus exporter that polls a router over
  **read-only SSH**. It does not use SNMP or the REST API.
- A read-only RouterOS account to poll with (RouterOS script and Ansible).
- Alert rules with unit tests, and a Grafana dashboard.
- Podman Quadlet and systemd units to run one exporter per router.

Status: **experimental**. The first public version is v0.1.0. It has run on a
CCR1036 (RouterOS 7.25) since December 2026, but command-line options, metric
names and examples may still change between versions, and there is no
production support. See [Releases](#releases) to verify a download.

## How the exporter works

Each scrape of `/metrics` runs **one batched RouterOS script** over a persistent,
multiplexed OpenSSH connection (`ControlMaster`). The router sees a single login
for as long as the master connection lives, and each poll opens a new channel on
it. The script reads only menus whose size grows with the number of objects
(resources, CPUs, health, interfaces, route origins, OSPF neighbours, BGP
connections and sessions). **It never lists the routing table**, so a poll costs
the same with 10 routes or with 2 million.

- Python 3.9 or later, standard library only, plus the OpenSSH client.
- One exporter process per router, polling on demand (no background loop).
- A failed poll answers HTTP 503, so `up == 0` in Prometheus means the router
  was not polled.
- Typical poll time is 0.4–0.8 s on a CCR1036 holding about 270k IPv4 and 47k
  IPv6 paths, and 0.9–1.7 s on the same router with two full views (about
  3 million paths in all).

## Why not SNMP / REST / API?

- **SNMP** on RouterOS 7 has no BGP prefix counts, no IPv6 BGP, no OSPFv3 and no
  per-origin route counts. Walking the route tables is slow and expensive.
- **REST** (`/rest`) goes through the web server, and on smaller boxes it is
  slow and visibly loads the CPU.
- **SSH** with one script per scrape gives you everything the CLI can read, at a
  fixed, small cost.

## Metrics

Series names reuse existing conventions, so dashboards and alerts written for
node_exporter, snmp_exporter (`routeros` modules) or bird_exporter mostly work
as they are:

| Metric | Labels | Meaning |
|---|---|---|
| `routeros_ssh_up`, `routeros_ssh_poll_seconds` | | poll succeeded; poll wall time |
| `routeros_system_uptime_ticks` | | uptime, 1/100 s (as `sysUpTime`) |
| `routeros_storage_{size,used}_units`, `routeros_storage_allocation_unit_bytes` | `storage_index` (`65536` RAM, `131072` disk) | HOST-RESOURCES layout, 1 KiB units |
| `node_cpu_load_percent` | `cpu` (1-based) | per-core load |
| `routeros_sensor_value` | `sensor` | numeric `/system/health` values (temperatures, fan rpm, voltages) |
| `routeros_health_ok` | `sensor` | state-type health values (`psu1-state`, `fan-state`): 1 = ok |
| `node_network_{receive,transmit}_{bytes,errs,drop}_total` | `device` | interface counters |
| `routeros_if_hc_{receive,transmit}_packets_total` | `device` | packet counters |
| `node_network_mtu_bytes`, `node_network_info` | `device`, `operstate` | MTU; identity |
| `routeros_if_oper_status`, `routeros_if_admin_status` | `device` | IF-MIB numbering: 1 up/enabled, 2 down/disabled |
| `routeros_routes` | `origin`, `family` | paths in the RIB per route origin (`/routing/stats/origin`) |
| `routeros_ipv4_route_entries`, `routeros_ipv6_route_entries` | | all paths per family |
| `routeros_ospf_neighbor_state` | `ospf_instance`, `interface`, `neighbor` | OSPF-MIB numbering, 8 = Full; OSPFv2 and v3 |
| `routeros_bgp_connection_enabled` | `connection` | 1 unless the connection is disabled |
| `routeros_bgp_session_up`, `_uptime_seconds`, `_prefixes_received`, `_messages_{received,sent}_total` | `session`, `connection`, `remote_as`, `afi` | per BGP session |
| `bird_protocol_up` | `name`, `proto`, `asn`, `ip_version`, `family`, `state` | bird_exporter-shaped: `state="Established"` (1), `"Down"` (enabled, not established, 0); no `state` = disabled (0) |
| `bird_protocol_prefix_export_count` | as above | routes advertised to the peer, after the export filter |

The `bird_*` series let one dashboard or alert cover BIRD and RouterOS routers
in a mixed network. `name` is the RouterOS BGP connection name; use
`metric_relabel_configs` if you want to map it onto your BIRD naming.

OSPF neighbours use the label `ospf_instance`, not `instance`, because
`instance` is the scrape target's own label.

## Advertised-route count and `--count-advertised`

`bird_protocol_prefix_export_count` is the number of routes advertised to the
peer, after the export filter.

- By default the exporter walks `/routing/bgp/advertisements` **once per
  poll** and counts the entries per peer. That costs about as much as the
  advertisements themselves: on a CCR1036 that advertises a handful of
  prefixes to each of 11 sessions, 0.16 s. (Up to 0.1.0 it ran a
  `count-only where peer=...` per session instead, about 0.2 s each even for a
  handful of routes.)
- A router that sends a full table to a customer or downstream would walk all
  of it on every poll: about 35 µs per advertised route, so about 35 s per
  full table. The poll would time out and keep the router CPU busy.

On a router that exports full tables, name the sessions to count with
`--count-advertised REGEX`; each of them is then counted by its own
`count-only where peer=...` and nothing else is walked:

```sh
--count-advertised '^(ibgp|transit|ix)-'
```

- The regex is a RouterOS regex.
- It is matched on the **session** name, which is the connection name plus
  `-<n>` (for example, `transit-a-v4-1`). Anchor it with `^`; a trailing `$`
  would have to account for the `-<n>`.
- Sessions that do not match get no `bird_protocol_prefix_export_count` at
  all, rather than a misleading 0. All their other series stay.
- `--count-advertised '^$'` turns the count off entirely.

Every other part of the script is O(objects). The test suite checks that the
script never touches `/ip/route`, `/ipv6/route` or `/routing/route`.

## Quick start

### 1. Router: a read-only account

Create the account on each router, either from
[`examples/routeros-user.rsc`](examples/routeros-user.rsc) or with Ansible
([`examples/ansible/routeros-monitoring-user.yml`](examples/ansible/routeros-monitoring-user.yml)).

The account:

- uses a group with the `ssh` and `read` policies only;
- logs in with a key only (`/ip ssh set password-authentication=yes-if-no-key`);
- is allowed from the exporter host's source address only (`/user address=`).

Also make sure that address can reach `/ip service ssh` (the service `address`
list and the firewall).

### 2. Exporter host: key and pinned host key

```sh
install -d -m 0700 /etc/routeros-ssh-exporter/ssh
ssh-keygen -t ed25519 -N '' -C routeros-ssh-exporter -f /etc/routeros-ssh-exporter/ssh/id_ed25519
# pin the router's host key (compare the fingerprint with /ip ssh on the router)
ssh-keyscan -t rsa,ed25519 192.0.2.1 > /etc/routeros-ssh-exporter/ssh/known_hosts
chown -R 9436:9436 /etc/routeros-ssh-exporter/ssh   # container uid; or the systemd user
```

Then put the public key (`id_ed25519.pub`) on the router (`/user ssh-keys`).

The exporter connects with `StrictHostKeyChecking=yes`, so a changed host key
fails the poll; it is never accepted silently.

### 3. Run it

From a checkout, for a first test (no installation needed):

```sh
PYTHONPATH=src python3 -m routeros_ssh_exporter --target 192.0.2.1 --user monitoring \
    --identity /etc/routeros-ssh-exporter/ssh/id_ed25519 \
    --known-hosts /etc/routeros-ssh-exporter/ssh/known_hosts \
    --listen 127.0.0.1:9436
curl -s 127.0.0.1:9436/metrics | head
```

`pip install .` installs the same program as the `routeros-ssh-exporter`
command.

| Option | Default | |
|---|---|---|
| `--target` | (required) | router address or name |
| `--port` | 22 | router SSH port |
| `--user` | (required) | RouterOS account |
| `--identity`, `--known-hosts` | (required) | private key, pinned host key |
| `--listen` | `127.0.0.1:9436` | HTTP address; `[::1]:9436` for IPv6 |
| `--control-path` | `$RUNTIME_DIRECTORY/ssh-%C` or `/tmp/ssh-%C` | ControlMaster socket |
| `--timeout` | 20 | seconds per poll; keep it below the scrape timeout |
| `--count-advertised` | every session | RouterOS regex on session names whose advertised routes are counted (see above) |

For long-running use, pick one of these:

- **Podman Quadlet**:
  [`examples/quadlet/`](examples/quadlet/) builds the image from the
  [`Containerfile`](Containerfile) of a checkout in `/opt/mikrotik-monitoring`
  and runs one container per router as
  `routeros-ssh-exporter@<name>.service`. Each instance reads
  `/etc/routeros-ssh-exporter/<name>.env`, in the format of
  [`examples/router.env`](examples/router.env). Put extra options such as
  `--count-advertised` in `EXTRA_ARGS` there, as one word with no spaces.
- **Plain systemd**: install the package into a venv and use the template unit
  [`examples/systemd/routeros-ssh-exporter@.service`](examples/systemd/routeros-ssh-exporter@.service)
  with the same env files.

```sh
systemctl daemon-reload
systemctl enable --now routeros-ssh-exporter@r1
```

### 4. Prometheus, alerts, Grafana

- [`examples/prometheus.yml`](examples/prometheus.yml) is a scrape job
  (`job="routeros"`, `instance` = router name). Use a 30 s interval and a
  25 s timeout.
- [`examples/alerts.yml`](examples/alerts.yml) holds rules for the collector,
  resources, health, BGP, OSPF and interfaces, with unit tests in
  [`examples/alerts.test.yml`](examples/alerts.test.yml).
- [`examples/grafana/routeros.json`](examples/grafana/routeros.json) is a
  dashboard with `datasource`, `instance` and `device` variables. It is
  generated by `build_dashboard.py` in the same directory.

## Compatibility and caveats

- The exporter targets **RouterOS 7**; it was developed and run on 7.25 (a
  CCR1036 in production, CHR in a lab). Routers without sensors, such as CHR,
  have no `/system/health` list; the script skips it and the health series are
  simply absent. RouterOS 6 lacks `/routing/stats/origin` and the v7 BGP menus.
- Each RouterOS BGP *session* is named after its connection plus `-<n>`. A
  disabled connection, or one that never came up, has no session row. That is
  why `bird_protocol_up` is built from connections and sessions together.
- RouterOS has no BGP FSM state below Established. An enabled connection that
  is not up therefore reports `state="Down"`; it does not show
  Active/Connect/OpenSent.
- `routeros_bgp_session_prefixes_received` is counted **before** the import
  filter and covers all AFIs of the session.
- Concurrent scrapes are serialized, so one exporter never opens parallel
  channels to the router.

## Repository layout

```
src/routeros_ssh_exporter/
  script.py     the RouterOS script one poll runs, and the reader of its output
  collect.py    rows of one poll -> samples, one function per area
  metrics.py    declared metrics and the Prometheus text format
  poller.py     the SSH command and one-poll-at-a-time poller
  cli.py        command line and HTTP server
tests/          pytest; fixtures/ holds anonymised real router output
examples/       router account, units, Prometheus job, alerts, dashboard
```

## Development

```sh
python3 -m pip install pytest pyyaml ruff
make test       # pytest
make lint       # ruff check
make rules      # promtool test rules, in the Prometheus container (podman)
make dashboard  # regenerate examples/grafana/routeros.json
make image      # build the container image
```

The fixture `tests/fixtures/ccr1036-sample.txt` is real script output from a
CCR1036 (RouterOS 7.25) with names, addresses and AS numbers replaced by
documentation values. The tests also check that the script never touches a
route menu, and that the example alerts and dashboard use only metrics the
exporter produces.

Code is written in small logical blocks separated by blank lines, so
`ruff format` and black are not used; see [`AGENTS.md`](AGENTS.md).

## Releases

Each release on GitHub carries the source distribution and wheel, a
`SHA256SUMS` file and its detached OpenPGP signature `SHA256SUMS.asc`, and
the release tag itself is signed. The signing key is **PLDS Research
<research@plds.lv>**, signing subkey
`2D65 26D9 D46F 73D2 5FB7  FEE4 1072 BE1D D570 1F68` (primary key
`705C 27A8 25DD 3B2A 294C  DFAB BE84 7604 FAC8 25A7`).

```sh
gpg --verify SHA256SUMS.asc SHA256SUMS
sha256sum -c SHA256SUMS
git tag -v v0.1.0        # in a clone
```

## Security

See [`SECURITY.md`](SECURITY.md). In short: the exporter only reads, its
account should have the `ssh` and `read` policies only, and `/metrics` has no
authentication, so keep it on loopback or an internal network.

## License

Code and examples: [Apache License 2.0](LICENSE). Documentation:
[CC BY 4.0](LICENSES/CC-BY-4.0.txt). See [`NOTICE`](NOTICE) and
[`REUSE.toml`](REUSE.toml).

MikroTik and RouterOS are trademarks of SIA Mikrotikls. This project is not
affiliated with or endorsed by MikroTik.
