"""The example alerts and dashboard use only metrics the exporter produces."""

import json
import re
import subprocess
import sys

import pytest
import yaml

from helpers import ROOT
from routeros_ssh_exporter.metrics import METRICS

# Metric names in a PromQL expression (followed by a selector or a bracket).
METRIC = re.compile(r"\b((?:routeros|node|bird)_[a-z0-9_]+|up)\s*[{\[]")

DASHBOARD = ROOT / "examples/grafana/routeros.json"


def _alert_exprs():
    rules = yaml.safe_load((ROOT / "examples/alerts.yml").read_text())
    return [rule["expr"] for group in rules["groups"] for rule in group["rules"]]


def _dashboard_exprs():
    dashboard = json.loads(DASHBOARD.read_text())

    exprs = [
        target["expr"]
        for panel in dashboard["panels"]
        for target in panel.get("targets", [])
    ]
    exprs += [
        variable["definition"]
        for variable in dashboard["templating"]["list"]
        if variable["type"] == "query"
    ]
    return exprs


@pytest.mark.parametrize("exprs", [_alert_exprs, _dashboard_exprs], ids=["alerts", "dashboard"])
def test_examples_use_only_produced_metrics(exprs):
    names = {name for expr in exprs() for name in METRIC.findall(expr)}

    assert names
    assert names <= set(METRICS) | {"up"}, names - set(METRICS)


def test_dashboard_json_is_generated_from_the_builder(tmp_path):
    built = tmp_path / "routeros.json"
    builder = ROOT / "examples/grafana/build_dashboard.py"

    subprocess.run([sys.executable, str(builder), str(built)], check=True, capture_output=True)

    assert json.loads(built.read_text()) == json.loads(DASHBOARD.read_text())
