"""Transfer one checkout and its native fluid dependencies between CI runners."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


SCRIPT = "Testing/Fluid/windows_ci_source.py"
DEPS = ("stb", "moodycamel-ConcurrentQueue", "lua", "JoltPhysics", "meshoptimizer")
MESHOPT_LOCAL_PIN = "4d218f333ec7aeed581b878b69efd16f2a67924e"
MESHOPT_FALLBACK = "26ef1c8be3f554d36163c9f7e4eb7a54823e8735"


def git(repo, *args, **kwargs):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, **kwargs)


def read_git(repo, *args):
    return git(repo, *args, stdout=subprocess.PIPE).stdout


def verify_commit(repo, sha):
    if read_git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip() != sha:
        raise ValueError(f"{repo} is not at the requested commit {sha}")


def dep_pin(root, sha, name):
    entry = read_git(root, "ls-tree", sha, "--", f"third_party/{name}").split()
    if len(entry) != 4 or entry[:2] != [b"160000", b"commit"]:
        raise ValueError(f"Missing gitlink for {name}")
    return entry[2].decode()


def verify_dep(root, sha, name, actual):
    pin = dep_pin(root, sha, name)
    if actual == pin:
        return
    if name == "meshoptimizer" and pin == MESHOPT_LOCAL_PIN and actual == MESHOPT_FALLBACK:
        return
    raise ValueError(f"{name}: expected gitlink {pin}, found {actual}")


def pack(repo, sha, path):
    # Feed explicit object IDs. Traversing the commit with --revs would include
    # its parents. Gitlinks belong to separate repositories.
    objects = {sha.encode(), read_git(repo, "rev-parse", f"{sha}^{{tree}}").strip()}
    entries = read_git(repo, "ls-tree", "-rtz", sha)
    for entry in entries.split(b"\0"):
        if entry:
            mode, kind, oid = entry.partition(b"\t")[0].split()
            if kind != b"commit":
                objects.add(oid)
    with path.open("wb") as stream:
        git(repo, "-c", "pack.threads=2", "pack-objects", "--stdout",
            input=b"\n".join(sorted(objects)) + b"\n", stdout=stream)


def prepare(root, output, sha):
    verify_commit(root, sha)
    revisions = {}
    for name in DEPS:
        actual = read_git(root / "third_party" / name, "rev-parse", "HEAD^{commit}").decode().strip()
        verify_dep(root, sha, name, actual)
        revisions[name] = actual
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        temp = Path(tmp)
        archive_path = temp / "source.pyz"
        with zipfile.ZipFile(archive_path, "w") as archive:
            # A zipapp can run the restore command directly before checkout.
            archive.writestr("__main__.py", read_git(root, "show", f"{sha}:{SCRIPT}"))
            archive.writestr("revisions.json", json.dumps(revisions))
            for name, rev in [("root", sha), *revisions.items()]:
                repo = root if name == "root" else root / "third_party" / name
                print(f"Packing {name} at {rev}", flush=True)
                payload = temp / (name + ".pack")
                pack(repo, rev, payload)
                archive.write(payload, payload.name)
                payload.unlink()
        archive_path.replace(output)
    print(f"{output} ({output.stat().st_size:,} bytes)")


def checkout(payload, sha, repo):
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "--quiet", "--template=")
    git(repo, "config", "core.longpaths", "true")
    with payload.open("rb") as stream:
        git(repo, "index-pack", "--stdin", stdin=stream)
    payload.unlink()
    # The pack intentionally omits prior commits.
    (repo / ".git" / "shallow").write_bytes(sha.encode() + b"\n")
    git(repo, "-c", "core.autocrlf=false", "checkout", "--quiet", "--detach", sha)
    verify_commit(repo, sha)


def restore(source, output, sha):
    # This directory is unique to the workflow run and attempt. Publish its path
    # only after verification; moving a checked-out Git tree can fail on Windows.
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp, zipfile.ZipFile(source) as archive:
        temp = Path(tmp)
        checkout(Path(archive.extract("root.pack", temp)), sha, output)
        revisions = json.loads(archive.read("revisions.json"))
        for name in DEPS:
            actual = revisions[name]
            verify_dep(output, sha, name, actual)
            checkout(Path(archive.extract(name + ".pack", temp)), actual, output / "third_party" / name)
    print(f"Restored {sha} at {output}")


def restore_cache(cache, output, sha):
    # Read Git objects only. A shallow cache can contain the requested SHA
    # even when its worktree or an individual submodule is at another commit.
    if output.exists():
        raise ValueError(f"Restore destination must be new: {output}")
    revisions = [(cache, sha, output)]
    for name in DEPS:
        repo = cache / "third_party" / name
        if not (repo / ".git").exists():
            raise ValueError(f"Missing cached repository for {name}")
        pin = dep_pin(cache, sha, name)
        if name == "meshoptimizer" and pin == MESHOPT_LOCAL_PIN:
            if subprocess.run(["git", "-C", str(repo), "cat-file", "-e", pin + "^{commit}"],
                              stderr=subprocess.DEVNULL).returncode:
                pin = MESHOPT_FALLBACK
        revisions.append((repo, pin, output / "third_party" / name))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        payload = Path(tmp) / "cache.pack"
        output.mkdir(exist_ok=False)
        try:
            for source, rev, destination in revisions:
                pack(source, rev, payload)
                checkout(payload, rev, destination)
        except (OSError, ValueError, subprocess.CalledProcessError):
            shutil.rmtree(output)
            raise
    print(f"Restored cached commit {sha} at {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("prepare", "restore", "restore-cache"):
        p = commands.add_parser(mode)
        p.add_argument("--output", type=Path, required=True)
        p.add_argument("--sha", required=True)
        if mode == "restore":
            p.add_argument("--archive", type=Path, required=True)
        if mode == "restore-cache":
            p.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.sha):
        parser.error("--sha must be a full lowercase Git commit SHA")
    try:
        if args.mode == "prepare":
            prepare(Path(__file__).resolve().parents[2], args.output.resolve(), args.sha)
        elif args.mode == "restore-cache":
            os.environ.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
                              GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
            restore_cache(args.cache.resolve(), args.output.resolve(), args.sha)
        else:
            restore(args.archive.resolve(), args.output.resolve(), args.sha)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        sys.exit(f"Source {args.mode} failed: {error}")


if __name__ == "__main__":
    main()
