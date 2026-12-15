FROM docker.io/library/debian:trixie-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 9436 --home-dir /nonexistent --shell /usr/sbin/nologin routeros-ssh-exporter

# Standard library only: the package runs from its source directory.
COPY src/routeros_ssh_exporter /opt/routeros-ssh-exporter/routeros_ssh_exporter
ENV PYTHONPATH=/opt/routeros-ssh-exporter \
    PYTHONDONTWRITEBYTECODE=1

USER 9436:9436
EXPOSE 9436
ENTRYPOINT ["python3", "-m", "routeros_ssh_exporter"]
