# Adding or updating a package

Each package lives under `packages/<repo>/<name>/`:

- `core` packages use profile `core-build`.
- `extra` (desktop/KDE) packages use profile `kde-build`.

Required files:

1. `package.json` — metadata validated against `schema/package.schema.json`.
2. `sources.lock.json` — source URL, HTTPS host allowlist, SHA-256, and byte size.
3. `<name>.spec` — RPM spec for `kind: package`.
4. `recipe.json` — Aurora-compatible build recipe with logical input paths.

## 1. package.json

Set `schema_version` to `1`, match `name` to the directory, and set `repo` and
`profile` consistently. `release` is a numeric string. `upstream` must be an
HTTPS URL. Keep `kind` as `package` for normal spec builds.

## 2. sources.lock.json

Every source is locked by filename, HTTPS URL, SHA-256 (64 lowercase hex), and
positive byte size. The URL host must be listed in
`policy/allowed-source-hosts.txt`; add new hosts through a reviewed policy PR.

Compute the lock values from the actual upstream tarball:

```sh
sha256sum upstream-1.2.3.tar.xz
stat -c %s upstream-1.2.3.tar.xz
```

Redirects are followed only to HTTPS. The verified file is materialized as
`/build/inputs/<role>` per the recipe.

## 3. spec

For `kind: package`, the spec filename must be `<name>.spec` and its `Name`,
`Version`, and `Release` must match `package.json` (`package_version` maps to
spec `Version`). Build in `/build/rpmbuild`, use `--nodeps` with the pinned
builder profile, and avoid host paths. Keep `BuildRequires` tokens present in
`profiles/<profile>-packages.txt`; the validator rejects unknown tool
dependencies.

Prefer staging into `%{buildroot}` and using an explicit `%files` list or
`%files -f` manifest (as `kcalc` does). Do not ship build-id links unless the
file list includes them.

## 4. recipe.json

Recipe inputs use only logical paths:

- `@package/<relative-file>` for files checked into the package directory
- `@source/<filename>` for a file in `sources.lock.json`

Every locked source must be referenced. Commands must not reference host home
paths and must run with `allow_network: false` (or omit it). Outputs must be
files under `/build/out/`. `build_jobs` is 1–8.

Declare at least one `verify` check so the workflow fails before upload if an
expected file is missing or the RPM NEVRA is wrong.

## 5. Validate locally

From the repository root:

```sh
python3 scripts/validate.py --all
```

To also run `rpmspec -P` at the end of validation with a local builder image:

```sh
python3 scripts/validate.py --package core/expat \
  --preflight --runtime podman \
  --image ghcr.io/meskylines17/lunareth-builder:core-build
```

Pull requests run the static validator only; builder-image preflight runs in
the manual build workflow.

## 6. Build the unsigned package

After the change is reviewed and merged to `main`, dispatch the manual
`Build unsigned package` workflow with the package path (for example
`core/expat` or `extra/kcalc`) and confirmation `unsigned`. The workflow:
preflights the spec, builds with the pinned profile image, verifies declared
checks, writes `manifest.json` + `SHA256SUMS`, and uploads the unsigned
artifact. It does not sign or publish.
