# Artifact manifest format

Every successful `build-package.yml` run uploads one artifact named
`lunareth-unsigned-<repo>-<name>-<run_id>-<run_attempt>` containing:

```
manifest.json
SHA256SUMS
rpms/<declared-rpm-files>
logs/build.log
```

`manifest.json` uses `"schema": "lunareth-build-manifest/v1"`, described by
`schema/build-manifest.schema.json`. Important fields:

- `status`: always `unsigned` from Actions; `signed` is always `false`
- `signed`: boolean, false for Actions artifacts
- `package`: repo, name, profile, version, release, summary, license, upstream, kind
- `recipe_sha256`: SHA-256 of the checked-in package `recipe.json`
- `sources`: locked filename, original URL, resolved final URL, SHA-256, size
- `inputs`: materialized package/source roles with SHA-256 and size
- `builder`: builder image reference/id, profile metadata hashes
- `build_jobs`: number of CPU jobs used (max 8)
- `allow_network`: always `false`
- `commands` / `env`: exact recipe that ran
- `outputs`: each RPM filename, role, kind, SHA-256, size
- `verification`: declared checks with pass/fail and detail
- `github`: workflow run metadata when built in Actions
- `started_at` / `finished_at`: UTC timestamps

`SHA256SUMS` covers every RPM in `rpms/` and `manifest.json` (not `logs/`).
`verify_artifact.py` checks the manifest schema, signed/unsigned expectation,
checksums, sizes, declared verification results, and recipe hash against the
checked-out package recipe.

Example verification:

```sh
python3 scripts/verify_artifact.py build-output --expect-unsigned
```
