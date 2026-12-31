"""The RouterOS script and the reader of its output."""

import re

import pytest

from helpers import SAMPLE
from routeros_ssh_exporter.collect import parse
from routeros_ssh_exporter.script import SCRIPT, _ros_string, build_script


def test_health_is_optional():
    # CHR: /system/health is a settings menu without find; unguarded it
    # would abort the whole script ("bad command name find").
    assert ":do {:foreach i in=[/system/health/find] do={" in SCRIPT
    assert '($v->"value"))}} on-error={}; :foreach i in=[/interface/find]' in SCRIPT


def test_script_never_lists_or_filters_routes():
    # A print or a `where` on a route menu visits every route (~11 us each
    # on CHR).  By default the advertised routes are walked once per poll and
    # counted per peer, and the route origins are read in one print (a get
    # per origin recomputes the counts).
    assert not re.search(r"/(ip|ipv6|routing)/route\b", SCRIPT)

    assert " where " not in SCRIPT
    assert "count-only" not in SCRIPT
    assert SCRIPT.count("/routing/bgp/advertisements/print as-value proplist=peer") == 1
    assert ":foreach v in=[/routing/stats/origin/print as-value]" in SCRIPT
    assert "/routing/stats/origin/get" not in SCRIPT


def test_count_advertised_pattern_counts_only_the_named_sessions():
    # A router that exports full tables names the sessions: no full walk then.
    script = build_script("^ibgp-")

    assert "/routing/bgp/advertisements/print as-value" not in script
    assert script.count("/routing/bgp/advertisements/print count-only as-value where peer=") == 1


def test_count_advertised_pattern_is_one_escaped_string():
    script = build_script("^(ibgp|transit)-")

    assert '(($v->"name") ~ "^(ibgp|transit)-")' in script
    assert ':local adv ""' in script
    assert build_script() == SCRIPT

    # Quote and backslash escaped, no $variable expansion.
    assert _ros_string('a"b\\c$') == '"a\\"b\\\\c\\$"'


@pytest.mark.parametrize("text", [
    # cut short (the channel closed mid-poll)
    SAMPLE.replace("END", ""),
    # an array concatenated without :tostr
    "S|x-1|true|1|ip|0|0|0|0|0;S|y-1|true|1|ipv6|0|0|0|0|0\nEND",
    # unknown tag
    "X|1\nEND",
    "",
])
def test_incomplete_or_malformed_output_is_rejected(text):
    with pytest.raises(ValueError):
        parse(text)
