"""The RouterOS script that one poll runs, and the reader of its output.

The script prints one line per object, "|"-separated and tagged by kind, and
then "END".  A missing END means that the output was cut short.

    R|<uptime ns>|<free-memory>|...     /system/resource, once
    P|cpu0|<load>                       /system/resource/cpu, one line per core
    I|<name>|<running>|...              /interface, one line per interface
    ...                                 (one Record below per tag)

Notes (RouterOS 7.25, CHR and CCR1036):

- On CHR, /system/health has no sensors and no `find`, so that loop is
  optional.
- `:tonsec` turns RouterOS durations into nanoseconds.
- remote.afi is an array.  Concatenated as it is, an MP session (ip+ipv6)
  would repeat the whole line once per AFI, so it goes through `:tostr`.
- Route counts come from /routing/stats/origin (route-count index 1 = IPv4,
  2 = IPv6), read in one `print as-value`.  A `get` per origin recomputes the
  counts: with two full views on a CCR1036 its 36 origins took 3.2 s by
  find/get and 0.06 s by print.  A count-only of /ip/route costs about 0.2 s
  of routing CPU per million paths, and any `where` on a route menu visits
  every route.
- Advertised routes are counted in one walk over the advertisements, per
  peer.  A `count-only where peer=` per session costs about 0.2 s each on the
  same CCR1036 even when it exports a handful of routes.  A router that
  exports full tables would walk them all, so --count-advertised names the
  sessions to count, each with its own count-only (about 35 us per advertised
  route).
"""

from __future__ import annotations

from typing import NamedTuple


class Record(NamedTuple):
    """One kind of output line: its tag and its fields.

    `fields` maps each field name to the RouterOS expression that prints it.
    """

    tag: str
    fields: dict[str, str]


def _props(var: str, *names: str) -> dict[str, str]:
    """Properties of the RouterOS object in $var, printed as they are."""
    return {name: f'(${var}->"{name}")' for name in names}


# ---------------------------------------------------------------------------
# Output lines, one Record per tag
# ---------------------------------------------------------------------------

RESOURCE = Record("R", {
    "uptime": '[:tonsec ($r->"uptime")]',
    **_props("r", "free-memory", "total-memory", "free-hdd-space", "total-hdd-space"),
})

CPU = Record("P", _props("v", "cpu", "load"))

HEALTH = Record("H", _props("v", "name", "value"))

INTERFACE = Record("I", _props(
    "v",
    "name", "running", "disabled", "actual-mtu",
    "rx-byte", "tx-byte", "rx-packet", "tx-packet",
    "rx-error", "tx-error", "rx-drop", "tx-drop",
))

ROUTE_ORIGIN = Record("O", {
    **_props("v", "name"),
    "ipv4": '(($v->"route-count")->1)',
    "ipv6": '(($v->"route-count")->2)',
})

OSPF_NEIGHBOR = Record("N", _props("v", "instance", "interface", "address", "state"))

BGP_CONNECTION = Record("C", _props("v", "name", "disabled", "remote.as", "remote.address"))

BGP_SESSION = Record("S", {
    **_props("v", "name", "established", "remote.as"),
    "remote.afi": '[:tostr ($v->"remote.afi")]',
    # Set by the session loop: 0 unless the session is established.
    "uptime": "$up",
    **_props("v", "prefix-count", "remote.messages", "local.messages"),
    # Set by the session loop: see _count_advertised().
    "advertised": "$adv",
})

RECORDS = {
    record.tag: record
    for record in (
        RESOURCE, CPU, HEALTH, INTERFACE, ROUTE_ORIGIN,
        OSPF_NEIGHBOR, BGP_CONNECTION, BGP_SESSION,
    )
}


# ---------------------------------------------------------------------------
# Building the script
# ---------------------------------------------------------------------------

def _put(record: Record) -> str:
    """`:put` one line of the record: its tag, then its fields."""
    fields = ' . "|" . '.join(record.fields.values())
    return f':put ("{record.tag}|" . {fields})'


def _foreach(menu: str, *body: str) -> str:
    """Run the body for every object of the menu, with the object in $v."""
    statements = (f":local v [{menu}/get $i]", *body)
    return f":foreach i in=[{menu}/find] do={{" + "; ".join(statements) + "}"


def _foreach_print(menu: str, *body: str) -> str:
    """The same over one `print as-value` snapshot of the menu.

    For /routing/stats/origin every `get` recomputes the counts (see the
    module notes).
    """
    return f":foreach v in=[{menu}/print as-value] do={{" + "; ".join(body) + "}"


def _optional(statement: str) -> str:
    """Skip the statement where its menu does not exist.

    On CHR, /system/health is a settings menu without `find`; without this
    guard it would abort the whole script.
    """
    return f":do {{{statement}}} on-error={{}}"


def _ros_string(text: str) -> str:
    """A RouterOS string literal, with no $variable expansion inside."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return f'"{escaped}"'


def _count_advertised(pattern: str | None) -> tuple[str, str]:
    """Statements that set $adv for the session in $v.

    Without a pattern every established session is counted, and a session
    that is not established gets 0.  With a pattern only established sessions
    whose name matches it (a RouterOS regex) are counted; every other session
    prints an empty field and gets no bird_protocol_prefix_export_count.
    """
    count = '[/routing/bgp/advertisements/print count-only as-value where peer=($v->"name")]'
    established = '($v->"established") = true'

    # $advc is built once per poll by _advertised_by_peer().
    if pattern is None:
        return (
            ":local adv 0",
            f':if ({established}) do={{:local n ($advc->($v->"name")); '
            ':if ([:typeof $n] = "num") do={:set adv $n}}',
        )

    matches = f'($v->"name") ~ {_ros_string(pattern)}'
    return (
        ':local adv ""',
        f":if (({established}) && ({matches})) do={{:set adv {count}}}",
    )


def _advertised_by_peer(pattern: str | None) -> list[str]:
    """One walk over the advertisements, counted per peer into $advc.

    Only without a pattern: with one, the named sessions are counted each by
    its own count-only and nothing else is walked.
    """
    if pattern is not None:
        return []

    return [
        ":local advc ({})",
        ":foreach a in=[/routing/bgp/advertisements/print as-value proplist=peer] do={"
        ':local p ($a->"peer"); :set ($advc->$p) (($advc->$p) + 1)}',
    ]


def build_script(count_advertised: str | None = None) -> str:
    """The whole poll as one RouterOS command line."""
    session_uptime = (
        ":local up 0",
        ':if ([:typeof ($v->"uptime")] = "time") do={:set up [:tonsec ($v->"uptime")]}',
    )

    statements = [
        ":local r [/system/resource/get]",
        _put(RESOURCE),
        _foreach("/system/resource/cpu", _put(CPU)),
        _optional(_foreach("/system/health", _put(HEALTH))),
        _foreach("/interface", _put(INTERFACE)),
        _foreach_print("/routing/stats/origin", _put(ROUTE_ORIGIN)),
        _foreach("/routing/ospf/neighbor", _put(OSPF_NEIGHBOR)),
        _foreach("/routing/bgp/connection", _put(BGP_CONNECTION)),
        *_advertised_by_peer(count_advertised),
        _foreach(
            "/routing/bgp/session",
            *session_uptime,
            *_count_advertised(count_advertised),
            _put(BGP_SESSION),
        ),
        ':put "END"',
    ]

    return "; ".join(statements)


SCRIPT = build_script()


# ---------------------------------------------------------------------------
# Reading the output
# ---------------------------------------------------------------------------

Rows = dict[str, list[dict[str, str]]]


def read_records(text: str) -> Rows:
    """Script output -> {tag: [{field: value}, ...]}.

    Raises ValueError when the output was cut short (no END marker), or when
    a line has an unknown tag or the wrong number of fields.
    """
    lines = [line.strip() for line in text.replace("\r", "").splitlines()]
    lines = [line for line in lines if line]

    if not lines or lines[-1] != "END":
        raise ValueError("incomplete output")

    rows: Rows = {tag: [] for tag in RECORDS}

    for line in lines[:-1]:
        tag, *values = line.split("|")
        record = RECORDS.get(tag)

        if record is None or len(values) != len(record.fields):
            raise ValueError(f"unexpected line: {line!r}")

        rows[tag].append(dict(zip(record.fields, values)))

    return rows
