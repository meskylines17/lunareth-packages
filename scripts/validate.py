#!/usr/bin/env python3
"""Validate lunareth-packages package submissions.

This script is dependency-free (Python standard library only) so it works on
plain GitHub-hosted Ubuntu runners. It checks metadata, source locks, recipe
sandbox rules, spec consistency, and optionally runs rpmspec preflight inside
the pinned builder image.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT_DEFAULT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+._-]*$")
ROLE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HOST_PATH_RE = re.compile(r"(?:/home/[A-Za-z0-9_.-]+|~/)")


def load_json(path: Path):
    def no_duplicates(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"duplicate JSON key {key!r}")
            out[key] = value
        return out

    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=no_duplicates)


def load_allowed_hosts(repo_root: Path) -> set[str]:
    path = repo_root / "policy" / "allowed-source-hosts.txt"
    hosts = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                hosts.add(line.lower())
    return hosts


def host_allowed(host: str, allowed: set[str]) -> bool:
    host = host.lower()
    if host in allowed:
        return True
    for pattern in allowed:
        if pattern.startswith("*.") and host.endswith(pattern[1:]):
            return True
    return False


def safe_child(base: Path, relative: str, label: str, problems: list[str]) -> Path | None:
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        problems.append(f"{label}: unsafe path {relative!r}")
        return None
    candidate = (base / relative).resolve()
    base_resolved = base.resolve()
    if candidate != base_resolved and base_resolved not in candidate.parents:
        problems.append(f"{label}: path escapes package directory: {relative!r}")
        return None
    if not candidate.exists():
        problems.append(f"{label}: referenced file does not exist: {relative!r}")
        return None
    return candidate


def package_profile_ok(repo: str, profile: str) -> bool:
    return (repo == "core" and profile == "core-build") or (
        repo == "extra" and profile == "kde-build"
    )


def profile_package_names(repo_root: Path, profile: str) -> set[str] | None:
    path = repo_root / "profiles" / f"{profile}-packages.txt"
    if not path.exists():
        return None
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^(.+)-[^-]+-[^-]+\.[^.]+$", line)
        if match:
            names.add(match.group(1))
        else:
            names.add(line)
    return names


def validate_spec(
    pkg_dir: Path, meta: dict, profile_packages: set[str] | None
) -> tuple[list[str], str | None]:
    problems: list[str] = []
    spec_path = pkg_dir / f"{meta.get('name', '')}.spec"
    if not spec_path.exists():
        return [f"missing spec file {spec_path.name}"], None
    text = spec_path.read_text(encoding="utf-8")
    if HOST_PATH_RE.search(text):
        problems.append("spec references host home path (/home/... or ~/)")

    def field(name: str) -> str | None:
        match = re.search(rf"^{re.escape(name)}:\s*(.+?)\s*$", text, re.MULTILINE)
        return match.group(1) if match else None

    name = field("Name")
    version = field("Version")
    release = field("Release")
    if name != meta.get("name"):
        problems.append(f"spec Name {name!r} does not match package name {meta.get('name')!r}")
    if version != meta.get("package_version"):
        problems.append(
            f"spec Version {version!r} does not match package_version {meta.get('package_version')!r}"
        )
    if release != meta.get("release"):
        problems.append(f"spec Release {release!r} does not match release {meta.get('release')!r}")

    seen_requires: set[str] = set()
    for match in re.finditer(r"^BuildRequires:\s*(.+?)\s*$", text, re.MULTILINE | re.IGNORECASE):
        value = match.group(1).strip()
        token = value.split()[0].rstrip(",")
        if token in seen_requires or not token:
            continue
        seen_requires.add(token)
        if "%{" in token or token.startswith("rpmlib(") or "/" in token:
            continue
        if profile_packages is not None and token not in profile_packages:
            problems.append(
                f"BuildRequires {token!r} is not installed in profile package snapshot"
            )
    return problems, str(spec_path)


def validate_package(pkg_dir: Path, repo_root: Path, allowed_hosts: set[str]) -> list[str]:
    problems: list[str] = []
    rel = pkg_dir.relative_to(repo_root).as_posix()
    if pkg_dir.parent.parent.name != "packages":
        return [f"{rel}: package must live under packages/<repo>/<name>/"]
    repo_dir = pkg_dir.parent.name
    if repo_dir not in ("core", "extra"):
        return [f"{rel}: parent repo directory must be core or extra"]

    for p in pkg_dir.rglob("*"):
        if p.is_symlink():
            target = p.resolve()
            if pkg_dir.resolve() not in target.parents and target != pkg_dir.resolve():
                problems.append(f"symlink escapes package directory: {p.relative_to(pkg_dir)}")

    package_json = pkg_dir / "package.json"
    lock_json = pkg_dir / "sources.lock.json"
    recipe_json = pkg_dir / "recipe.json"
    for required in (package_json, lock_json, recipe_json):
        if not required.exists():
            problems.append(f"missing required file {required.name}")
    if problems:
        return problems

    try:
        meta = load_json(package_json)
    except Exception as exc:
        return [f"package.json: {exc}"]
    try:
        lock = load_json(lock_json)
    except Exception as exc:
        return [f"sources.lock.json: {exc}"]
    try:
        recipe = load_json(recipe_json)
    except Exception as exc:
        return [f"recipe.json: {exc}"]

    allowed_meta = {
        "schema_version",
        "name",
        "repo",
        "profile",
        "package_version",
        "release",
        "summary",
        "license",
        "upstream",
        "maintainers",
        "kind",
    }
    unknown = set(meta) - allowed_meta
    if unknown:
        problems.append(f"package.json: unknown fields {sorted(unknown)}")
    if meta.get("schema_version") != 1:
        problems.append("package.json: schema_version must be 1")
    name = meta.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        problems.append("package.json: invalid name")
        name = pkg_dir.name
    if name != pkg_dir.name:
        problems.append(f"package.json: name {name!r} != directory {pkg_dir.name!r}")
    if meta.get("repo") != repo_dir:
        problems.append(f"package.json: repo must be {repo_dir!r}")
    profile = meta.get("profile")
    if not isinstance(profile, str) or not package_profile_ok(repo_dir, profile):
        problems.append(
            f"package.json: profile {profile!r} does not match repo {repo_dir!r} "
            "(core=core-build, extra=kde-build)"
        )
    if not isinstance(meta.get("package_version"), str) or not meta["package_version"].strip():
        problems.append("package.json: package_version is required")
    if not isinstance(meta.get("release"), str) or not meta["release"].isdigit():
        problems.append("package.json: release must be a numeric string")
    for field_name in ("summary", "license"):
        if not isinstance(meta.get(field_name), str) or not meta[field_name].strip():
            problems.append(f"package.json: {field_name} is required")
    upstream = meta.get("upstream")
    parsed_upstream = urlparse(upstream) if isinstance(upstream, str) else None
    if not parsed_upstream or parsed_upstream.scheme != "https" or not parsed_upstream.netloc:
        problems.append("package.json: upstream must be an https URL")
    maintainers = meta.get("maintainers")
    if not isinstance(maintainers, list) or not maintainers or not all(
        isinstance(m, str) and m for m in maintainers
    ):
        problems.append("package.json: maintainers must be a non-empty list")
    kind = meta.get("kind")
    if kind not in ("package", "repackage"):
        problems.append("package.json: kind must be package or repackage")

    # Source lock validation
    if lock.get("version") != 1:
        problems.append("sources.lock.json: version must be 1")
    if lock.get("package") != name:
        problems.append("sources.lock.json: package must match package name")
    sources = lock.get("sources")
    locked_sources: dict[str, dict] = {}
    if not isinstance(sources, list) or not sources:
        problems.append("sources.lock.json: sources must be a non-empty list")
        sources = []
    for idx, source in enumerate(sources):
        label = f"sources.lock.json: sources[{idx}]"
        if not isinstance(source, dict):
            problems.append(f"{label}: must be an object")
            continue
        filename = source.get("filename")
        if not isinstance(filename, str) or Path(filename).name != filename or filename in (".", ".."):
            problems.append(f"{label}: filename must be a safe basename")
            continue
        if filename in locked_sources:
            problems.append(f"{label}: duplicate filename {filename!r}")
        url = source.get("url")
        parsed = urlparse(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.netloc:
            problems.append(f"{label}: url must use https")
        elif not host_allowed(parsed.hostname or "", allowed_hosts):
            problems.append(f"{label}: source host {parsed.hostname!r} is not allowlisted")
        if not isinstance(source.get("sha256"), str) or not SHA256_RE.match(source["sha256"]):
            problems.append(f"{label}: sha256 must be 64 lowercase hex characters")
        if not isinstance(source.get("size"), int) or source.get("size", 0) <= 0:
            problems.append(f"{label}: size must be a positive integer")
        locked_sources[filename] = source

    # Recipe validation (compatible with Aurora recipe schema)
    allowed_recipe = {
        "version",
        "name",
        "kind",
        "repo",
        "target",
        "profile",
        "description",
        "inputs",
        "commands",
        "outputs",
        "env",
        "build_jobs",
        "allow_network",
        "verify",
        "cache",
    }
    unknown = set(recipe) - allowed_recipe
    if unknown:
        problems.append(f"recipe.json: unknown fields {sorted(unknown)}")
    if recipe.get("version") != 1:
        problems.append("recipe.json: version must be 1")
    if recipe.get("name") != name:
        problems.append("recipe.json: name must match package name")
    if recipe.get("kind") != kind:
        problems.append("recipe.json: kind must match package.json kind")
    if recipe.get("repo") != repo_dir:
        problems.append(f"recipe.json: repo must be {repo_dir!r}")
    if recipe.get("profile") != profile:
        problems.append("recipe.json: profile must match package.json profile")
    if recipe.get("allow_network") is True:
        problems.append("recipe.json: allow_network must be false or omitted")

    host_checked: list[tuple[str, str]] = []
    commands = recipe.get("commands")
    if not isinstance(commands, list) or not commands:
        problems.append("recipe.json: at least one command is required")
        commands = []
    for i, cmd in enumerate(commands):
        if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) for a in cmd):
            problems.append(f"recipe.json: commands[{i}] must be a non-empty string array")
            continue
        for j, arg in enumerate(cmd):
            host_checked.append((f"commands[{i}][{j}]", arg))
    env = recipe.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        problems.append("recipe.json: env must map strings to strings")
        env = {}
    for key, value in env.items():
        host_checked.append((f"env.{key}", value))
    verify = recipe.get("verify", [])
    if not isinstance(verify, list):
        problems.append("recipe.json: verify must be a list")
        verify = []
    for i, check in enumerate(verify):
        if not isinstance(check, dict) or not check.get("name") or not check.get("kind"):
            problems.append(f"recipe.json: verify[{i}] needs name and kind")
            continue
        args = check.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            problems.append(f"recipe.json: verify[{i}].args must be a string array")
            continue
        for j, arg in enumerate(args):
            host_checked.append((f"verify[{i}].args[{j}]", arg))
    for field_name, value in host_checked:
        if HOST_PATH_RE.search(value) or value.startswith("~"):
            problems.append(f"recipe.json: {field_name} references a host home path")

    outputs = recipe.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        problems.append("recipe.json: at least one output is required")
        outputs = []
    for i, out in enumerate(outputs):
        if not isinstance(out, dict) or not isinstance(out.get("path"), str) or not out.get("kind"):
            problems.append(f"recipe.json: outputs[{i}] needs path and kind")
        elif not out["path"].startswith("/build/out/") or ".." in Path(out["path"]).parts:
            problems.append(f"recipe.json: outputs[{i}].path must be under /build/out/")
        elif not (out["path"].startswith("/build/out/") and len(out["path"]) > len("/build/out/")):
            problems.append(f"recipe.json: outputs[{i}].path must name a file under /build/out/")
    build_jobs = recipe.get("build_jobs", 8)
    if not isinstance(build_jobs, int) or build_jobs < 1 or build_jobs > 8:
        problems.append("recipe.json: build_jobs must be between 1 and 8")

    inputs = recipe.get("inputs", [])
    if not isinstance(inputs, list):
        problems.append("recipe.json: inputs must be a list")
        inputs = []
    seen_roles: set[str] = set()
    used_sources: set[str] = set()
    for i, inp in enumerate(inputs):
        label = f"recipe.json: inputs[{i}]"
        if not isinstance(inp, dict):
            problems.append(f"{label}: must be an object")
            continue
        role = inp.get("role")
        path = inp.get("path")
        if not isinstance(role, str) or not ROLE_RE.match(role) or ".." in role:
            problems.append(f"{label}: invalid role {role!r}")
        elif role in seen_roles:
            problems.append(f"{label}: duplicate role {role!r}")
        else:
            seen_roles.add(role)
        if not isinstance(path, str):
            problems.append(f"{label}: path is required")
            continue
        if path.startswith("@package/"):
            safe_child(pkg_dir, path[len("@package/") :], label, problems)
        elif path.startswith("@source/"):
            source_name = path[len("@source/") :]
            if source_name not in locked_sources:
                problems.append(f"{label}: source {source_name!r} not present in sources.lock.json")
            else:
                used_sources.add(source_name)
        else:
            problems.append(
                f"{label}: path must start with @package/ or @source/ (got {path!r})"
            )
    for source_name in locked_sources:
        if source_name not in used_sources:
            problems.append(f"sources.lock.json: source {source_name!r} is not referenced by recipe")

    profile_packages = profile_package_names(repo_root, profile) if isinstance(profile, str) else None
    if profile_packages is None:
        problems.append(f"profile package snapshot missing for {profile!r}")
    if kind == "package":
        spec_problems, _ = validate_spec(pkg_dir, meta, profile_packages)
        problems.extend(f"{name}.spec: {problem}" for problem in spec_problems)
    return problems


def find_packages(repo_root: Path, targets: list[str] | None) -> list[Path]:
    packages_root = repo_root / "packages"
    if targets:
        result = []
        for target in targets:
            target = target.strip("/")
            if target.startswith("packages/"):
                target = target[len("packages/") :]
            pkg_dir = packages_root / target
            result.append(pkg_dir)
        return result
    result = []
    for repo in ("core", "extra"):
        repo_dir = packages_root / repo
        if not repo_dir.exists():
            continue
        for child in sorted(repo_dir.iterdir()):
            if child.is_dir():
                result.append(child)
    return result


def run_preflight(
    pkg_dir: Path,
    repo_root: Path,
    runtime: str,
    image: str,
    profile: str,
) -> list[str]:
    problems: list[str] = []
    spec_name = f"{pkg_dir.name}.spec"
    if not (pkg_dir / spec_name).exists():
        return problems
    rel_spec = (pkg_dir / spec_name).relative_to(repo_root).as_posix()
    cmd = [
        runtime,
        "run",
        "--rm",
        "--network",
        "none",
        "-v",
        f"{repo_root}:/repo:ro",
        "-w",
        "/repo",
        image,
        "rpmspec",
        "-P",
        f"/repo/{rel_spec}",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except Exception as exc:
        return [f"preflight failed to start {runtime}: {exc}"]
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        problems.append(
            "rpmspec preflight failed"
            + (f": {detail[-1]}" if detail else f" (exit {proc.returncode})")
        )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", default=str(REPO_ROOT_DEFAULT))
    parser.add_argument("--all", action="store_true", help="validate every package (default)")
    parser.add_argument("--package", action="append", help="package path, e.g. core/expat")
    parser.add_argument("--preflight", action="store_true", help="run rpmspec in the builder image")
    parser.add_argument("--runtime", default="docker", help="container runtime for preflight")
    parser.add_argument("--image", default="", help="builder image for preflight")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    targets = None if args.all or not args.package else args.package
    allowed_hosts = load_allowed_hosts(repo_root)
    packages = find_packages(repo_root, targets)
    if not packages:
        print("No packages found", file=sys.stderr)
        return 1
    if args.preflight and not args.image:
        print("--preflight requires --image", file=sys.stderr)
        return 2

    failed = False
    for pkg_dir in packages:
        if not pkg_dir.is_dir():
            print(f"FAIL {pkg_dir}: package directory does not exist")
            failed = True
            continue
        problems = validate_package(pkg_dir, repo_root, allowed_hosts)
        if not problems and args.preflight:
            try:
                profile = load_json(pkg_dir / "package.json").get("profile", "")
            except Exception:
                profile = ""
            problems.extend(run_preflight(pkg_dir, repo_root, args.runtime, args.image, profile))
        label = pkg_dir.relative_to(repo_root / "packages").as_posix()
        if problems:
            failed = True
            print(f"FAIL {label}")
            for problem in problems:
                print(f"  - {problem}")
        else:
            print(f"OK   {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
