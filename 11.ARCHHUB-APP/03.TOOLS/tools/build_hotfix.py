"""Build the existing release channel's changed-file asset; never publish here."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

PRODUCT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PRODUCT / "01.APP"))
from nodelang.quiet_update import HOTFIX_ASSET, hotfix_path

PREFIX = "11.ARCHHUB-APP/01.APP/"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def revision(repo, value):
    return git(repo, "rev-parse", "--verify", "--end-of-options", value + "^{commit}").decode().strip()


def _studio_snapshot(repo, rev, destination):
    """Run the same pinned Studio compiler as Setup, using this checkout's locked npm packages."""
    import io
    import tarfile
    paths = [PREFIX + "nodelang/studio", "11.ARCHHUB-APP/03.TOOLS/packaging",
             "11.ARCHHUB-APP/package.json", "11.ARCHHUB-APP/package-lock.json"]
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", rev, *paths))) as archive:
        archive.extractall(destination, filter="data")
    product = destination / "11.ARCHHUB-APP"
    env = {**os.environ, "ARCHHUB_NODE_MODULES": str(PRODUCT / "node_modules"),
           "ARCHHUB_DESIGN_SOURCE": str(destination / "no-external-design")}
    subprocess.run(["node", str(product / "03.TOOLS/packaging/compile_studio.cjs")], env=env, check=True)
    root = product / "01.APP"
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in (root / "nodelang/studio").rglob("*") if p.is_file()}


def build(repo, before, after, build_ids, number, output, *, created_at=None, expires_at=None):
    repo = Path(repo)
    branch = git(repo, "branch", "--show-current").decode().strip()
    head, before, after = (revision(repo, value) for value in ("HEAD", before, after))
    if ((branch != "main" and not (not branch and os.environ.get("GITHUB_REF") == "refs/heads/main"))
            or head != after or git(repo, "rev-parse", "main").decode().strip() != after):
        raise ValueError("hotfix packages are built from current main only")
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", before, after], check=True)
    import re
    if (not build_ids or any(not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", b) for b in build_ids)
            or number <= 0):
        raise ValueError("exact installed BUILD_IDs and increasing hotfix number required")
    changed = git(repo, "diff", "--name-only", "--no-renames", "-z", before, after).decode().split("\0")
    old, new = {}, {}
    for path in filter(None, changed):
        if path.startswith(("11.ARCHHUB-APP/02.TESTS/", "11.ARCHHUB-APP/docs/", "14.DOCS/")) or path.endswith(".md"):
            continue
        if not path.startswith(PREFIX):
            raise ValueError("change requires a full update: " + path)
        name = hotfix_path(path[len(PREFIX):])
        for rev, contents in ((before, old), (after, new)):
            exists = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", rev + ":" + path],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
            contents[name] = git(repo, "show", rev + ":" + path) if exists else None
    if any(name.startswith("nodelang/studio/") for name in old):
        with tempfile.TemporaryDirectory(prefix=".hotfix-build-", dir=output.parent) as directory:
            for rev, contents, part in ((before, old, "before"), (after, new, "after")):
                contents.update(_studio_snapshot(repo, rev, Path(directory) / part))
    files, payload = {}, {}
    for name in sorted(old.keys() | new.keys()):
        left, right = old.get(name), new.get(name)
        if left == right:
            continue
        hotfix_path(name)
        files[name] = {"before": hashlib.sha256(left).hexdigest() if left is not None else None,
                       "after": hashlib.sha256(right).hexdigest() if right is not None else None}
        if right is not None:
            payload[name] = right
    if not files:
        raise ValueError("no hotfixable changes")
    manifest = {"format": 1, "product": "archhub", "created_at": created_at, "expires_at": expires_at, "withdrawn": [], "build_ids": build_ids, "number": number,
                "before_revision": before, "after_revision": after, "files": files}
    # Exclusive output: a failed build cannot overwrite a previously reviewed package.
    try:
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("hotfix.json", json.dumps(manifest, sort_keys=True))
            for name, raw in payload.items():
                archive.writestr(name, raw)
    except FileExistsError:
        raise
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return {"asset": output.name, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "bytes": output.stat().st_size, "files": len(files), "number": number}


def seal(output, signature):
    """Embed a detached public signature from the enrolled CI signer; never load a private key."""
    import io
    from nodelang import hotfix_security
    output, signature = Path(output), Path(signature)
    with zipfile.ZipFile(output) as archive:
        if len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError('duplicate candidate entry')
        entries = {name: archive.read(name) for name in archive.namelist()}
    entries['hotfix.sig'] = signature.read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)
    raw = buffer.getvalue()
    build = json.loads(entries['hotfix.json'])['build_ids'][0]
    hotfix_security.verify(raw, build)
    fd, temporary = tempfile.mkstemp(dir=output.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    if sys.argv[1:2] == ['--seal']:
        parser = argparse.ArgumentParser(description='Seal an existing candidate with an enrolled release signature')
        parser.add_argument('--seal', type=Path, required=True)
        parser.add_argument('signature', type=Path)
        args = parser.parse_args()
        seal(args.seal, args.signature)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--build-id", action="append", required=True)
    parser.add_argument("--number", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest-output", type=Path)
    parser.add_argument("--created-at", required=True)
    parser.add_argument("--expires-at", required=True)
    args = parser.parse_args()
    if args.output.name != HOTFIX_ASSET:
        parser.error("output must be named " + HOTFIX_ASSET)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = build(PRODUCT.parent, args.before, args.after, args.build_id, args.number, args.output, created_at=args.created_at, expires_at=args.expires_at)
    if args.manifest_output:
        with zipfile.ZipFile(args.output) as archive:
            with args.manifest_output.open('xb') as stream:
                stream.write(archive.read('hotfix.json'))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
