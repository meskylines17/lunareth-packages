#!/usr/bin/env bash
# Explicitly sign one or more local unsigned RPMs using the Lunareth legacy
# rpm-v4 signing flow, then verify with an isolated RPM database.
#
# This mirrors Aurora's signer: rpmsign --delsign, then
# rpmsign --addsign --rpmv4 --key-id KEY_ID, then rpm -K against a temporary
# rpmdb containing only the Lunareth public key.
#
# Usage: scripts/sign-unsigned-rpm.sh RPM [RPM...]
set -euo pipefail

KEY_ID=${LUNARETH_SIGNING_KEY_ID:-A9FE03D1ABAA25602DC9777FB2B2703C71808949}

if (($# < 1)); then
    echo "usage: $0 RPM [RPM...]" >&2
    exit 2
fi

for rpm in "$@"; do
    [[ -f "$rpm" ]] || { echo "not a file: $rpm" >&2; exit 1; }
    tmpdb=$(mktemp -d "${TMPDIR:-/tmp}/lunareth-verify-XXXXXX")
    cleanup() { rm -rf -- "$tmpdb"; }
    trap cleanup EXIT

    echo "==> signing $rpm"
    rpmsign --delsign "$rpm" >/dev/null 2>&1 || true
    rpmsign --addsign --rpmv4 --key-id "$KEY_ID" "$rpm"

    rpm --dbpath "$tmpdb" --initdb >/dev/null
    gpg --batch --export --armor "$KEY_ID" > "$tmpdb/key.asc"
    rpm --dbpath "$tmpdb" --import "$tmpdb/key.asc" >/dev/null 2>&1
    out=$(rpm --dbpath "$tmpdb" -K "$rpm" 2>&1)
    printf '%s\n' "$out"
    case "$out" in
        *"digests signatures OK"*) ;;
        *) echo "rpm -K did not report valid signatures for $rpm" >&2; exit 1 ;;
    esac
    sig=$(rpm -qp --nosignature --qf '%{RSAHEADER:pgpsig}\n' "$rpm" 2>/dev/null)
    key_tail=${KEY_ID: -16}
    if ! grep -qi "Key ID $key_tail" <<<"$sig"; then
        echo "signature key mismatch for $rpm: $sig" >&2
        exit 1
    fi
    sha256sum "$rpm"
    cleanup
    trap - EXIT
done
