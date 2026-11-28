# Per-vendor version pins for `install all`

> Captured: 2026-11-28

## Context

This came up while refining epic gv-deff (gv-deff.1 handover, gv-deff.3 real-install CI job). In the `all` branch of `main()` in `templates/install`, the one `--version` is passed to `install_existing_vendor` for every vendor. So the handover has to resolve git-vendored's target from the same `--version`, and the CI job could not pin git-semver through an `all` run.

## Idea

`install all --version X` applies X to every vendor, git-vendored included. A pinned `all` run (and the gv-deff handover's resolution of the target version) therefore cannot pin one vendor without breaking the others. Options: per-vendor pins (e.g. `--version vendor=X`), or ignoring `--version` for `all` unless it is `latest`.
