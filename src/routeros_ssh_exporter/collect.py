"""From the rows of one poll to samples: one function per area."""

from __future__ import annotations

import re

from .metrics import Samples
from .script import Rows, read_records

# HOST-RESOURCES-MIB hrStorage rows that RouterOS answers over SNMP: RAM and
# the system disk, in 1 KiB units.
STORAGE_RAM = "65536"
STORAGE_DISK = "131072"
STORAGE_UNIT = 1024

# OSPF-MIB ospfNbrState values, as snmp_exporter exports them (8 = full).
OSPF_STATES = {
    "down": 1,
    "attempt": 2,
    "init": 3,
    "2-way": 4,
    "exstart": 5,
    "exchange": 6,
    "loading": 7,
    "full": 8,
}

# /interface field -> metric
INTERFACE_COUNTERS = {
    "rx-byte": "node_network_receive_bytes_total",
    "tx-byte": "node_network_transmit_bytes_total",
    "rx-packet": "routeros_if_hc_receive_packets_total",
    "tx-packet": "routeros_if_hc_transmit_packets_total",
    "rx-error": "node_network_receive_errs_total",
    "tx-error": "node_network_transmit_errs_total",
    "rx-drop": "node_network_receive_drop_total",
    "tx-drop": "node_network_transmit_drop_total",
}

NUMBER = re.compile(r"-?\d+(\.\d+)?")


def _number(text: str) -> float:
    return float(text) if text else 0.0


def _connection_of(session: str) -> str:
    """The connection a session belongs to: sessions are named "<connection>-<n>"."""
    return re.sub(r"-\d+$", "", session)


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------

def _resources(rows: Rows, out: Samples) -> None:
    for resource in rows["R"]:
        out.add("routeros_system_uptime_ticks", round(_number(resource["uptime"]) / 1e7))

        storages = (
            (STORAGE_RAM, resource["free-memory"], resource["total-memory"]),
            (STORAGE_DISK, resource["free-hdd-space"], resource["total-hdd-space"]),
        )
        for index, free, total in storages:
            size = _number(total) // STORAGE_UNIT
            used = (_number(total) - _number(free)) // STORAGE_UNIT

            out.add("routeros_storage_allocation_unit_bytes", STORAGE_UNIT, storage_index=index)
            out.add("routeros_storage_size_units", size, storage_index=index)
            out.add("routeros_storage_used_units", used, storage_index=index)


def _cpus(rows: Rows, out: Samples) -> None:
    for cpu in rows["P"]:
        # RouterOS counts from cpu0, SNMP's hrDevice order from 1.
        number = int(cpu["cpu"].removeprefix("cpu")) + 1
        out.add("node_cpu_load_percent", _number(cpu["load"]), cpu=str(number))


def _health(rows: Rows, out: Samples) -> None:
    for health in rows["H"]:
        name, value = health["name"], health["value"]

        if NUMBER.fullmatch(value):
            out.add("routeros_sensor_value", _number(value), sensor=name)
        else:
            out.add("routeros_health_ok", 1 if value == "ok" else 0, sensor=name)


# ---------------------------------------------------------------------------
# Interfaces
# ---------------------------------------------------------------------------

def _interfaces(rows: Rows, out: Samples) -> None:
    for interface in rows["I"]:
        device = interface["name"]
        running = interface["running"] == "true"
        disabled = interface["disabled"] == "true"

        out.add("node_network_info", 1, device=device, operstate="up" if running else "down")
        out.add("node_network_mtu_bytes", _number(interface["actual-mtu"]), device=device)
        out.add("routeros_if_oper_status", 1 if running else 2, device=device)
        out.add("routeros_if_admin_status", 2 if disabled else 1, device=device)

        for field, metric in INTERFACE_COUNTERS.items():
            out.add(metric, _number(interface[field]), device=device)


# ---------------------------------------------------------------------------
# Routing table and OSPF
# ---------------------------------------------------------------------------

def _routes(rows: Rows, out: Samples) -> None:
    total = {"ipv4": 0.0, "ipv6": 0.0}

    for origin in rows["O"]:
        for family in ("ipv4", "ipv6"):
            count = _number(origin[family])
            total[family] += count

            if count:
                out.add("routeros_routes", count, origin=origin["name"], family=family)

    out.add("routeros_ipv4_route_entries", total["ipv4"])
    out.add("routeros_ipv6_route_entries", total["ipv6"])


def _ospf(rows: Rows, out: Samples) -> None:
    for neighbor in rows["N"]:
        state = OSPF_STATES.get(neighbor["state"].lower(), 0)

        # `instance` is the scrape target's label in Prometheus, so OSPF's
        # own instance goes into ospf_instance.
        out.add(
            "routeros_ospf_neighbor_state", state,
            ospf_instance=neighbor["instance"],
            interface=neighbor["interface"],
            neighbor=neighbor["address"],
        )


# ---------------------------------------------------------------------------
# BGP
#
# A disabled or never established connection has no session row at all.
# bird_exporter's `state` is BIRD's info column: empty for a disabled
# protocol, the FSM state (and error) otherwise.  RouterOS has no FSM state
# below Established, so an enabled connection that is not up says "Down".  A
# disabled one has no state, which dashboards and alerts read as
# administratively down.
# ---------------------------------------------------------------------------

def _established_connections(rows: Rows) -> tuple[set[str], dict[str, float]]:
    """Connections with an established session, and the routes advertised per
    connection (for counted sessions only)."""
    established: set[str] = set()
    advertised: dict[str, float] = {}

    for session in rows["S"]:
        if session["established"] != "true":
            continue

        connection = _connection_of(session["name"])
        established.add(connection)

        if session["advertised"] != "":
            advertised[connection] = advertised.get(connection, 0.0) + _number(session["advertised"])

    return established, advertised


def _bgp_connections(rows: Rows, out: Samples) -> None:
    established, advertised = _established_connections(rows)

    for connection in rows["C"]:
        name = connection["name"]
        enabled = connection["disabled"] != "true"
        ipv6 = ":" in connection["remote.address"]

        protocol = {
            "name": name,
            "proto": "BGP",
            "asn": connection["remote.as"],
            "ip_version": "6" if ipv6 else "4",
            "family": "ipv6" if ipv6 else "ipv4",
        }

        out.add("routeros_bgp_connection_enabled", 1 if enabled else 0, connection=name)

        if not enabled:
            out.add("bird_protocol_up", 0, **protocol)

        elif name in established:
            out.add("bird_protocol_up", 1, **protocol, state="Established")

            if name in advertised:
                out.add("bird_protocol_prefix_export_count", advertised[name], **protocol)

        else:
            out.add("bird_protocol_up", 0, **protocol, state="Down")


def _bgp_sessions(rows: Rows, out: Samples) -> None:
    for session in rows["S"]:
        labels = {
            "session": session["name"],
            "connection": _connection_of(session["name"]),
            "remote_as": session["remote.as"],
            "afi": session["remote.afi"].replace(";", ","),
        }
        up = session["established"] == "true"

        out.add("routeros_bgp_session_up", 1 if up else 0, **labels)
        out.add("routeros_bgp_session_uptime_seconds", _number(session["uptime"]) / 1e9, **labels)
        out.add("routeros_bgp_session_prefixes_received", _number(session["prefix-count"]), **labels)
        out.add(
            "routeros_bgp_session_messages_received_total",
            _number(session["remote.messages"]), **labels,
        )
        out.add(
            "routeros_bgp_session_messages_sent_total",
            _number(session["local.messages"]), **labels,
        )


# ---------------------------------------------------------------------------

COLLECTORS = (
    _resources,
    _cpus,
    _health,
    _interfaces,
    _routes,
    _ospf,
    _bgp_connections,
    _bgp_sessions,
)


def parse(text: str) -> Samples:
    """RouterOS script output -> Samples.  Raises ValueError as read_records()."""
    rows = read_records(text)

    out = Samples()
    for collect in COLLECTORS:
        collect(rows, out)

    return out
