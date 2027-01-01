# Builder image profiles

Builder images are sanitized Lunareth package-build rootfs trees. They are
built locally and distributed as checksum-pinned GitHub release assets for
GitHub Actions to import. No signing keys, publish credentials, host home
files, Aurora state, or build workspaces are included.

## Profiles

| Profile | Source rootfs (local host) | Added RPMs |
| --- | --- | --- |
| `core-build` | Lunareth 1.1.5 base live rootfs | `cmake-4.5.1-1`, `ninja-1.13.2-1`, `diffutils-3.12-1` |
| `kde-build` | Lunareth 1.1.5 KDE live rootfs | core additions plus `extra-cmake-modules-6.30.0-1`, `gettext-1.0-1`, `gmp-devel-6.3.0-1`, `docbook-xml-4.5-1`, `docbook-xsl-1.79.1-1` |

Exact package snapshots are checked in as
`profiles/<profile>-packages.txt`.

## Rebuild locally

The script takes local host paths as arguments; they are not baked into the
image or written to public metadata.

```sh
images/build-builder-image.sh \
  --profile core-build \
  --rootfs /path/to/lunareth-base-rootfs \
  --repo-packages /path/to/core-repo/packages \
  --archive-out /tmp/core-build-rootfs.tar.gz
```

For `kde-build`, pass the KDE live rootfs and the local repository packages
directory that contains the profile RPMs. The script:

- stages the rootfs and removes host state
- installs the profile RPMs with `--noscripts --nodeps --nosignature`
- runs `ldconfig`
- imports the image into podman/docker
- smoke-tests `rpm`, `cmake`, `ninja`, `gcc`, `diff`
- writes the compressed rootfs archive; if it exceeds 2 GB it is split into
  ordered `<2 GB` parts for GitHub release assets
- updates `profiles/<profile>.json` and `profiles/<profile>-packages.txt`

## Publish release assets

Phase 1 hosts the archives as public release assets under
`meskylines17/lunareth-packages` (release tag `builder-images-v1`). Split parts
are uploaded in filename order. After upload, fill each part's `url` in the
profile JSON with the release asset URL and commit the profile update.

Example layout / assets:

- `builder-images-v1`
  - `core-build-rootfs.tar.gz`
  - `kde-build-rootfs.tar.gz.part-01`
  - `kde-build-rootfs.tar.gz.part-02`

Pinned profile checksums are the trust anchor: the workflow verifies every
part and the combined archive before import. The script also supports
`--push` to GHCR for maintainers with registry package-write credentials; the
current Phase 1 distribution does not require that token scope.
