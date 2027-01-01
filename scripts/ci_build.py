#!/usr/bin/env python3
"""Build one lunareth-packages recipe in a network-disabled builder container.

The script implements the same recipe contract as Aurora:
  * inputs are materialized under /build/inputs/<role>
  * commands execute with cwd /build in the pinned builder image
  * outputs are collected from /build/out/
  * declared verification checks run before a manifest is written

It never signs or publishes anything. The resulting manifest explicitly marks
artifacts as unsigned.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate as pkg_validate  # noqa: E402

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_SOURCE_BYTES = 2 * 1024 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stream_command(cmd: list[str], log_path: Path, cwd: Path | None = None) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            log.write(line)
            log.flush()
            print(line, end="")
        return proc.wait()


def fetch_source(
    source: dict,
    dest_dir: Path,
    allowed_hosts: set[str],
    cache_dir: Path | None = None,
) -> tuple[Path, str]:
    filename = source["filename"]
    expected_sha = source["sha256"]
    expected_size = source["size"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    if cache_dir:
        cached = cache_dir / filename
        if cached.is_file() and cached.stat().st_size == expected_size:
            if sha256_file(cached) == expected_sha:
                shutil.copy2(cached, dest)
                return dest, str(cached)

    parsed = urlparse(source["url"])
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError(f"source URL must use https: {source['url']}")
    if not pkg_validate.host_allowed(parsed.hostname or "", allowed_hosts):
        raise RuntimeError(f"source host is not allowlisted: {parsed.hostname!r}")

    request = urllib.request.Request(
        source["url"],
        headers={"User-Agent": "lunareth-packages-ci/1"},
    )
    digest = hashlib.sha256()
    size = 0
    final_url = source["url"]
    with urllib.request.urlopen(request, timeout=120) as response:
        final_url = response.geturl()
        final_parsed = urlparse(final_url)
        if final_parsed.scheme != "https":
            raise RuntimeError(f"source redirected to non-https URL: {final_url}")
        with dest.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > expected_size or size > MAX_SOURCE_BYTES:
                    raise RuntimeError(
                        f"source {filename} exceeded expected size ({expected_size} bytes)"
                    )
                digest.update(chunk)
                handle.write(chunk)
    if size != expected_size:
        dest.unlink(missing_ok=True)
        raise RuntimeError(
            f"source {filename} size mismatch: expected {expected_size}, got {size}"
        )
    actual_sha = digest.hexdigest()
    if actual_sha != expected_sha:
        dest.unlink(missing_ok=True)
        raise RuntimeError(
            f"source {filename} sha256 mismatch: expected {expected_sha}, got {actual_sha}"
        )
    return dest, final_url


def materialize_inputs(
    pkg_dir: Path,
    recipe: dict,
    workdir: Path,
    fetched_sources: dict[str, Path],
) -> list[dict]:
    inputs_dir = workdir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for inp in recipe.get("inputs", []):
        role = inp["role"]
        ref = inp["path"]
        dest = inputs_dir / role
        if ref.startswith("@package/"):
            rel = ref[len("@package/") :]
            src = (pkg_dir / rel).resolve()
            if pkg_dir.resolve() not in src.parents and src != pkg_dir.resolve():
                raise RuntimeError(f"input {role}: path escapes package directory")
            if not src.exists():
                raise RuntimeError(f"input {role}: missing package file {rel}")
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest)
                else:
                    dest.unlink()
            if src.is_dir():
                shutil.copytree(src, dest)
            else:
                shutil.copy2(src, dest)
        elif ref.startswith("@source/"):
            source_name = ref[len("@source/") :]
            src = fetched_sources.get(source_name)
            if src is None:
                raise RuntimeError(f"input {role}: source {source_name} was not fetched")
            shutil.copy2(src, dest)
        else:
            raise RuntimeError(f"input {role}: unsupported logical path {ref!r}")
        records.append(
            {
                "role": role,
                "path": ref,
                "sha256": sha256_file(dest) if dest.is_file() else None,
                "size": dest.stat().st_size if dest.is_file() else None,
            }
        )
    return records


def image_info(runtime: str, image: str) -> dict:
    info = {"image_ref": image}
    for key, fmt in (
        ("image_id", "{{.Id}}"),
        ("repo_digests", "{{json .RepoDigests}}"),
        ("created", "{{.Created}}"),
    ):
        proc = subprocess.run(
            [runtime, "image", "inspect", "--format", fmt, image],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            info[key] = proc.stdout.strip()
    return info


def container_command(
    runtime: str,
    image: str,
    workdir: Path,
    command: list[str],
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    base = [
        runtime,
        "run",
        "--rm",
        "--network",
        "none",
        "-v",
        f"{workdir}:/build:rw",
        "-w",
        "/build",
        "--env",
        "HOME=/root",
        "--env",
        "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "--env",
        "LC_ALL=C",
        "--env",
        "FORCE_UNSAFE_CONFIGURE=1",
    ]
    for key, value in (extra_env or {}).items():
        base.extend(["--env", f"{key}={value}"])
    base.append(image)
    base.extend(command)
    return base


def run_verification(
    runtime: str,
    image: str,
    workdir: Path,
    recipe: dict,
    log_path: Path,
) -> list[dict]:
    results = []
    for check in recipe.get("verify", []):
        name = check["name"]
        kind = check["kind"]
        args = check.get("args", [])
        expect = check.get("expect", "")
        if kind == "rpm-verify":
            if not args:
                results.append({"name": name, "kind": kind, "passed": False, "detail": "missing rpm path"})
                continue
            rpm_path = args[0]
            shell = (
                "rpm -qp --nosignature --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' "
                + shlex_quote(rpm_path)
            )
            proc = subprocess.run(
                container_command(runtime, image, workdir, ["/bin/sh", "-c", shell]),
                capture_output=True,
                text=True,
            )
            actual = proc.stdout.strip()
            passed = proc.returncode == 0 and (not expect or expect in actual)
            detail = f"query={actual!r}" + (f" expect={expect!r}" if expect else "")
            results.append({"name": name, "kind": kind, "passed": passed, "detail": detail})
        elif kind == "file-list":
            if not args:
                results.append({"name": name, "kind": kind, "passed": False, "detail": "missing rpm path"})
                continue
            rpm_path = args[0]
            shell = "rpm -qpl " + shlex_quote(rpm_path)
            proc = subprocess.run(
                container_command(runtime, image, workdir, ["/bin/sh", "-c", shell]),
                capture_output=True,
                text=True,
            )
            passed = proc.returncode == 0 and (not expect or expect in proc.stdout.splitlines())
            results.append(
                {
                    "name": name,
                    "kind": kind,
                    "passed": passed,
                    "detail": f"expect={expect!r} found={passed}",
                }
            )
        elif kind == "smoke-command":
            if not args:
                results.append({"name": name, "kind": kind, "passed": False, "detail": "missing command"})
                continue
            proc = subprocess.run(
                container_command(runtime, image, workdir, args),
                capture_output=True,
                text=True,
            )
            passed = proc.returncode == 0 and (not expect or expect in proc.stdout)
            results.append(
                {
                    "name": name,
                    "kind": kind,
                    "passed": passed,
                    "detail": f"exit={proc.returncode}",
                }
            )
        else:
            results.append(
                {"name": name, "kind": kind, "passed": False, "detail": "unsupported check kind"}
            )
    with log_path.open("a", encoding="utf-8") as log:
        log.write("\n--- verification results ---\n")
        for result in results:
            log.write(f"{result['name']}: {'PASS' if result['passed'] else 'FAIL'} "
                      f"({result['kind']}) {result['detail']}\n")
    return results


def shlex_quote(value: str) -> str:
    import shlex

    return shlex.quote(value)


def write_checksums(output_dir: Path, files: list[Path]) -> None:
    lines = []
    for path in files:
        rel = path.relative_to(output_dir).as_posix()
        lines.append(f"{sha256_file(path)}  {rel}")
    (output_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True, help="package path, e.g. core/expat")
    parser.add_argument("--image", required=True, help="builder image reference")
    parser.add_argument("--runtime", default="docker", help="docker or podman")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--output-dir", default="build-output")
    parser.add_argument("--source-cache", default=os.environ.get("LUNARETH_SOURCE_CACHE", ""))
    parser.add_argument("--work-dir", default="", help="optional persistent work directory")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    pkg_rel = args.package.strip("/")
    if pkg_rel.startswith("packages/"):
        pkg_rel = pkg_rel[len("packages/") :]
    pkg_dir = repo_root / "packages" / pkg_rel
    if not pkg_dir.is_dir():
        print(f"package directory not found: {pkg_rel}", file=sys.stderr)
        return 2

    allowed_hosts = pkg_validate.load_allowed_hosts(repo_root)
    problems = pkg_validate.validate_package(pkg_dir, repo_root, allowed_hosts)
    if problems:
        print(f"validation failed for {pkg_rel}:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    meta = pkg_validate.load_json(pkg_dir / "package.json")
    lock = pkg_validate.load_json(pkg_dir / "sources.lock.json")
    recipe = pkg_validate.load_json(pkg_dir / "recipe.json")
    profile_name = meta["profile"]
    profile_path = repo_root / "profiles" / f"{profile_name}.json"
    profile_packages_path = repo_root / "profiles" / f"{profile_name}-packages.txt"

    output_dir = Path(args.output_dir).resolve()
    if output_dir.exists():
        shutil.rmtree(output_dir)
    (output_dir / "rpms").mkdir(parents=True)
    (output_dir / "logs").mkdir(parents=True)

    started = time.time()
    temp_ctx = None
    if args.work_dir:
        workdir = Path(args.work_dir).resolve()
        if workdir.exists():
            shutil.rmtree(workdir)
        workdir.mkdir(parents=True)
    else:
        # Container builds may create root-owned files in the work directory.
        # Do not fail a successful build just because the runner cannot remove them.
        temp_ctx = tempfile.TemporaryDirectory(
            prefix="lunareth-build-", ignore_cleanup_errors=True
        )
        workdir = Path(temp_ctx.name)
    (workdir / "out").mkdir(exist_ok=True)
    (workdir / "sources").mkdir(exist_ok=True)

    try:
        cache_dir = Path(args.source_cache) if args.source_cache else None
        source_records = []
        fetched_sources: dict[str, Path] = {}
        for source in lock["sources"]:
            print(f"==> fetching {source['filename']}")
            local_path, resolved_url = fetch_source(
                source, workdir / "sources", allowed_hosts, cache_dir
            )
            fetched_sources[source["filename"]] = local_path
            source_records.append(
                {
                    "filename": source["filename"],
                    "url": source["url"],
                    "resolved_url": resolved_url,
                    "sha256": source["sha256"],
                    "size": source["size"],
                }
            )

        inputs = materialize_inputs(pkg_dir, recipe, workdir, fetched_sources)
        builder = image_info(args.runtime, args.image)
        if profile_path.exists():
            builder["profile_sha256"] = sha256_file(profile_path)
        if profile_packages_path.exists():
            builder["profile_packages_sha256"] = sha256_file(profile_packages_path)

        build_log = output_dir / "logs" / "build.log"
        build_env = dict(recipe.get("env", {}))
        build_env["MAKEFLAGS"] = f"-j{recipe.get('build_jobs', 8)}"
        for idx, command in enumerate(recipe["commands"]):
            print(f"==> command {idx + 1}/{len(recipe['commands'])}: {command[0]}")
            rc = stream_command(
                container_command(args.runtime, args.image, workdir, command, build_env),
                build_log,
            )
            if rc != 0:
                print(f"build command failed with exit code {rc}", file=sys.stderr)
                return rc or 1

        verify_results = run_verification(
            args.runtime, args.image, workdir, recipe, output_dir / "logs" / "build.log"
        )
        if not all(item["passed"] for item in verify_results):
            for item in verify_results:
                if not item["passed"]:
                    print(f"verification failed: {item}", file=sys.stderr)
            return 1

        output_records = []
        copied: list[Path] = []
        for out in recipe["outputs"]:
            rel = out["path"][len("/build/out/") :]
            src = (workdir / "out" / rel).resolve()
            out_root = (workdir / "out").resolve()
            if out_root not in src.parents:
                raise RuntimeError(f"output path escapes /build/out: {out['path']}")
            if not src.is_file():
                raise RuntimeError(f"declared output missing: {out['path']}")
            dest = output_dir / "rpms" / src.name
            shutil.copy2(src, dest)
            copied.append(dest)
            output_records.append(
                {
                    "role": out.get("role", ""),
                    "kind": out["kind"],
                    "filename": src.name,
                    "sha256": sha256_file(dest),
                    "size": dest.stat().st_size,
                }
            )

        manifest = {
            "schema": "lunareth-build-manifest/v1",
            "status": "unsigned",
            "signed": False,
            "package": {
                "name": meta["name"],
                "repo": meta["repo"],
                "profile": meta["profile"],
                "version": meta["package_version"],
                "release": meta["release"],
                "summary": meta["summary"],
                "license": meta["license"],
                "upstream": meta["upstream"],
                "kind": meta["kind"],
            },
            "recipe_sha256": sha256_file(pkg_dir / "recipe.json"),
            "sources": source_records,
            "inputs": inputs,
            "builder": builder,
            "build_jobs": recipe.get("build_jobs", 8),
            "allow_network": bool(recipe.get("allow_network", False)),
            "commands": recipe["commands"],
            "env": recipe.get("env", {}),
            "outputs": output_records,
            "verification": verify_results,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "github": {
                key: os.environ.get(env_key)
                for key, env_key in (
                    ("repository", "GITHUB_REPOSITORY"),
                    ("workflow", "GITHUB_WORKFLOW"),
                    ("run_id", "GITHUB_RUN_ID"),
                    ("run_attempt", "GITHUB_RUN_ATTEMPT"),
                    ("ref", "GITHUB_REF"),
                    ("sha", "GITHUB_SHA"),
                    ("actor", "GITHUB_ACTOR"),
                    ("server_url", "GITHUB_SERVER_URL"),
                )
                if os.environ.get(env_key)
            },
        }
        manifest_path = output_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        write_checksums(output_dir, copied + [manifest_path])

        print(f"==> built {len(output_records)} unsigned rpm(s) for {meta['repo']}/{meta['name']}")
        for record in output_records:
            print(f"    {record['filename']} sha256={record['sha256']} size={record['size']}")
        print(f"    manifest: {manifest_path}")
        return 0
    finally:
        if temp_ctx is not None:
            try:
                temp_ctx.cleanup()
            except OSError as exc:
                print(
                    f"warning: could not fully remove temporary work directory: {exc}",
                    file=sys.stderr,
                )


if __name__ == "__main__":
    raise SystemExit(main())
