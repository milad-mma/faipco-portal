"""Offline tests for fail-closed, complete frontend publication (no DB needed)."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "activate_frontend_release.py"
spec = importlib.util.spec_from_file_location("faipco_release_activation", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def make_release(path: Path, build: str, valid: bool = True):
    path.mkdir(parents=True)
    (path / "assets").mkdir()
    (path / "assets" / "index.js").write_text("console.log('ok')")
    (path / "index.html").write_text('<html><script src="/assets/index.js"></script></html>')
    (path / "version.json").write_text(json.dumps({"build": build}))
    if valid:
        (path / "sw.js").write_text("/* compiled Workbox */" + "x" * 300)


def test_incomplete_build_cannot_replace_live_site(tmp_path):
    frontend = tmp_path / "frontend"
    releases = frontend / "releases"
    old = frontend / "dist"
    make_release(old, "old-build")
    stage = releases / ".staging-new"
    make_release(stage, "new-build", valid=False)
    with pytest.raises(RuntimeError, match="Missing staged build artifact"):
        module.activate(tmp_path, stage)
    assert old.is_dir() and not old.is_symlink()
    assert json.loads((old / "version.json").read_text())["build"] == "old-build"


def test_activate_keeps_previous_assets_and_android_links(tmp_path):
    frontend = tmp_path / "frontend"
    releases = frontend / "releases"
    old = frontend / "dist"
    make_release(old, "old-build")
    (old / "assets" / "old-chunk.js").write_text("old")
    (old / ".well-known").mkdir()
    (old / ".well-known" / "assetlinks.json").write_text('real-assetlinks')
    stage = releases / ".staging-new"
    make_release(stage, "new-build")
    assert module.activate(tmp_path, stage) == "new-build"
    assert old.is_symlink()
    assert (old / "assets" / "old-chunk.js").read_text() == "old"
    assert (old / ".well-known" / "assetlinks.json").read_text() == "real-assetlinks"
    assert any(p.name.startswith("legacy-") for p in releases.iterdir())


def test_followup_deploy_is_atomic_symlink_replacement(tmp_path):
    frontend = tmp_path / "frontend"
    releases = frontend / "releases"
    stage = releases / ".staging-1"
    make_release(stage, "b1")
    module.activate(tmp_path, stage)
    old_symlink = (frontend / "dist").readlink()
    stage2 = releases / ".staging-2"
    make_release(stage2, "b2")
    module.activate(tmp_path, stage2)
    assert (frontend / "dist").is_symlink()
    assert (frontend / "dist").readlink() != old_symlink
    assert (releases / "build-b1").is_dir()
    assert (frontend / ".dist-next").exists() is False


def test_activation_preserves_unexpired_force_command(tmp_path):
    frontend = tmp_path / "frontend"
    live = frontend / "dist"
    stage = frontend / "releases/.staging-new"
    make_release(live, "before")
    make_release(stage, "after")
    marker = 'self.FAIPCO_REFRESH_STAMP = "20261129000000000001";'
    with (live / "sw.js").open("a") as worker:
        worker.write(f"\n{marker}\n")
    module.activate(tmp_path, stage)
    assert marker in (live / "sw.js").read_text()


def test_three_releases_preserve_lazy_assets_without_duplicate_blocks(tmp_path):
    frontend = tmp_path / "frontend"
    releases = frontend / "releases"
    live = frontend / "dist"
    for label in "abc":
        staged = releases / (".staging-" + label)
        make_release(staged, label)
        (staged / "assets" / f"lazy-{label}.js").write_text(label)
        module.activate(tmp_path, staged)
    first = releases / "build-a"
    assert (live / "assets/lazy-a.js").read_text() == "a"
    assert (first / "assets/lazy-a.js").samefile(live / "assets/lazy-a.js")
    assert (first / "assets/index.js").samefile(live / "assets/index.js")
    assert not (first / "sw.js").samefile(live / "sw.js")
    assert not (live / "assets/index.js").stat().st_mode & 0o222
    report = module.asset_report(tmp_path)
    assert report["live"]["files"] == 4 and len(report["retained"]) == 2
    assert report["live"]["inherited_files"] == 2
    assert report["live"]["inherited_logical_bytes"] == 2
    assert report["total_allocated_bytes"] == sum(f.stat().st_blocks * 512 for f in (live/"assets").iterdir())
    assert report["unique_files"] == 4 and report["shared_logical_bytes"] > 0
    manifest = json.loads((releases / ".asset-manifests/build-c.json").read_text())
    assert manifest["inherited"] == ["lazy-a.js", "lazy-b.js"]
    assert manifest["original"] == ["index.js", "lazy-c.js"]
    assert not (live / ".asset-manifests").exists()
    assert not (first / "assets/lazy-c.js").exists()


def test_legacy_writable_assets_are_isolated_and_link_fallback_works(tmp_path, monkeypatch):
    frontend = tmp_path / "frontend"
    live = frontend / "dist"
    releases = frontend / "releases"
    make_release(live, "legacy")
    (live / "assets/nested").mkdir()
    (live / "assets/nested/old.js").write_text("legacy")
    stage = releases / ".staging-1"
    make_release(stage, "first")
    module.activate(tmp_path, stage)
    previous = next(releases.glob("legacy-*"))
    assert not (previous / "assets/nested/old.js").samefile(live / "assets/nested/old.js")
    (previous / "assets/nested/old.js").write_text("changed")
    def no_link(*args, **kwargs):
        raise OSError(module.errno.EXDEV, "separate mount")
    monkeypatch.setattr(module.os, "link", no_link)
    stage = releases / ".staging-2"
    make_release(stage, "second")
    module.activate(tmp_path, stage)
    assert (live / "assets/nested/old.js").read_text() == "legacy"
    assert not (releases / "build-first/assets/index.js").samefile(live / "assets/index.js")


@pytest.mark.parametrize("case", ["collision", "symlink", "duplicate", "switch"])
def test_failed_asset_activation_keeps_active_release(tmp_path, case, monkeypatch):
    frontend = tmp_path / "frontend"
    releases = frontend / "releases"
    live = frontend / "dist"
    stage = releases / ".staging-1"
    make_release(stage, "a")
    module.activate(tmp_path, stage)
    previous = live.resolve()
    stage = releases / ".staging-2"
    make_release(stage, "a" if case == "duplicate" else "b")
    if case == "collision":
        (stage / "assets/index.js").write_text("unrelated bytes")
    if case == "symlink":
        (stage / "assets/link").symlink_to(stage / "version.json")
    if case == "switch":
        replace = module.os.replace
        def fail_switch(src, dest):
            if dest == live:
                raise OSError("switch rejected")
            return replace(src, dest)
        monkeypatch.setattr(module.os, "replace", fail_switch)
    with pytest.raises((OSError, RuntimeError)):
        module.activate(tmp_path, stage)
    assert live.resolve() == previous
    assert (live / "assets/index.js").read_text() == "console.log('ok')"
    assert not (live / "assets/link").exists()
