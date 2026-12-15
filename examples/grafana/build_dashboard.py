#!/usr/bin/env python3
"""Generate routeros.json, a Grafana dashboard for routeros-ssh-exporter.

    python3 build_dashboard.py routeros.json

Variables: datasource, instance (job="routeros"), device.
"""

from __future__ import annotations

import json
import sys
from typing import NamedTuple

DATASOURCE = {"type": "prometheus", "uid": "${datasource}"}

# Label selectors
ROUTER = 'job="routeros",instance="$instance"'
RAM = ROUTER + ',storage_index="65536"'
DISK = ROUTER + ',storage_index="131072"'
DEVICE = ROUTER + ',device=~"$device"'

UP_DOWN = [{
    "type": "value",
    "options": {
        "0": {"text": "DOWN", "color": "red"},
        "1": {"text": "UP", "color": "green"},
    },
}]

OSPF_STATE_NAMES = {
    "1": "Down", "2": "Attempt", "3": "Init", "4": "2-Way",
    "5": "ExStart", "6": "Exchange", "7": "Loading", "8": "Full",
}


class Query(NamedTuple):
    expr: str
    legend: str = ""
    table: bool = False


def targets(*queries: Query) -> list[dict]:
    """Panel targets with refIds A, B, ..."""
    out = []

    for number, query in enumerate(queries):
        target = {
            "datasource": DATASOURCE,
            "expr": query.expr,
            "legendFormat": query.legend,
            "refId": chr(ord("A") + number),
        }
        if query.table:
            target.update(instant=True, range=False, format="table")

        out.append(target)

    return out


def thresholds(*steps: tuple[float | None, str]) -> dict:
    return {
        "mode": "absolute",
        "steps": [{"color": color, "value": value} for value, color in steps],
    }


class Dashboard:
    """Panels laid out in rows on Grafana's 24-column grid."""

    def __init__(self):
        self.panels: list[dict] = []
        self.y = 0

    def _next_id(self) -> int:
        return len(self.panels) + 1

    def row(self, title: str) -> None:
        self.panels.append({
            "type": "row",
            "id": self._next_id(),
            "title": title,
            "collapsed": False,
            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y},
            "panels": [],
        })
        self.y += 1

    def newline(self) -> None:
        """Continue below the lowest panel so far."""
        self.y = max(p["gridPos"]["y"] + p["gridPos"]["h"] for p in self.panels)

    def put(self, panel: dict, *, x: int, w: int, h: int) -> None:
        panel.update(
            id=self._next_id(),
            datasource=DATASOURCE,
            gridPos={"h": h, "w": w, "x": x, "y": self.y},
        )
        self.panels.append(panel)

    def stat(self, title, expr, unit="none", *, x, w=3, steps=None, mappings=None):
        self.put({
            "type": "stat",
            "title": title,
            "targets": targets(Query(expr)),
            "options": {
                "reduceOptions": {"calcs": ["lastNotNull"]},
                "colorMode": "background",
                "graphMode": "none",
            },
            "fieldConfig": {
                "defaults": {
                    "unit": unit,
                    "mappings": mappings or [],
                    "thresholds": thresholds(*(steps or [(None, "blue")])),
                },
                "overrides": [],
            },
        }, x=x, w=w, h=4)

    def timeseries(self, title, *queries, unit="none", x, w=12, h=8, stack=False):
        self.put({
            "type": "timeseries",
            "title": title,
            "targets": targets(*queries),
            "fieldConfig": {
                "defaults": {
                    "unit": unit,
                    "custom": {
                        "fillOpacity": 10,
                        "stacking": {"mode": "normal" if stack else "none"},
                    },
                },
                "overrides": [],
            },
            "options": {
                "legend": {"displayMode": "table", "placement": "bottom", "calcs": ["lastNotNull", "max"]},
                "tooltip": {"mode": "multi", "sort": "desc"},
            },
        }, x=x, w=w, h=h)

    def state_timeline(self, title, query, field_defaults, *, x, w, h):
        self.put({
            "type": "state-timeline",
            "title": title,
            "targets": targets(query),
            "fieldConfig": {"defaults": field_defaults, "overrides": []},
            "options": {"showValue": "never"},
        }, x=x, w=w, h=h)


def rate(metric: str, selector: str = ROUTER) -> str:
    return f"rate({metric}{{{selector}}}[$__rate_interval])"


def bytes_of(metric: str, selector: str) -> str:
    """A storage metric in bytes (units times the allocation unit)."""
    return f"sum({metric}{{{selector}}} * routeros_storage_allocation_unit_bytes{{{selector}}})"


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------

def overview(d: Dashboard) -> None:
    d.row("Overview")

    d.stat("SSH poll", f"min(routeros_ssh_up{{{ROUTER}}})", x=0,
           steps=[(None, "red"), (1, "green")], mappings=UP_DOWN)
    d.stat("Uptime", f"max(routeros_system_uptime_ticks{{{ROUTER}}}) / 100", "s", x=3)
    d.stat("CPU avg", f"avg(node_cpu_load_percent{{{ROUTER}}})", "percent", x=6,
           steps=[(None, "green"), (60, "orange"), (85, "red")])
    d.stat("CPU max core", f"max(node_cpu_load_percent{{{ROUTER}}})", "percent", x=9,
           steps=[(None, "green"), (90, "orange"), (100, "red")])

    free_memory = (
        f"sum((routeros_storage_size_units{{{RAM}}} - routeros_storage_used_units{{{RAM}}})"
        f" * routeros_storage_allocation_unit_bytes{{{RAM}}})"
    )
    d.stat("Free memory", free_memory, "bytes", x=12)

    d.stat("IPv4 paths", f"sum(routeros_ipv4_route_entries{{{ROUTER}}})", x=15)
    d.stat("IPv6 paths", f"sum(routeros_ipv6_route_entries{{{ROUTER}}})", x=18)

    bgp_up_share = (
        f'sum(bird_protocol_up{{{ROUTER},proto="BGP"}})'
        f" / sum(routeros_bgp_connection_enabled{{{ROUTER}}})"
    )
    d.stat("BGP up / enabled", bgp_up_share, "percentunit", x=21,
           steps=[(None, "red"), (0.5, "orange"), (1, "green")])

    d.newline()


def bgp(d: Dashboard) -> None:
    d.row("BGP")

    hidden_columns = ["Time", "__name__", "job", "instance", "proto", "router"]
    d.put({
        "type": "table",
        "title": "BGP connections",
        "targets": targets(
            Query(f'bird_protocol_up{{{ROUTER},proto="BGP"}}', table=True),
            Query(f"bird_protocol_prefix_export_count{{{ROUTER}}}", table=True),
        ),
        "transformations": [
            {"id": "merge"},
            {"id": "organize", "options": {
                "excludeByName": {column: True for column in hidden_columns},
                "renameByName": {"Value #A": "up", "Value #B": "advertised"},
            }},
        ],
        "fieldConfig": {
            "defaults": {},
            "overrides": [{
                "matcher": {"id": "byName", "options": "up"},
                "properties": [
                    {"id": "mappings", "value": UP_DOWN},
                    {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                ],
            }],
        },
        "options": {"sortBy": [{"displayName": "name"}]},
    }, x=0, w=12, h=9)

    d.timeseries(
        "Prefixes received (before import filter)",
        Query(f"routeros_bgp_session_prefixes_received{{{ROUTER}}}", "{{connection}}"),
        x=12, h=9,
    )
    d.newline()

    d.timeseries(
        "BGP messages, /s",
        Query(rate("routeros_bgp_session_messages_received_total"), "{{connection}} rx"),
        Query("-" + rate("routeros_bgp_session_messages_sent_total"), "{{connection}} tx"),
        unit="short", x=0,
    )
    d.timeseries(
        "Session uptime",
        Query(f"routeros_bgp_session_uptime_seconds{{{ROUTER}}}", "{{connection}}"),
        unit="s", x=12,
    )
    d.newline()


def routing(d: Dashboard) -> None:
    d.row("Routing table and OSPF")

    d.timeseries("Paths per origin", Query(f"routeros_routes{{{ROUTER}}}", "{{origin}} {{family}}"), x=0)

    d.state_timeline(
        "OSPF neighbours (8 = Full)",
        Query(f"routeros_ospf_neighbor_state{{{ROUTER}}}", "{{ospf_instance}} {{interface}} {{neighbor}}"),
        {
            "thresholds": thresholds((None, "red"), (4, "orange"), (8, "green")),
            "mappings": [{
                "type": "value",
                "options": {value: {"text": name} for value, name in OSPF_STATE_NAMES.items()},
            }],
        },
        x=12, w=12, h=8,
    )
    d.newline()


def resources(d: Dashboard) -> None:
    d.row("Resources")

    d.timeseries(
        "CPU",
        Query(f"avg(node_cpu_load_percent{{{ROUTER}}})", "avg"),
        Query(f"max(node_cpu_load_percent{{{ROUTER}}})", "max core"),
        unit="percent", x=0, w=8,
    )
    for title, selector, x in (("Memory", RAM, 8), ("Disk", DISK, 16)):
        d.timeseries(
            title,
            Query(bytes_of("routeros_storage_used_units", selector), "used"),
            Query(bytes_of("routeros_storage_size_units", selector), "total"),
            unit="bytes", x=x, w=8,
        )
    d.newline()

    d.timeseries(
        "Temperature",
        Query(f'routeros_sensor_value{{{ROUTER},sensor=~".*temperature.*"}}', "{{sensor}}"),
        unit="celsius", x=0, w=8,
    )
    d.timeseries(
        "Fans",
        Query(f'routeros_sensor_value{{{ROUTER},sensor=~"fan.*speed"}}', "{{sensor}}"),
        unit="rotrpm", x=8, w=8,
    )
    d.put({
        "type": "stat",
        "title": "Health states",
        "targets": targets(Query(f"routeros_health_ok{{{ROUTER}}}", "{{sensor}}")),
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"]},
            "colorMode": "background",
            "graphMode": "none",
            "textMode": "value_and_name",
        },
        "fieldConfig": {
            "defaults": {"mappings": [{
                "type": "value",
                "options": {
                    "0": {"text": "FAIL", "color": "red"},
                    "1": {"text": "ok", "color": "green"},
                },
            }]},
            "overrides": [],
        },
    }, x=16, w=8, h=8)
    d.newline()


def interfaces(d: Dashboard) -> None:
    d.row("Interfaces")

    d.timeseries(
        "Traffic (+ rx / - tx)",
        Query(rate("node_network_receive_bytes_total", DEVICE) + " * 8", "{{device}} rx"),
        Query("-" + rate("node_network_transmit_bytes_total", DEVICE) + " * 8", "{{device}} tx"),
        unit="bps", x=0,
    )
    d.timeseries(
        "Packets (+ rx / - tx)",
        Query(rate("routeros_if_hc_receive_packets_total", DEVICE), "{{device}} rx"),
        Query("-" + rate("routeros_if_hc_transmit_packets_total", DEVICE), "{{device}} tx"),
        unit="pps", x=12,
    )
    d.newline()

    errors_and_drops = (
        ("node_network_receive_errs_total", "rx err"),
        ("node_network_transmit_errs_total", "tx err"),
        ("node_network_receive_drop_total", "rx drop"),
        ("node_network_transmit_drop_total", "tx drop"),
    )
    d.timeseries(
        "Errors and drops, /s",
        *[Query(rate(metric, DEVICE), "{{device}} " + legend) for metric, legend in errors_and_drops],
        unit="pps", x=0,
    )

    # Only enabled interfaces: a disabled one is not "not running".
    running = f"routeros_if_oper_status{{{DEVICE}}} and on (device) routeros_if_admin_status{{{ROUTER}}} == 1"
    d.state_timeline(
        "Running",
        Query(running, "{{device}}"),
        {"mappings": [{
            "type": "value",
            "options": {
                "1": {"text": "running", "color": "green"},
                "2": {"text": "not running", "color": "red"},
            },
        }]},
        x=12, w=12, h=8,
    )
    d.newline()


def collector(d: Dashboard) -> None:
    d.row("Collector")
    d.timeseries("SSH poll duration", Query(f"routeros_ssh_poll_seconds{{{ROUTER}}}", "poll"),
                 unit="s", x=0, w=24, h=6)


# ---------------------------------------------------------------------------

def variable(name: str, query: str, multi: bool = False) -> dict:
    out = {
        "name": name,
        "type": "query",
        "datasource": DATASOURCE,
        "query": {"query": query, "refId": name},
        "definition": query,
        "refresh": 2,
        "sort": 1,
        "multi": multi,
        "includeAll": multi,
        "current": {},
    }
    if multi:
        out["allValue"] = ".*"
        out["current"] = {"text": "All", "value": "$__all"}

    return out


def build() -> dict:
    d = Dashboard()
    for add_row in (overview, bgp, routing, resources, interfaces, collector):
        add_row(d)

    return {
        "title": "RouterOS (SSH exporter)",
        "uid": "routeros-ssh-exporter",
        "schemaVersion": 39,
        "editable": True,
        "tags": ["routeros", "mikrotik"],
        "time": {"from": "now-6h", "to": "now"},
        "refresh": "30s",
        "templating": {"list": [
            {"name": "datasource", "type": "datasource", "query": "prometheus", "label": "Data source"},
            variable("instance", 'label_values(routeros_ssh_up{job="routeros"}, instance)'),
            variable(
                "device",
                'label_values(node_network_info{job="routeros",instance="$instance"}, device)',
                multi=True,
            ),
        ]},
        "annotations": {"list": []},
        "panels": d.panels,
    }


def main() -> None:
    dashboard = build()

    with open(sys.argv[1], "w") as out:
        json.dump(dashboard, out, indent=2, ensure_ascii=False)
        out.write("\n")

    print(len(dashboard["panels"]), "panels")


if __name__ == "__main__":
    main()
