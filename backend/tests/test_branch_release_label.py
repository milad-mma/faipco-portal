"""Offline regression for tags pushed after the server checked out a branch."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


INSTALLER = Path(__file__).resolve().parents[2] / "install.sh"


def test_tags_published_after_checkout():
    with TemporaryDirectory() as directory:
        repo = Path(directory) / "origin"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)

        def git(*args):
            return subprocess.check_output([
                "git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@localhost", *args,
            ], text=True).strip()

        def check(installed):
            return subprocess.check_output([
                "bash", str(INSTALLER), "--resolve-update", "branch", str(repo), "main", installed,
            ], text=True).split()

        git("commit", "-qm", "initial", "--allow-empty")
        installed = git("rev-parse", "HEAD")
        git("tag", "v1.0.3")
        assert check(installed) == ["main", installed, "v1.0.3"]
        git("tag", "-a", "1.0.4", "-m", "published later")
        assert check(installed) == ["main", installed, "1.0.4"]
        git("commit", "-qm", "next", "--allow-empty")
        latest = git("rev-parse", "HEAD")
        git("tag", "v1.0.5")
        assert check(installed) == ["main", latest, "1.0.4"]
        assert check(latest) == ["main", latest, "v1.0.5"]
