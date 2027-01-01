# Local download, verification, signing, and handoff

GitHub Actions produces **unsigned** RPMs only. All signing, repository
staging/commits, publishing, and ISO work stays local on the Aurora host.

## 1. Download and verify an Actions artifact

Requires authenticated `gh` CLI. From this repository:

```sh
scripts/fetch-artifact.sh <RUN_ID> /path/to/lunareth-artifact
```

The helper finds the `lunareth-unsigned-*` artifact for that run, downloads it,
runs `verify_artifact.py --expect-unsigned`, and prints the RPM SHA-256 values.
You can also download manually with `gh run download` and run:

```sh
python3 scripts/verify_artifact.py /path/to/lunareth-artifact --expect-unsigned
```

Do not sign an artifact whose manifest, checksums, declared outputs, or
verification checks fail.

## 2. Sign explicitly with legacy rpm-v4

Use the Lunareth signing key and verify with `rpm -K` against a temporary RPM
database containing only the Lunareth public key:

```sh
LUNARETH_SIGNING_KEY_ID=A9FE03D1ABAA25602DC9777FB2B2703C71808949 \
  scripts/sign-unsigned-rpm.sh \
  /path/to/lunareth-artifact/rpms/expat-2.10.0-1.x86_64.rpm
```

The helper mirrors Aurora's signer:

1. `rpmsign --delsign <rpm>`
2. `rpmsign --addsign --rpmv4 --key-id A9FE03D1ABAA25602DC9777FB2B2703C71808949 <rpm>`
3. import the Lunareth public key into an isolated rpmdb and run
   `rpm --dbpath <tmpdb> -K <rpm>`
4. require `digests signatures OK` and key ID suffix `b2b2703c71808949`

The equivalent explicit commands are:

```sh
rpmsign --delsign RPM
rpmsign --addsign --rpmv4 --key-id A9FE03D1ABAA25602DC9777FB2B2703C71808949 RPM
```

Signing changes the RPM bytes, so the signed RPM has a new SHA-256 and is no
longer expected to match the unsigned manifest/SHA256SUMS. Keep the unsigned
artifact for audit and record the signed checksums separately.

## 3. Local repository handoff

Phase 1 keeps repository commits and publishing manual:

1. Sign the exact verified RPM(s) on the local Aurora host.
2. Verify with `rpm -K` against the Lunareth public key.
3. Import/stage them through the local repository workflow when explicitly
   approved. `aurora sign` remains the explicit signing command for jobs that
   originate in Aurora itself; Actions artifacts are not Aurora controller jobs.
4. Check repository sync state with `~/kde-build/repo-status`.
5. When a package is added, removed, rebuilt, or re-signed, report
   **Please update the repository.** and name the changed packages.
6. Publish only manually. Do not place publish credentials in GitHub.

Do not modify `~/dbbyte_repo` unless explicitly asked. Do not automatically
rebuild ISOs or fold KDE into the base ISO.
