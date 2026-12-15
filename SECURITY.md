# Security policy

## Status

The project is experimental. Only the latest release receives fixes; there
are no maintained older branches.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's private
vulnerability reporting ("Report a vulnerability" on the repository's
Security tab). Do not open a public issue for a vulnerability.

There is no separate e-mail address for reports. A response time is not
guaranteed; reports are handled as time allows.

## Scope

In scope: the code in this repository, the container image built from the
`Containerfile`, and the example account, unit and Ansible files.

Worth knowing when assessing impact:

- The exporter only reads. Its RouterOS account is meant to have the `ssh`
  and `read` policies only, key login only, from one source address
  (`examples/routeros-user.rsc`). Anything that lets the exporter change
  router state, or that needs more than those policies, is in scope.
- The router's host key is pinned (`StrictHostKeyChecking=yes`); a changed
  key fails the poll. A way around that is in scope.
- `/metrics` has no authentication. It is meant to listen on loopback or an
  internal address; exposing it publicly is a deployment choice, not a
  vulnerability. The metrics do contain interface names, BGP connection
  names, peer AS numbers and OSPF neighbour addresses.
- Router output is untrusted input: problems parsing it (crashes, unbounded
  memory, label injection into the metrics text) are in scope.

Out of scope: RouterOS itself; report those to MikroTik.
