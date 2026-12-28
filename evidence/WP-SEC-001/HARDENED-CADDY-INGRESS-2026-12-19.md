# Hardened Caddy ingress failure and campaign handoff

Date: 2026-12-19
Work package: WP-SEC-001
Status: implementation prepared; full-profile CI verification pending

## Current-main failure

Main `ec439a42ab48e1ca7b9749efc3ab55e1d60b94d6` (merged #494) failed the
full-profile integration job in [run 50396556291](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/50396556291):
the ingress container repeatedly logged `exec /usr/bin/caddy: operation not
permitted`, and the `full` Compose profile did not become healthy.

The current `caddy:2.11.1-alpine` image marks `/usr/bin/caddy` with
`cap_net_bind_service=ep` (`getcap` in the image reported this exact value). The
Compose ingress service runs as UID/GID `100:100`, drops all capabilities, and
sets `no-new-privileges:true`. The file capability is incompatible with that
container capability boundary and the kernel rejects the executable. The host
Docker daemon reports its normal AppArmor default profile, built-in seccomp,
and cgroup namespaces; no host relaxation is part of the fix.

An initial derived image removed the file capability by copying the binary, but
the full-profile run on branch commit `992a2ddb66d92cc0ae91dc815755adb6ecc05f5f`
showed Caddy's help output. The base image's default command begins with the
word `caddy`; changing its entrypoint without replacing that command passed the
extra `caddy` argument to the binary. The current implementation sets Caddy's
`run --config /etc/caddy/Caddyfile --adapter caddyfile` arguments explicitly.

## Implemented security-preserving correction

- Copy Caddy to `/usr/bin/caddy-unprivileged`, which has no file capability.
- Explicitly set the Caddy run arguments for that entrypoint.
- Keep the service at UID/GID `100:100`, `cap_drop: ALL`, and
  `no-new-privileges:true`; no capability is added and no privilege is widened.
- Keep `/data` and `/config` owned by the non-root runtime identity.
- Register the derived image in the release manifest. PR #504 made release
  registry tests derive service counts from that canonical manifest and merged
  at `11abd9618bbc0ec6c825951f7e2ee57bb715ebc4`.

## Verification and limits

- WP-SEC-001 Compose unit tests: 201 passed, 58 integration tests deselected.
- WP-CICD-002 release tooling unit tests: 131 passed, 7 integration tests
  deselected.
- `cap_release registry-check`: PASS.
- `projectctl validate`: PASS.
- The requested isolated local Docker reproduction was attempted with no network,
  a read-only root filesystem, temporary writable paths, UID/GID 100:100, all
  capabilities dropped, and `no-new-privileges:true`. This host's Docker daemon
  left those one-off test containers in `created`/`dead` before the process
  emitted output. Those exact test containers were removed; no Compose project,
  shared acceptance stack, volume, or unrelated container was stopped or changed.
- The root-cause reproduction is the real full-profile CI failure above. A
  fresh full-profile run with the explicit command and authenticated TLS test
  remains required before accepting the fix.

## Campaign 02 handoff

Affected branches must use the post-fix full-profile result before treating a
runtime test as accepted: #377 (`WP-HITL-005`), #443 (`WP-UI-006`), #414
(`WP-ML-005`), and #384 (`WP-CORE-005`). The full-profile integration suite now
also obtains Caddy's CA from the exact Compose ingress container, verifies the
TLS certificate for `localhost`, and requests a Keycloak client-credentials
token through that TLS endpoint. No token or credential is written to evidence.

When the WP-SEC-001 change merges, Campaign 02 owners should re-run their
applicable current-head integration suites and retain each work package's own
acceptance and lifecycle evidence. This handoff records the shared runtime
blocker; it does not declare those work packages DONE.
