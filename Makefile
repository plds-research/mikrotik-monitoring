PYTHON     ?= python3
PROMETHEUS ?= docker.io/prom/prometheus:v3.5.0
ENGINE     ?= podman
IMAGE      ?= localhost/routeros-ssh-exporter:dev

.PHONY: test lint rules dashboard image reuse check

test:
	$(PYTHON) -m pytest

lint:
	ruff check .

# Unit tests of the example alert rules, with promtool from the Prometheus image.
rules:
	$(ENGINE) run --rm --network none -v "$(CURDIR)/examples:/rules:ro,z" -w /rules \
		--entrypoint promtool $(PROMETHEUS) test rules alerts.test.yml

# Regenerate the example dashboard after changing its builder.
dashboard:
	$(PYTHON) examples/grafana/build_dashboard.py examples/grafana/routeros.json

image:
	$(ENGINE) build -t $(IMAGE) -f Containerfile .

reuse:
	reuse lint

check: lint test rules reuse
