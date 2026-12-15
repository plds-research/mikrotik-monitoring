"""Shared test helpers.

The fixture ccr1036-sample.txt is real script output of a CCR1036 (RouterOS
7.25) with names, addresses and AS numbers replaced by documentation values.
"""

from pathlib import Path

from routeros_ssh_exporter.collect import parse

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = (ROOT / "tests/fixtures/ccr1036-sample.txt").read_text()


def samples(text=SAMPLE):
    """{(metric, sorted labels): value} of one poll's output."""
    return {
        (name, tuple(sorted(labels.items()))): value
        for name, labels, value in parse(text)
    }


def get(metric, text=SAMPLE, **labels):
    """The value of one series."""
    return samples(text)[(metric, tuple(sorted(labels.items())))]


def series(metric, text=SAMPLE):
    """[(labels, value)] of every series of one metric."""
    return [
        (dict(labels), value)
        for (name, labels), value in samples(text).items()
        if name == metric
    ]
