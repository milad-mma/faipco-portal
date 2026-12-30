"""Validate a fully-built Vite release, then switch frontend/dist atomically.

First upgrade of a legacy plain dist directory involves a one-time directory
migration; subsequent upgrades are atomic symlink replacements.  No deletion of
the old release or its static assets occurs during the switch.
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import stat
import uuid
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

BUILD_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
REF_RE = re.compile(r'''(?:src|href)=["'](/?assets/[^"']+)["']''')


def validate(staged: Path) -> str:
    for filename in ("index.html", "sw.js", "version.json"):
        if not (staged / filename).is_file():
            raise RuntimeError(f"Missing staged build artifact: {filename}")
    data = json.loads((staged / "version.json").read_text(encoding="utf-8"))
    build = data.get("build")
    if not isinstance(build, str) or not BUILD_RE.fullmatch(build):
        raise RuntimeError("Missing/invalid staging build ID")
    sw = (staged / "sw.js").read_text(encoding="utf-8")
    if "__WB_MANIFEST" in sw or len(sw) < 250:
        raise RuntimeError("Service Worker was not compiled/precached")
    html = (staged / "index.html").read_text(encoding="utf-8")
    for ref in REF_RE.findall(html):
        path = staged / ref.lstrip("/")
        if not path.is_file():
            raise RuntimeError(f"Built index.html points to a missing file: {ref}")
    if not list((staged / "assets").glob("*.js")):
        raise RuntimeError("Staging assets have no JS chunks")
    return build


def _assets(root):
    """Only regular Vite files. Do not follow links into another tree."""
    folder = root / "assets"
    if folder.is_symlink():
        raise RuntimeError("Unexpected assets directory link")
    if not folder.exists():
        return {}
    files = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise RuntimeError("Unexpected asset type")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = path
    return files


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_assets(staged, live):
    """Reject same immutable URL with different bytes, including before migration."""
    fresh, previous = _assets(staged), _assets(live)
    for name in fresh.keys() & previous.keys():
        if _digest(fresh[name]) != _digest(previous[name]):
            raise RuntimeError(f"Conflicting content at immutable URL /assets/{name}")
    return fresh, previous


def _carry_assets(staged, live, build, releases):
    fresh, previous = check_assets(staged, live)
    shared = 0
    inherited = sorted(previous.keys() - fresh.keys())
    for name in sorted(fresh.keys() | previous.keys()):
        dest = staged / "assets" / name
        old = previous.get(name)
        if old is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            st = old.stat()
            # Never change owner or permissions on a previous release. Legacy
            # writable assets are imported once as independent, read-only copies.
            if st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o444:
                tmp = dest.with_name(".link-" + uuid.uuid4().hex)
                try:
                    os.link(old, tmp, follow_symlinks=False)
                except OSError as exc:
                    if exc.errno not in (errno.EXDEV, errno.ENOTSUP, errno.EPERM, errno.EMLINK, errno.ENOSYS):
                        raise
                else:
                    os.replace(tmp, dest)
                    shared += 1
                    continue
            if name not in fresh:
                shutil.copyfile(old, dest)
        if dest.stat().st_nlink != 1:
            raise RuntimeError("Staged asset is not an independent file")
        dest.chmod(0o444)
    # Nginx needs directory traversal even when npm ran with a restrictive umask.
    folder = staged / "assets"
    folder.chmod(0o755)
    for directory in folder.rglob("*"):
        if directory.is_dir():
            directory.chmod(0o755)
    # Private inventory, outside the web root. No retention period is inferred
    # from mtime: an older browser may still need an unfetched lazy chunk.
    inventory = releases / ".asset-manifests"
    if inventory.is_symlink():
        raise RuntimeError("Unexpected inventory link")
    inventory.mkdir(mode=0o700, exist_ok=True)
    manifest = {"build": build, "original": sorted(fresh), "inherited": inherited,
                "linked": shared, "created_at": int(time.time())}
    tmp = inventory / (uuid.uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8") as file:
        json.dump(manifest, file, ensure_ascii=False)
    os.replace(tmp, inventory / f"build-{build}.json")
    print(f"[FAIPCO] Assets build={build} original={len(fresh)} inherited={len(inherited)} shared={shared}")


def asset_report(project_root):
    """Account for dist once and count shared blocks only once across releases."""
    frontend = project_root / "frontend"
    live = (frontend / "dist").resolve(strict=True)
    releases = frontend / "releases"
    if releases.is_symlink() or (live != frontend / "dist" and live.parent != releases):
        raise RuntimeError("Unexpected release location")
    seen = set()

    def measure(root):
        files = _assets(root)
        logical = allocated = unique = 0
        for path in files.values():
            st = path.stat()
            logical += st.st_size
            key = st.st_dev, st.st_ino
            if key not in seen:
                seen.add(key)
                unique += st.st_size
                allocated += st.st_blocks * 512
        return dict(release=root.name, files=len(files), logical_bytes=logical,
                    additional_unique_bytes=unique, additional_allocated_bytes=allocated)

    active = measure(live)
    # A missing legacy manifest must not turn into a claim of zero old assets.
    active["inherited_files"] = active["inherited_logical_bytes"] = None
    manifests = releases / ".asset-manifests"
    inventory = manifests / (live.name + ".json")
    if (live.name.startswith("build-") and not manifests.is_symlink()
            and not inventory.is_symlink() and inventory.is_file()):
        meta = json.loads(inventory.read_text(encoding="utf-8"))
        files = _assets(live)
        inherited = set(meta["inherited"])
        original = set(meta["original"])
        if (live.name == "build-" + meta["build"] and not inherited & original
                and inherited | original == files.keys()):
            active["inherited_files"] = len(inherited)
            active["inherited_logical_bytes"] = sum(files[n].stat().st_size for n in inherited)
    retained = []
    if releases.is_dir():
        for root in sorted(releases.iterdir()):
            if (root.name.startswith(("build-", "legacy-")) and not root.is_symlink()
                    and root.is_dir() and root.resolve() != live):
                retained.append(measure(root))
    all_rows = [active, *retained]
    return {"live": active, "retained": retained, "unique_files": len(seen),
            "total_allocated_bytes": sum(r["additional_allocated_bytes"] for r in all_rows),
            "shared_logical_bytes": sum(r["logical_bytes"] - r["additional_unique_bytes"] for r in all_rows)}


def activate(project_root: Path, staged_path: Path) -> str:
    frontend = project_root / "frontend"
    fd = os.open(frontend, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return _activate(frontend, staged_path)
    finally:
        os.close(fd)


def _activate(frontend: Path, staged_path: Path) -> str:
    releases = frontend / "releases"
    live = frontend / "dist"
    releases.mkdir(parents=True, exist_ok=True)
    staged = staged_path.resolve(strict=True)
    if (not staged.is_dir() or staged.parent != releases or staged_path.is_symlink()
            or staged.name.startswith(("build-", "legacy-"))):
        raise RuntimeError("Staging path must be directly under frontend/releases")
    build = validate(staged)
    final = releases / f"build-{build}"
    if final.exists() or final.is_symlink() or staged == live.resolve():
        raise RuntimeError(f"Duplicate release directory: {final}")

    # Preserve TWA digital asset links and legacy chunks that may still be used
    # by an open tab from an older release.  Never discard during activation.
    if live.exists():
        old_sw = live / "sw.js"
        if old_sw.is_file():
            stamp = re.search(r'^self\.FAIPCO_REFRESH_STAMP = "([0-9]{20})";$',
                              old_sw.read_text(encoding="utf-8"), re.MULTILINE)
            if stamp:
                with (staged / "sw.js").open("a", encoding="utf-8") as worker:
                    worker.write(f'\nself.FAIPCO_REFRESH_STAMP = "{stamp[1]}";\n')
        old_well_known = live / ".well-known"
        if old_well_known.is_dir():
            shutil.copytree(old_well_known, staged / ".well-known", dirs_exist_ok=True)
    _carry_assets(staged, live, build, releases)
    validate(staged)
    staged.rename(final)
    next_link = frontend / ".dist-next"
    if next_link.exists() or next_link.is_symlink():
        next_link.unlink()
    next_link.symlink_to(final.relative_to(frontend), target_is_directory=True)
    old_directory = None
    try:
        if live.is_dir() and not live.is_symlink():
            # One-time migration from pre-v7 deployments. The original build is
            # kept intact and can be restored if this first switch fails.
            old_directory = releases / f"legacy-{int(time.time())}"
            live.rename(old_directory)
        os.replace(next_link, live)
    except Exception:
        if next_link.is_symlink():
            next_link.unlink()
        if old_directory and not live.exists() and old_directory.exists():
            old_directory.rename(live)
        raise
    return build


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--asset-summary":
        data = asset_report(Path(sys.argv[2]).resolve())
        active = data["live"]
        print("[FAIPCO] asset_usage", "live_files=", active["files"],
              "inherited_files=", active["inherited_files"],
              "inherited_logical_bytes=", active["inherited_logical_bytes"],
              "retained_builds=", len(data["retained"]),
              "unique_files=", data["unique_files"],
              "allocated_bytes=", data["total_allocated_bytes"],
              "shared_logical_bytes=", data["shared_logical_bytes"])
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "--asset-report":
        print(json.dumps(asset_report(Path(sys.argv[2]).resolve()), indent=2))
        sys.exit(0)
    if len(sys.argv) != 3:
        raise SystemExit("Usage: activate_frontend_release.py PROJECT_ROOT STAGING_DIR")
    build = activate(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print("[FAIPCO] Active frontend build:", build)
