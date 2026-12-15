"""From script output to samples."""

import re

from helpers import SAMPLE, get, samples, series
from routeros_ssh_exporter.collect import parse
from routeros_ssh_exporter.metrics import METRICS, render

RAM = {"storage_index": "65536"}
DISK = {"storage_index": "131072"}


def test_host_resources_layout():
    # 4 GiB RAM and 1 GiB disk in 1 KiB units, as SNMP gives them.
    assert get("routeros_storage_size_units", **RAM) == 4194304
    assert get("routeros_storage_allocation_unit_bytes", **RAM) == 1024
    assert get("routeros_storage_size_units", **DISK) == 1048576

    free = (4194304 - get("routeros_storage_used_units", **RAM)) * 1024
    assert 2900 * 2**20 < free < 3200 * 2**20

    # 5w5d, in 1/100 s
    assert get("routeros_system_uptime_ticks") > 3.5e8

    cpus = {labels["cpu"] for labels, _ in series("node_cpu_load_percent")}
    assert cpus == {str(i) for i in range(1, 37)}


def test_health_sensors_and_states():
    assert get("routeros_sensor_value", sensor="cpu-temperature") == 41
    assert get("routeros_health_ok", sensor="psu1-state") == 1


def test_interfaces():
    assert get("routeros_if_oper_status", device="gre-r1-rr1") == 1
    assert get("routeros_if_oper_status", device="ether1") == 2

    assert get("node_network_mtu_bytes", device="gre-r1-rr1") == 1476
    assert get("node_network_info", device="gre-r1-rr1", operstate="up") == 1
    assert get("node_network_receive_bytes_total", device="gre-r1-rr1") > 0


def test_route_entries_are_the_per_family_sum_of_origins():
    ipv4 = sum(value for labels, value in series("routeros_routes") if labels["family"] == "ipv4")

    assert get("routeros_ipv4_route_entries") == ipv4
    assert 260_000 < ipv4 < 280_000
    assert get("routeros_routes", origin="bgp-IP-10.0.0.1@*1", family="ipv4") > 130_000


def test_ospf_v2_and_v3_neighbours_with_ospf_mib_numbering():
    neighbours = series("routeros_ospf_neighbor_state")

    full = sorted(labels["ospf_instance"] for labels, value in neighbours if value == 8)
    assert full == ["ospf-v4"] * 2 + ["ospf-v6"] * 2

    # `instance` would clash with the scrape target's own label.
    assert all("instance" not in labels for labels, _ in neighbours)


def test_bgp_connections_and_bird_protocol_up():
    v6 = dict(name="ibgp-rr1-v6", proto="BGP", asn="64500", ip_version="6", family="ipv6")
    assert get("bird_protocol_up", state="Established", **v6) == 1
    assert get("bird_protocol_prefix_export_count", **v6) == 3

    # Enabled, never established: no session row and no export count.
    ix = dict(name="ix-rs1-v4", proto="BGP", asn="64511", ip_version="4", family="ipv4")
    assert get("bird_protocol_up", state="Down", **ix) == 0

    exported = [labels["name"] for labels, _ in series("bird_protocol_prefix_export_count")]
    assert "ix-rs1-v4" not in exported


def test_bgp_sessions():
    up = dict(session="transit-a-v4-1", connection="transit-a-v4", remote_as="64496", afi="ip")

    assert get("routeros_bgp_session_up", **up) == 1
    assert get("routeros_bgp_session_prefixes_received", **up) == 1
    assert get("routeros_bgp_session_uptime_seconds", **up) > 800_000


def test_mp_session_afi_array_and_disabled_connection():
    text = (
        "C|tlm2-mp|false|65101|10.100.0.212/32\n"
        "C|tlm-off|true|65101|10.100.0.215/32\n"
        "S|tlm2-mp-1|true|65101|ip;ipv6|366100000000|0|16|13|0\n"
        "END\n"
    )

    mp = dict(session="tlm2-mp-1", connection="tlm2-mp", remote_as="65101", afi="ip,ipv6")
    assert get("routeros_bgp_session_uptime_seconds", text, **mp) == 366.1

    # Disabled = administratively down: 0 without `state`, exactly as
    # bird_exporter shows a disabled protocol.
    off = dict(name="tlm-off", proto="BGP", asn="65101", ip_version="4", family="ipv4")
    assert get("routeros_bgp_connection_enabled", text, connection="tlm-off") == 0
    assert get("bird_protocol_up", text, **off) == 0


def test_uncounted_sessions_get_no_export_count():
    # cust-b-1 did not match --count-advertised: an empty advertised field.
    text = (
        "C|ibgp-a|false|65000|10.0.0.1/32\n"
        "C|cust-b|false|65001|10.0.0.2/32\n"
        "S|ibgp-a-1|true|65000|ip|1|5|1|1|3\n"
        "S|cust-b-1|true|65001|ip|1|0|1|1|\n"
        "END\n"
    )

    exports = {labels["name"]: value for labels, value in series("bird_protocol_prefix_export_count", text)}
    assert exports == {"ibgp-a": 3}

    # Everything else about the session stays.
    cust = dict(name="cust-b", proto="BGP", asn="65001", ip_version="4", family="ipv4")
    assert get("bird_protocol_up", text, state="Established", **cust) == 1


def test_every_metric_has_help_and_counters_end_in_total():
    body = render(parse(SAMPLE))
    types = dict(re.findall(r"^# TYPE (\S+) (\S+)$", body, re.M))

    assert set(types) <= set(METRICS)
    for name, kind in types.items():
        assert name.endswith("_total") == (kind == "counter"), name


def test_label_values_are_escaped():
    text = 'I|we"ird\\if|true|false|1500|0|0|0|0|0|0|0|0\nEND\n'
    body = render(parse(text))

    assert 'device="we\\"ird\\\\if"' in body
    assert samples(text)
