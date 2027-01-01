# lunareth-packages

Public package recipe and build-workflow repository for **Lunareth 1.1.5 moonshot**.

This repository is an **untrusted remote package-build worker**. GitHub-hosted
Actions runners only validate recipes and build unsigned RPMs. Signing,
repository commits, publishing, and ISO builds remain local on Aurora.

## Pipeline boundaries

- **GitHub Actions**
  - validates package metadata, source locks, recipes, and spec consistency
  - builds packages in a sanitized, network-disabled builder container
  - runs declared RPM/file verification checks
  - uploads an unsigned artifact (`manifest.json`, `SHA256SUMS`, `rpms/`, logs)
  - never receives signing keys, repository publish credentials, or B2/Cloudflare credentials
- **Local Aurora host**
  - downloads and verifies the unsigned artifact
  - explicitly signs RPMs using legacy rpm-v4 with key `A9FE03D1ABAA25602DC9777FB2B2703C71808949`
  - verifies signatures with `rpm -K` against the Lunareth public key
  - stages/commits repositories, checks `~/kde-build/repo-status`, and publishes only manually
  - builds base and KDE ISOs locally (GitHub runners are not used for ISO builds)

The base ISO is never folded with KDE packages. The release string remains
exactly **Lunareth 1.1.5 moonshot** and SELinux remains permissive/targeted.

## Repository layout

| Path | Purpose |
| --- | --- |
| `packages/core/<name>/` | Core repository package recipes |
| `packages/extra/<name>/` | Desktop/extra repository package recipes (KDE profile) |
| `profiles/` | Pinned builder profiles, rootfs archive checksums, and package snapshots |
| `policy/allowed-source-hosts.txt` | Allowlist for source download hosts |
| `scripts/validate.py` | Static PR-safe validation (stdlib Python) |
| `scripts/ci_build.py` | Network-disabled container build and artifact manifest writer |
| `scripts/verify_artifact.py` | Verifies a downloaded artifact and its checksums |
| `scripts/fetch-artifact.sh` | Downloads and verifies an unsigned artifact from an Actions run |
| `scripts/sign-unsigned-rpm.sh` | Explicit local legacy rpm-v4 signing helper |
| `images/build-builder-image.sh` | Rebuilds a sanitized builder rootfs image locally |
| `schema/` | JSON schemas for package metadata, locks, recipes, profiles, manifests |
| `docs/` | Architecture, package submission, artifact, and local handoff docs |

## Current pilot packages

- `packages/core/expat` — Expat 2.10.0 core XML library
- `packages/extra/kcalc` — KCalc 26.12.0 KDE Gear extra application

## Workflows

- `.github/workflows/validate.yml` runs on pull requests and pushes touching
  packages, profiles, policy, scripts, or schemas. It is static-only and uses
  no secrets.
- `.github/workflows/build-package.yml` is manual (`workflow_dispatch`) on
  `main` only. It requires the confirmation input `unsigned`, resolves the
  package profile, downloads the checksum-pinned builder rootfs archive,
  verifies it, imports it locally, preflights the spec, builds, verifies, and
  uploads the unsigned artifact. It does not sign or publish.

## Documentation

- [Architecture and security model](docs/architecture.md)
- [Adding or updating a package](docs/adding-a-package.md)
- [Artifact manifest format](docs/artifact-manifest.md)
- [Local download, verification, signing, and handoff](docs/local-handoff.md)
- [Builder image profiles](images/README.md)
