#!/usr/bin/env bash
# Build a sanitized Lunareth package-build rootfs image for one profile.
#
# The source rootfs is copied to a staging directory, stripped of host state,
# augmented with the profile's build-tool RPMs, imported as a local container
# image, and optionally archived for distribution as a GitHub release asset.
#
# Nothing is pushed or published unless --push is supplied explicitly.
set -euo pipefail

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
PROFILE=core-build
ROOTFS=
REPO_PACKAGES=
RUNTIME=podman
WORK_DIR=
IMAGE=
DO_PUSH=0
WRITE_PROFILE=1
ARCHIVE_OUT=
ARCHIVE_URL=

usage() {
    cat <<'EOF'
Usage: images/build-builder-image.sh --profile NAME --rootfs DIR --repo-packages DIR
                                     [--runtime podman|docker] [--image REF]
                                     [--work-dir DIR] [--archive-out FILE]
                                     [--archive-url URL] [--no-profile-write] [--push]

Profiles:
  core-build  Lunareth 1.1.5 base live rootfs + cmake, ninja, diffutils
  kde-build   Lunareth 1.1.5 KDE live rootfs + cmake, ninja, diffutils,
              extra-cmake-modules, gettext, gmp-devel, docbook-xml, docbook-xsl

--rootfs and --repo-packages are local host paths. They are never written into
the image or into public profile metadata.
EOF
}

while (($#)); do
    case "$1" in
        --profile) PROFILE=$2; shift 2 ;;
        --rootfs) ROOTFS=$2; shift 2 ;;
        --repo-packages) REPO_PACKAGES=$2; shift 2 ;;
        --runtime) RUNTIME=$2; shift 2 ;;
        --image) IMAGE=$2; shift 2 ;;
        --work-dir) WORK_DIR=$2; shift 2 ;;
        --archive-out) ARCHIVE_OUT=$2; shift 2 ;;
        --archive-url) ARCHIVE_URL=$2; shift 2 ;;
        --no-profile-write) WRITE_PROFILE=0; shift ;;
        --push) DO_PUSH=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

case "$PROFILE" in
    core-build)
        PROFILE_BASE="Lunareth 1.1.5 moonshot base live rootfs"
        EXTRA_RPMS=(
            cmake-4.5.1-1.x86_64.rpm
            ninja-1.13.2-1.x86_64.rpm
            diffutils-3.12-1.x86_64.rpm
        )
        ;;
    kde-build)
        PROFILE_BASE="Lunareth 1.1.5 moonshot KDE live rootfs"
        EXTRA_RPMS=(
            cmake-4.5.1-1.x86_64.rpm
            ninja-1.13.2-1.x86_64.rpm
            diffutils-3.12-1.x86_64.rpm
            extra-cmake-modules-6.30.0-1.x86_64.rpm
            gettext-1.0-1.x86_64.rpm
            gmp-devel-6.3.0-1.x86_64.rpm
            docbook-xml-4.5-1.x86_64.rpm
            docbook-xsl-1.79.1-1.x86_64.rpm
        )
        ;;
    *)
        echo "unsupported profile: $PROFILE" >&2
        exit 2
        ;;
esac
IMAGE=${IMAGE:-ghcr.io/meskylines17/lunareth-builder:$PROFILE}

[[ -n "$ROOTFS" ]] || { echo "--rootfs is required" >&2; exit 2; }
[[ -n "$REPO_PACKAGES" ]] || { echo "--repo-packages is required" >&2; exit 2; }
[[ -d "$ROOTFS" ]] || { echo "rootfs not found: $ROOTFS" >&2; exit 1; }
[[ -d "$REPO_PACKAGES" ]] || { echo "repo packages not found: $REPO_PACKAGES" >&2; exit 1; }
command -v "$RUNTIME" >/dev/null || { echo "runtime not found: $RUNTIME" >&2; exit 1; }

if [[ -z "$WORK_DIR" ]]; then
    WORK_DIR="$REPO_ROOT/.image-work/$PROFILE"
fi
STAGE="$WORK_DIR/root"
BOOTSTRAP="$WORK_DIR/bootstrap-rpms"
rm -rf -- "$WORK_DIR"
mkdir -p -- "$WORK_DIR" "$BOOTSTRAP" "$STAGE"

echo "==> staging $ROOTFS (profile $PROFILE)"
cp -a --reflink=auto -- "$ROOTFS/." "$STAGE/"

echo "==> sanitizing staged rootfs"
for dir in home root proc sys dev run tmp var/tmp var/cache var/log boot; do
    if [[ -L "$STAGE/$dir" ]]; then
        continue
    fi
    mkdir -p -- "$STAGE/$dir"
    find "$STAGE/$dir" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
done
rm -f -- "$STAGE/etc/machine-id" "$STAGE/etc/random-seed" \
    "$STAGE/etc/ssh/ssh_host_"* "$STAGE/etc/hostname" \
    "$STAGE/var/lib/systemd/random-seed" "$STAGE/.dockerenv"
rm -rf -- "$STAGE/etc/aurora" "$STAGE/var/lib/aurora" "$STAGE/var/lib/aurora-controller" \
    "$STAGE/var/lib/aurora-worker" "$STAGE/var/lib/aurora-signer" \
    "$STAGE/var/lib/lunareth/aurora"
mkdir -p -- "$STAGE/build/inputs" "$STAGE/build/out" "$STAGE/root"
chmod 0700 "$STAGE/root"

if [[ -n "$(find "$STAGE/home" -mindepth 1 -print -quit 2>/dev/null)" ]]; then
    echo "sanitization failed: /home is not empty" >&2
    exit 1
fi
if [[ -n "$(find "$STAGE/root" -mindepth 1 -print -quit 2>/dev/null)" ]]; then
    echo "sanitization failed: /root is not empty" >&2
    exit 1
fi
if find "$STAGE" \( -name 'private-keys-v1.d' -o -name 'secring.gpg' -o -name '*.key' \) \
    -not -path "$STAGE/usr/*" -not -path "$STAGE/etc/ssl/*" -print -quit 2>/dev/null | grep -q .; then
    echo "sanitization failed: possible private key material found" >&2
    exit 1
fi

echo "==> adding profile RPMs from $REPO_PACKAGES"
rpm_names=()
for rpm_file in "${EXTRA_RPMS[@]}"; do
    src="$REPO_PACKAGES/$rpm_file"
    [[ -f "$src" ]] || { echo "missing profile RPM: $src" >&2; exit 1; }
    cp -- "$src" "$BOOTSTRAP/"
    rpm_names+=("/rpms/$rpm_file")
done
bwrap --unshare-user --uid 0 --gid 0 \
    --bind "$STAGE" / \
    --dev /dev --proc /proc --tmpfs /tmp \
    --ro-bind "$BOOTSTRAP" /rpms \
    --setenv HOME /root --setenv PATH /usr/bin:/usr/sbin:/bin \
    --chdir / \
    /usr/bin/rpm -Uvh --noscripts --nodeps --nosignature "${rpm_names[@]}"

echo "==> refreshing dynamic linker cache"
bwrap --unshare-user --uid 0 --gid 0 \
    --bind "$STAGE" / \
    --dev /dev --proc /proc --tmpfs /tmp \
    --setenv HOME /root --setenv PATH /usr/bin:/usr/sbin:/sbin:/bin \
    --chdir / \
    /sbin/ldconfig

echo "==> recording package snapshot"
bwrap --unshare-user --uid 0 --gid 0 \
    --bind "$STAGE" / \
    --dev /dev --proc /proc --tmpfs /tmp \
    -- /usr/bin/rpm -qa 2>/dev/null | LC_ALL=C sort \
    > "$WORK_DIR/packages.txt"
cp -- "$WORK_DIR/packages.txt" "$REPO_ROOT/profiles/${PROFILE}-packages.txt"
packages_sha=$(sha256sum "$WORK_DIR/packages.txt" | awk '{print $1}')

cp -- "$WORK_DIR/packages.txt" "$STAGE/etc/lunareth-builder-packages.txt"
cat > "$STAGE/etc/lunareth-builder.json" <<EOF
{"profile":"${PROFILE}","base":"${PROFILE_BASE}","packages_file":"/etc/lunareth-builder-packages.txt"}
EOF

echo "==> importing builder image $IMAGE"
tar --numeric-owner --owner=0 --group=0 --xattrs --acls \
    --exclude='./proc/*' --exclude='./sys/*' --exclude='./dev/*' \
    -C "$STAGE" -cf - . |
    "$RUNTIME" import \
        --change 'ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' \
        --change 'ENV HOME=/root' \
        --change 'ENV LC_ALL=C' \
        --change 'ENV LANG=C' \
        --change 'WORKDIR /build' \
        --change "LABEL org.opencontainers.image.title=Lunareth ${PROFILE} builder" \
        --change "LABEL org.opencontainers.image.description=${PROFILE_BASE} plus pinned build tool RPMs" \
        --change "LABEL lunareth.profile=${PROFILE}" \
        - "$IMAGE"

echo "==> smoke testing image"
"$RUNTIME" run --rm --network none "$IMAGE" /bin/sh -c \
    'rpm --version; cmake --version | head -1; ninja --version; gcc --version | head -1; diff --version | head -1'

archive_size=0
archive_sha=
archive_parts_json=
if [[ -n "$ARCHIVE_OUT" ]]; then
    echo "==> writing compressed rootfs archive $ARCHIVE_OUT"
    mkdir -p -- "$(dirname -- "$ARCHIVE_OUT")"
    tar --numeric-owner --owner=0 --group=0 --xattrs --acls \
        --exclude='./proc/*' --exclude='./sys/*' --exclude='./dev/*' \
        -I 'gzip -1' -C "$STAGE" -cf "$ARCHIVE_OUT" .
    archive_size=$(stat -c %s "$ARCHIVE_OUT")
    archive_sha=$(sha256sum "$ARCHIVE_OUT" | awk '{print $1}')
    archive_parts_json="$WORK_DIR/archive-parts.json"
    # Keep each release asset comfortably under GitHub's 2 GiB asset limit.
    if (( archive_size > 2000000000 )); then
        echo "==> splitting archive into <2 GB release parts"
        rm -rf -- "${ARCHIVE_OUT}.parts"
        mkdir -p -- "${ARCHIVE_OUT}.parts"
        split -b 1800000000 --numeric-suffixes=1 --suffix-length=2 \
            "$ARCHIVE_OUT" "${ARCHIVE_OUT}.parts/$(basename -- "$ARCHIVE_OUT").part-"
        python3 - "$archive_parts_json" "${ARCHIVE_OUT}.parts" <<'PY_PART'
import hashlib, json, pathlib, sys
out = []
for path in sorted(pathlib.Path(sys.argv[2]).iterdir()):
    if not path.is_file():
        continue
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    out.append({"filename": path.name, "sha256": h.hexdigest(), "size": path.stat().st_size, "url": None})
pathlib.Path(sys.argv[1]).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
PY_PART
        rm -f -- "$ARCHIVE_OUT"
    else
        python3 - "$archive_parts_json" "$ARCHIVE_OUT" "$archive_sha" "$archive_size" <<'PY_PART'
import json, pathlib, sys
parts = [{"filename": pathlib.Path(sys.argv[2]).name, "sha256": sys.argv[3], "size": int(sys.argv[4]), "url": None}]
pathlib.Path(sys.argv[1]).write_text(json.dumps(parts, indent=2) + "\n", encoding="utf-8")
PY_PART
    fi
fi

digest=""
if ((DO_PUSH)); then
    echo "==> pushing $IMAGE"
    if command -v gh >/dev/null; then
        gh auth token | "$RUNTIME" login ghcr.io -u "${GHCR_USER:-meskylines17}" --password-stdin
    fi
    "$RUNTIME" push "$IMAGE"
    digest=$("$RUNTIME" image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$IMAGE" |
        awk -v img="$IMAGE" 'index($0, img "@") == 1 {sub("^[^@]*@", ""); print; exit}')
fi
image_id=$("$RUNTIME" image inspect --format '{{.Id}}' "$IMAGE")

if ((WRITE_PROFILE)); then
    python3 - "$REPO_ROOT/profiles/${PROFILE}.json" "$PROFILE" "$PROFILE_BASE" \
        "$IMAGE" "$digest" "$image_id" "$packages_sha" "$WORK_DIR/packages.txt" \
        "$REPO_PACKAGES" "${EXTRA_RPMS[@]}" \
        "$ARCHIVE_OUT" "$archive_parts_json" "$ARCHIVE_URL" "$archive_sha" "$archive_size" <<'PY'
import hashlib, json, pathlib, re, sys, datetime

(args_path, profile, base, image, digest, image_id, packages_sha,
 packages_file, repo_packages, *rest) = sys.argv[1:]
# split rest at archive fields: archive_out, parts_json, archive_url, archive_sha, archive_size
archive_out, parts_json, archive_url, archive_sha, archive_size = rest[-5:]
extra_rpms = rest[:-5]

packages = pathlib.Path(packages_file).read_text(encoding="utf-8").splitlines()
added = []
for rpm in extra_rpms:
    path = pathlib.Path(repo_packages) / rpm
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    stem = rpm[:-4]
    match = re.match(r"^(.+)-[^-]+-[^-]+\.[^.]+$", stem)
    added.append({
        "name": match.group(1) if match else stem,
        "nevra": stem,
        "sha256": h.hexdigest(),
    })

archive = None
if archive_out and archive_sha:
    parts = []
    if parts_json and pathlib.Path(parts_json).exists():
        parts = json.loads(pathlib.Path(parts_json).read_text(encoding="utf-8"))
        if archive_url and len(parts) == 1:
            parts[0]["url"] = archive_url
    if not parts:
        parts = [{
            "filename": pathlib.Path(archive_out).name,
            "sha256": archive_sha,
            "size": int(archive_size),
            "url": archive_url or None,
        }]
    archive = {
        "filename": pathlib.Path(archive_out).name,
        "url": archive_url or None,
        "sha256": archive_sha,
        "size": int(archive_size),
        "format": "rootfs-tar-gzip",
        "import": f"{profile}-rootfs.tar.gz",
        "parts": parts,
    }

data = {
    "schema_version": 1,
    "name": profile,
    "description": f"Sanitized {base} plus pinned build tool RPMs",
    "base": base,
    "added_packages": added,
    "package_count": len(packages),
    "packages_file": f"profiles/{profile}-packages.txt",
    "packages_sha256": packages_sha,
    "image": {"ref": image, "id": image_id, "digest": digest or None},
    "archive": archive,
    "sanitized_paths": [
        "/home", "/root", "/proc", "/sys", "/dev", "/run", "/tmp",
        "/var/tmp", "/var/cache", "/var/log", "/boot",
    ],
    "notes": [
        "No signing keys, publish credentials, Aurora state, host home files, or build workspaces are present.",
        "The image is imported locally as a build container; it is never granted network access.",
        "GitHub Actions pins the archive checksum from this profile file.",
    ],
    "created_at": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0).isoformat().replace("+00:00", "Z"),
}
pathlib.Path(args_path).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
fi

echo "image_id=$image_id"
echo "profile=${PROFILE}"
echo "packages=${packages_sha}"
if [[ -n "$archive_sha" ]]; then
    echo "archive=$ARCHIVE_OUT"
    echo "archive_sha256=${archive_sha}"
    echo "archive_size=${archive_size}"
    if [[ -n "$archive_parts_json" ]]; then
        echo "archive_parts=$archive_parts_json"
    fi
fi
echo "digest=${digest:-<not-pushed>}"
if [[ -z "$digest" ]]; then
    echo "note: image is available locally only (use --push for GHCR)" >&2
fi
