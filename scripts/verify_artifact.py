#!/usr/bin/env python3
"""Verify a downloaded lunareth-packages build artifact.

Checks:
  * manifest schema and signed/unsigned expectations
  * SHA256SUMS covers manifest.json and every declared output
  * every declared output exists in rpms/, with matching size and SHA-256
  * recipe_sha256 matches the checked-out package recipe when available
  * every declared verification check passed
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NEVRA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]*$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_basename(value: str) -> bool:
    return bool(value) and Path(value).name == value and value not in (".", "..")


def verify(root: Path, expect_unsigned: bool, expect_signed: bool, repo_root: Path | None) -> list[str]:
    problems: list[str] = []
    manifest_path = root / "manifest.json"
    sums_path = root / "SHA256SUMS"
    if not manifest_path.is_file():
        return [f"missing manifest: {manifest_path}"]
    if not sums_path.is_file():
        return [f"missing checksums: {sums_path}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"invalid manifest.json: {exc}"]
    if manifest.get("schema") != "lunareth-build-manifest/v1":
        problems.append(f"unexpected manifest schema {manifest.get('schema')!r}")
    status = manifest.get("status")
    signed = manifest.get("signed")
    if expect_unsigned and (status != "unsigned" or signed is not False):
        problems.append(f"expected unsigned artifact, manifest says status={status!r} signed={signed!r}")
    if expect_signed and (status != "signed" or signed is not True):
        problems.append(f"expected signed artifact, manifest says status={status!r} signed={signed!r}")
    if status == "unsigned" and signed is not False:
        problems.append("manifest status/signed fields disagree")
    if status == "signed" and signed is not True:
        problems.append("manifest status/signed fields disagree")

    package = manifest.get("package") or {}
    for key in ("name", "repo", "profile", "version", "release"):
        if not isinstance(package.get(key), str) or not package[key]:
            problems.append(f"manifest package.{key} is missing")
    if package.get("repo") not in ("core", "extra"):
        problems.append("manifest package.repo must be core or extra")

    outputs = manifest.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        problems.append("manifest has no outputs")
        outputs = []

    # Parse SHA256SUMS strictly.
    sums: dict[str, str] = {}
    for lineno, line in enumerate(sums_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            problems.append(f"SHA256SUMS line {lineno}: malformed")
            continue
        digest, rel = parts[0], parts[1].lstrip("*")
        if not SHA256_RE.match(digest):
            problems.append(f"SHA256SUMS line {lineno}: invalid digest")
            continue
        if rel.startswith("/") or ".." in Path(rel).parts:
            problems.append(f"SHA256SUMS line {lineno}: unsafe path {rel!r}")
            continue
        if rel in sums:
            problems.append(f"SHA256SUMS line {lineno}: duplicate entry {rel!r}")
            continue
        sums[rel] = digest

    for required in ("manifest.json",):
        if required not in sums:
            problems.append(f"SHA256SUMS does not cover {required}")

    actual_manifest_sha = sha256_file(manifest_path)
    if sums.get("manifest.json") != actual_manifest_sha:
        problems.append("manifest.json does not match SHA256SUMS")

    output_records: list[dict] = []
    for idx, out in enumerate(outputs):
        if not isinstance(out, dict):
            problems.append(f"outputs[{idx}] is not an object")
            continue
        filename = out.get("filename")
        if not isinstance(filename, str) or not safe_basename(filename):
            problems.append(f"outputs[{idx}] has unsafe filename {filename!r}")
            continue
        rel = f"rpms/{filename}"
        path = root / rel
        if not path.is_file():
            problems.append(f"declared output missing: {rel}")
            continue
        actual_sha = sha256_file(path)
        actual_size = path.stat().st_size
        if out.get("sha256") != actual_sha:
            problems.append(f"{rel}: sha256 mismatch with manifest")
        if out.get("size") != actual_size:
            problems.append(f"{rel}: size mismatch with manifest")
        if sums.get(rel) != actual_sha:
            problems.append(f"{rel}: sha256 mismatch with SHA256SUMS")
        if not isinstance(out.get("kind"), str) or not out["kind"]:
            problems.append(f"{rel}: missing kind")
        output_records.append(out)

    for rel in sums:
        if rel not in ("manifest.json",) and not rel.startswith("rpms/"):
            problems.append(f"SHA256SUMS contains unexpected entry {rel!r}")
        if rel.startswith("rpms/") and rel not in {f"rpms/{o.get('filename')}" for o in output_records}:
            problems.append(f"SHA256SUMS contains undeclared rpm entry {rel!r}")

    verification = manifest.get("verification")
    if not isinstance(verification, list):
        problems.append("manifest verification results missing")
    else:
        for item in verification:
            if not isinstance(item, dict) or item.get("passed") is not True:
                problems.append(f"declared verification check failed: {item}")

    if repo_root is not None and package.get("repo") and package.get("name"):
        recipe = repo_root / "packages" / package["repo"] / package["name"] / "recipe.json"
        if recipe.is_file() and manifest.get("recipe_sha256"):
            if sha256_file(recipe) != manifest["recipe_sha256"]:
                problems.append("recipe_sha256 does not match checked-out package recipe.json")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("artifact_dir", help="downloaded artifact directory")
    parser.add_argument("--expect-unsigned", action="store_true")
    parser.add_argument("--expect-signed", action="store_true")
    parser.add_argument("--allow-unsigned", action="store_true", help="accept unsigned artifacts")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    args = parser.parse_args()
    if args.expect_unsigned and args.expect_signed:
        parser.error("--expect-unsigned and --expect-signed are mutually exclusive")
    if args.allow_unsigned:
        args.expect_unsigned = True
    root = Path(args.artifact_dir).resolve()
    repo_root = Path(args.repo_root).resolve() if args.repo_root else None
    problems = verify(root, args.expect_unsigned, args.expect_signed, repo_root)
    if problems:
        print(f"FAIL {root}")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    pkg = manifest["package"]
    print(
        f"OK   {pkg['repo']}/{pkg['name']} "
        f"{pkg['version']}-{pkg['release']} status={manifest['status']} "
        f"outputs={len(manifest['outputs'])}"
    )
    for out in manifest["outputs"]:
        print(f"     {out['filename']} sha256={out['sha256']} size={out['size']}")
    builder = manifest.get("builder") or {}
    print(f"     builder={builder.get('image_ref')} id={builder.get('image_id')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
