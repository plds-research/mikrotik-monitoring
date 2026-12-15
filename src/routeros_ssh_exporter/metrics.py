"""The metrics the exporter declares, and their Prometheus text format.

Series names follow node_exporter (node_network_*, node_cpu_load_percent),
HOST-RESOURCES-MIB and OSPF-MIB as snmp_exporter exports them
(routeros_storage_*, routeros_ospf_neighbor_state) and bird_exporter
(bird_protocol_up, bird_protocol_prefix_export_count).  Existing SNMP, node
and BIRD dashboards and alerts therefore work unchanged; routeros_bgp_* and
routeros_routes are the exporter's own.
"""

from __future__ import annotations

from typing import NamedTuple

# name -> (type, help)
METRICS = {
    # Collector
    "routeros_ssh_up": (
        "gauge",
        "1: the poll over SSH completed (a failed poll answers 503, so Prometheus up = 0)",
    ),
    "routeros_ssh_poll_seconds": ("gauge", "Wall time of the poll, SSH channel included"),

    # System
    "routeros_system_uptime_ticks": ("gauge", "Router uptime in 1/100 s (as SNMP sysUpTime)"),
    "routeros_storage_allocation_unit_bytes": (
        "gauge",
        "Storage unit (HOST-RESOURCES layout: 65536 RAM, 131072 disk)",
    ),
    "routeros_storage_size_units": ("gauge", "Storage size in units"),
    "routeros_storage_used_units": ("gauge", "Storage used in units"),
    "node_cpu_load_percent": (
        "gauge",
        "Load of one CPU core; cpu = RouterOS cpuN + 1 (SNMP hrDevice order)",
    ),
    "routeros_sensor_value": ("gauge", "Numeric /system/health value"),
    "routeros_health_ok": ("gauge", "1 if a state-type /system/health value is ok"),

    # Interfaces
    "node_network_receive_bytes_total": ("counter", "Interface rx-byte"),
    "node_network_transmit_bytes_total": ("counter", "Interface tx-byte"),
    "routeros_if_hc_receive_packets_total": ("counter", "Interface rx-packet"),
    "routeros_if_hc_transmit_packets_total": ("counter", "Interface tx-packet"),
    "node_network_receive_errs_total": ("counter", "Interface rx-error"),
    "node_network_transmit_errs_total": ("counter", "Interface tx-error"),
    "node_network_receive_drop_total": ("counter", "Interface rx-drop"),
    "node_network_transmit_drop_total": ("counter", "Interface tx-drop"),
    "node_network_mtu_bytes": ("gauge", "Interface actual-mtu"),
    "routeros_if_oper_status": ("gauge", "IF-MIB ifOperStatus: 1 running, 2 not"),
    "routeros_if_admin_status": ("gauge", "IF-MIB ifAdminStatus: 1 enabled, 2 disabled"),
    "node_network_info": ("gauge", "Interface identity (node_exporter meaning), always 1"),

    # Routing table and OSPF
    "routeros_routes": (
        "gauge",
        "Paths in the RIB per route origin and family (/routing/stats/origin)",
    ),
    "routeros_ipv4_route_entries": (
        "gauge",
        "All IPv4 paths in the RIB (as the SNMP route-count scalar)",
    ),
    "routeros_ipv6_route_entries": (
        "gauge",
        "All IPv6 paths in the RIB (as the SNMP route-count scalar)",
    ),
    "routeros_ospf_neighbor_state": (
        "gauge",
        "OSPF neighbour state, OSPF-MIB numbering (8 = full); v2 and v3",
    ),

    # BGP
    "bird_protocol_up": (
        "gauge",
        "1 if the BGP connection has an established session (bird_exporter meaning); "
        "state: Established, Down (enabled, not established) or absent (disabled, as BIRD)",
    ),
    "bird_protocol_prefix_export_count": (
        "gauge",
        "Routes advertised to the peer after the export filter (bird_exporter meaning)",
    ),
    "routeros_bgp_connection_enabled": (
        "gauge",
        "1 unless the /routing/bgp/connection is disabled",
    ),
    "routeros_bgp_session_up": ("gauge", "1 if the BGP session is established"),
    "routeros_bgp_session_uptime_seconds": (
        "gauge",
        "Time since the session was established (0 when down)",
    ),
    "routeros_bgp_session_prefixes_received": (
        "gauge",
        "prefix-count: received before the import filter, all AFIs of the session",
    ),
    "routeros_bgp_session_messages_received_total": (
        "counter",
        "BGP messages received in this session",
    ),
    "routeros_bgp_session_messages_sent_total": ("counter", "BGP messages sent in this session"),
}


class Sample(NamedTuple):
    name: str
    labels: dict[str, str]
    value: float


class Samples(list):
    """A list of Sample that accepts declared metrics only."""

    def add(self, metric: str, value: float, /, **labels: str) -> None:
        if metric not in METRICS:
            raise KeyError(f"undeclared metric {metric}")

        self.append(Sample(metric, labels, value))


def _escape(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _labels(labels: dict[str, str]) -> str:
    if not labels:
        return ""

    pairs = ",".join(f'{key}="{_escape(value)}"' for key, value in labels.items())
    return "{" + pairs + "}"


def render(samples: list[Sample]) -> str:
    """Samples -> Prometheus text format, one block per metric in first-seen order."""
    by_name: dict[str, list[Sample]] = {}
    for sample in samples:
        by_name.setdefault(sample.name, []).append(sample)

    lines = []
    for name, group in by_name.items():
        kind, help_text = METRICS[name]
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")

        for sample in group:
            lines.append(f"{name}{_labels(sample.labels)} {float(sample.value)!r}")

    return "\n".join(lines) + "\n"
