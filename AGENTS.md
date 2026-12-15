# Notes for coding agents

- Language: English for code, comments, docs, issues and commit messages.
  Commit messages: one short line, no AI attribution.
- The exporter uses the Python standard library only (Python 3.9+) plus the
  OpenSSH client. Test-only dependencies: pytest and PyYAML.
- Code reads in logical blocks separated by blank lines: no dense one-liners,
  no lambdas for named logic, one function per area. `make lint` (ruff
  check) must pass. Do not run `ruff format` or black: they remove the blank
  lines that separate groups inside literals and calls.
- Module layout: `script.py` builds the RouterOS script and reads its output,
  `collect.py` turns rows into samples, `metrics.py` declares metrics and
  renders them, `poller.py` runs SSH, `cli.py` is the command line and HTTP.
- The script must stay O(objects): never list, filter or count-only a route
  menu (`/ip/route`, `/ipv6/route`, `/routing/route`). The only per-route
  cost allowed is the advertised count, limited by `--count-advertised`.
  `tests/test_script.py` enforces this.
- Metric names and labels are a contract shared with existing dashboards and
  alerts (node_exporter, snmp_exporter, bird_exporter). Renaming one is a
  breaking change. Never use `instance` or `job` as an exporter label.
- Every metric must be declared in `METRICS`; `tests/test_examples.py`
  checks that the example alerts and dashboard use declared metrics only.
- `examples/grafana/routeros.json` is generated: change `build_dashboard.py`
  and run `make dashboard`. Alert changes need `make rules` (promtool).
- Fixtures are real router output with every name, address and AS number
  replaced by documentation values (RFC 5737, RFC 3849, RFC 5398 and private
  ranges). Never commit a real network's output, configuration, keys or
  addresses.
- Design notes and results live outside the repository; keep only code,
  machine-readable fixtures, examples, README.md and AGENTS.md here.
