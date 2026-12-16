"""Explicit opt-in synchronization. Never repoint an existing checkout."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from build_cross_repo_map import parse_repo_ref, parse_origin_full_name


def discover(org, limit):
    if shutil.which("gh") and subprocess.run(
        ["gh", "auth", "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode == 0:
        return subprocess.check_output(
            ["gh", "repo", "list", org, "--limit", str(limit), "--json",
             "nameWithOwner", "-q", ".[].nameWithOwner"], text=True
        ).splitlines()
    names = []
    for page in range(1, (limit + 99) // 100 + 1):
        url = f"https://api.github.com/orgs/{org}/repos?per_page=100&page={page}"
        with urllib.request.urlopen(url, timeout=30) as response:
            batch = json.load(response)
        names.extend(item["full_name"] for item in batch)
        if len(batch) < 100:
            break
    return names[:limit]


def sync(root, identity):
    owner, name = identity.split("/")
    directory = root / owner / name
    if directory.parent.is_symlink() or (directory.parent / ".git").exists():
        raise ValueError("unsafe owner directory")
    legacy = root / name
    if not directory.exists() and not directory.is_symlink() and (legacy / ".git").exists():
        directory = legacy
    if directory.is_symlink() or (directory / ".git").is_symlink():
        raise ValueError("refusing linked checkout")
    if directory.exists():
        if not (directory / ".git").is_dir() or (parse_origin_full_name(directory) or "").lower() != identity.lower():
            raise ValueError("checkout or origin mismatch")
        subprocess.run(["git", "-C", str(directory), "fetch", "--prune", "origin"], check=True)
        return "fetched"
    directory.parent.mkdir(exist_ok=True)
    subprocess.run(["git", "clone", "--quiet", f"https://github.com/{identity}.git", str(directory)], check=True)
    if (parse_origin_full_name(directory) or "").lower() != identity.lower():
        raise ValueError("new clone has no matching origin")
    return "cloned"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--org")
    source.add_argument("--repos-file", type=Path)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    if args.limit < 1 or (args.org is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", args.org)):
        parser.error("invalid organization or limit")
    lines = discover(args.org, args.limit) if args.org else args.repos_file.read_text().splitlines()
    names = {}
    for line in lines:
        ref = line.partition("#")[0].strip()
        if not ref:
            continue
        parsed = parse_repo_ref(ref)
        if (not parsed
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", parsed[0])
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", parsed[1])
                or parsed[1].lower() in (".", "..", ".git")):
            parser.error("invalid owner/repository reference")
        names["/".join(parsed).lower()] = "/".join(parsed)
    if not names:
        parser.error("no repositories discovered")
    root = args.dest.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    successes = []
    for identity in sorted(names.values()):
        try:
            result = sync(root, identity)
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            print(f"failed {identity}: {exc}", file=sys.stderr)
            continue
        successes.append(identity)
        print(result, identity)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as manifest:
        manifest.writelines(name + "\n" for name in successes)
    os.replace(manifest.name, root / ".repo-list.txt")
    print(f"Synced repositories: {len(successes)}\nFailed repositories: {len(names) - len(successes)}")
    return int(len(successes) != len(names))


if __name__ == "__main__":
    sys.exit(main())
