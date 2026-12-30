"""Private installer evidence. Only called from the selected Git object under the install lock."""

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile

BASE = Path("/var/lib/faipco-installer")
CONFIG = (
    "/etc/systemd/system/faipco-backend.service",
    "/etc/nginx/sites-available/faipco-portal",
    "/etc/nginx/conf.d/faipco-websocket-map.conf",
    "/etc/sudoers.d/faipco-backend-restart",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("not a regular file")
    with path.open("rb") as stream:
        hasher = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
        return hasher.hexdigest()


def private(folder, create):
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    st = folder.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise ValueError("unsafe state directory")
    return folder


def state_path(root, create=False):
    base = private(BASE, create)
    return private(base / sha(os.fsencode(root)), create)


def write_json(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(data, out, sort_keys=True)
    os.replace(out.name, path)


def load(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing evidence")
    return json.loads(path.read_bytes())


def command(*args):
    return subprocess.check_output(args, timeout=30, stderr=subprocess.DEVNULL).decode().strip()


def node_key(source):
    package = load(source / "package.json")
    hooks = {
        "preinstall",
        "install",
        "postinstall",
        "prepublish",
        "preprepare",
        "prepare",
        "postprepare",
        "dependencies",
    }
    if hooks.intersection(package.get("scripts", {})) or "workspaces" in package:
        raise ValueError("requires clean install")
    lock = load(source / "package-lock.json")
    if not lock.get("packages") or any(
        p.get("link") or str(p.get("resolved", "")).startswith("file:") for p in lock["packages"].values()
    ):
        raise ValueError("local dependencies")
    parts = [digest(source / name) for name in ("package.json", "package-lock.json")]
    parts.extend(
        [
            platform.machine(),
            platform.system(),
            platform.libc_ver(),
            command("node", "--version"),
            command("npm", "--version"),
            os.environ.get("NODE_ENV", ""),
            os.environ.get("NODE_OPTIONS", ""),
        ]
    )
    for path in (source / ".npmrc", Path.home() / ".npmrc", Path("/etc/npmrc"), Path("/usr/etc/npmrc")):
        parts.append(digest(path) if path.exists() else None)
    parts.append(sorted((k, v) for k, v in os.environ.items() if k.lower().startswith("npm_config_")))
    return sha(json.dumps(parts).encode())


def node_cache(root, source, save):
    area = state_path(root, save)
    key = node_key(source)
    archive, receipt = area / "modules.tar", area / "modules.json"
    modules = source / "node_modules"
    if save:
        if modules.is_symlink() or not (modules / ".package-lock.json").is_file():
            raise ValueError("missing dependency tree")
        if shutil.disk_usage(area).free < 2 * 1024**3:
            raise OSError("insufficient cache reserve")
        with tempfile.NamedTemporaryFile(dir=area, delete=False) as tmp:
            candidate = Path(tmp.name)
        try:
            subprocess.run(
                ["tar", "-cf", candidate, "--", "node_modules"], cwd=source, check=True, timeout=120
            )
            stamp = {"key": key, "sha256": digest(candidate)}
            os.replace(candidate, archive)
            write_json(receipt, stamp)
        finally:
            candidate.unlink(missing_ok=True)
    else:
        # Never overlay an existing tree. Extract only a verified root-private
        # snapshot and only inside the current private staging workspace.
        if (
            source.parent.parent != root / "frontend/releases/.faipco-build"
            or not re.fullmatch(r"\.source\.[a-zA-Z0-9]{8}", source.parent.name)
            or source.name != "frontend"
            or modules.exists()
            or modules.is_symlink()
        ):
            raise ValueError("not a clean stage")
        saved = load(receipt)
        if saved["key"] != key or saved["sha256"] != digest(archive):
            raise ValueError("cache mismatch")
        subprocess.run(["tar", "--no-same-owner", "-xf", archive], cwd=source, timeout=120, check=True)


def python_state(root):
    backend = root / "backend"
    venv = backend / ".venv"
    if not venv.is_dir() or venv.is_symlink():
        raise ValueError("missing venv")
    runtime = command(venv / "bin/python", "-I", "-B", "-c", "import sys; print(sys.version,sys.base_prefix)")
    files = hashlib.sha256()
    for folder, dirs, names in os.walk(venv, onerror=raise_error):
        dirs[:] = sorted(n for n in dirs if n != "__pycache__")
        for name in sorted(names + dirs):
            path = Path(folder) / name
            if name.endswith((".pyc", ".pyo")):
                continue
            value = os.readlink(path) if path.is_symlink() else ("dir" if path.is_dir() else digest(path))
            files.update(json.dumps([str(path.relative_to(venv)), path.lstat().st_mode, value]).encode())
    return [digest(backend / "requirements.txt"), runtime, files.hexdigest()]


def raise_error(exc):
    raise exc


def live_state(root, commit, channel, ref):
    sys.path.insert(0, str(root / "scripts"))
    from activate_frontend_release import validate

    front = root / "frontend"
    live = (front / "dist").resolve(strict=True)
    build = validate(live)
    if live != front / "releases" / ("build-" + build) or (front / "releases").is_symlink():
        raise ValueError("unexpected live release")
    if (live / "assets").is_symlink() or (front / "releases/.asset-manifests").is_symlink():
        raise ValueError("unexpected link")
    if load(live / "deployment.json")["commit"] != commit:
        raise ValueError("commit mismatch")
    inventory = front / "releases/.asset-manifests" / ("build-" + build + ".json")
    meta = load(inventory)
    if meta["build"] != build or not meta["original"]:
        raise ValueError("missing active assets")
    # Hash only the current build, not the historical asset pool.
    payload = {}
    for name in meta["original"]:
        path = live / "assets" / name
        if path.resolve(strict=True) != path or not path.is_relative_to(live / "assets"):
            raise ValueError("invalid asset")
        payload[name] = digest(path)
    for name in ("index.html", "version.json", "deployment.json", "sw.js"):
        payload["/" + name] = digest(live / name)
    public = front / "public"
    for asset in public.rglob("*"):
        if asset.is_file():
            name = asset.relative_to(public)
            target = live / name
            if target.resolve(strict=True) != target:
                raise ValueError("unexpected public link")
            payload["/" + name.as_posix()] = digest(target)
    return {
        "commit": commit,
        "build": build,
        "channel": channel,
        "ref": ref,
        "inventory": digest(inventory),
        "config": [[digest(Path(x)), Path(x).stat().st_mode] for x in CONFIG],
        "settings": digest(root / "backend/.env"),
        "assets": sha(json.dumps(payload, sort_keys=True).encode()),
        "python": python_state(root),
        "node": node_key(front),
    }


def run(action, root, *args):
    if action in ("save-node", "restore-node"):
        return node_cache(root, Path.cwd().resolve(), action == "save-node")
    path = state_path(root, action in ("record", "begin")) / "active.json"
    pending = path.with_name("incomplete")
    if action == "begin":
        write_json(pending, {"incomplete": True})
        return
    if action == "python":
        previous = load(path)["python"]
        current = python_state(root)
        if previous[:2] != current[:2]:
            raise ValueError("requirements or runtime changed")
        if previous[2] != current[2]:
            sys.exit(3)
        return
    if action == "record":
        write_json(path, live_state(root, *args))
        pending.unlink(missing_ok=True)
    elif action == "match":
        if pending.exists():
            raise ValueError("previous run not verified")
        expected = load(path)
        got = live_state(root, *args)
        if expected != got:
            changed = sorted(k for k in got if expected.get(k) != got[k])
            print("[FAIPCO-DEPLOY] changed=" + ",".join(changed), file=sys.stderr)
            raise ValueError("state differs")
        print(got["build"])
    else:
        raise ValueError("unknown operation")


if __name__ == "__main__":
    try:
        run(sys.argv[1], Path(sys.argv[2]).resolve(strict=True), *sys.argv[3:])
    except Exception:
        # Never emit environment values, package URLs, SQL or captured output.
        sys.exit(1)
