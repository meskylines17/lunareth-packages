# Architecture and security model

## Trust boundaries

GitHub Actions is treated as an untrusted remote build worker. It runs only
package compilation and artifact packaging. The following stay local on the
Aurora host and are never placed in GitHub secrets:

- Lunareth RPM signing key (`A9FE03D1ABAA25602DC9777FB2B2703C71808949`)
- repository commit/push credentials and staged repo state
- B2/Cloudflare publishing credentials
- ISO build roots and ISO outputs

A pull request cannot modify the builder image, signing key, or publishing
configuration:

- `.github/workflows/validate.yml` has `contents: read` and no secrets.
- `.github/workflows/build-package.yml` runs only via `workflow_dispatch` on
  `refs/heads/main`, with `contents: read` and no secrets.
- Builder rootfs archives are checksum-pinned in `profiles/*.json`. A package
  PR cannot change the pinned checksum without a separate reviewed profile
  change.
- Source URLs must be HTTPS and their original host must appear in
  `policy/allowed-source-hosts.txt`. Downloads are verified against the
  SHA-256 and byte size in `sources.lock.json` before use.
- Recipes use logical `@package/...` and `@source/...` input paths. Host paths
  (`/home/...`, `~/`) are rejected.
- Recipe commands run in a container with `--network none`, from a sanitized
  rootfs with no host home, Aurora state, signing keys, or build workspaces.
  Builds are capped at 8 jobs.
- Every build declares verification checks (`rpm-verify`, `file-list`, or
  `smoke-command`) that must pass before the artifact is uploaded.
- Uploaded artifacts are explicitly marked `unsigned` in `manifest.json`.

## Builder images

Two profiles are pinned:

- `core-build`: Lunareth 1.1.5 base live rootfs plus `cmake`, `ninja`, and
  `diffutils`.
- `kde-build`: Lunareth 1.1.5 KDE live rootfs plus `cmake`, `ninja`,
  `diffutils`, `extra-cmake-modules`, `gettext`, `gmp-devel`, `docbook-xml`,
  and `docbook-xsl`.

Both rootfs trees are sanitized before import: `/home`, `/root`, `/proc`,
`/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`, `/var/cache`, `/var/log`, and
`/boot` are emptied; machine-id, SSH host keys, hostname, random-seed, and
Aurora state are removed. Profile metadata contains package snapshots and
archive checksums, not host paths.

Builder rootfs archives are distributed as GitHub release assets pinned by
SHA-256 in `profiles/`. Archives over GitHub's per-asset limit are split into
ordered parts; the workflow verifies each part, concatenates them, and checks
the combined archive checksum before `docker import`. This avoids needing a
container-registry token with package-write scope for Phase 1. The builder
script can also push OCI images to GHCR when a maintainer supplies suitable
registry credentials.

## Explicit boundaries retained

- No automatic repository commits or publishing from Actions.
- No signing in Actions.
- Base and KDE ISO builds remain local Aurora jobs.
- KDE remains out of the base ISO, and the release string remains exactly
  `Lunareth 1.1.5 moonshot`.
- SELinux remains permissive/targeted.
