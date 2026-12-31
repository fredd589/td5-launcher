"""td5-setup.sh, run for real on a pretend Pi: a temporary home, local repos standing in for GitHub,
and stand-ins for everything that would change the system (sudo, npm, nmcli, systemctl).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
D2_URL = "https://github.com/Leijoma/discovery2-diag.git"
LAUNCHER_URL = "https://github.com/fredd589/td5-launcher.git"

FAKES = {
    # sudo only notes what it was asked to do
    "sudo": 'echo "$*" >> "$FAKE_LOG"\n[ "$1" = tee ] && cat > /dev/null\n'
            'case "$*" in *get_wifi_country) echo GB ;; esac\nexit 0',
    "id": 'case "$1" in -u) echo 1000 ;; -un) echo td5 ;; -nG) echo "$FAKE_GROUPS" ;; esac',
    "node": "echo v22.1.0",
    "npm": 'mkdir -p "$HOME/.local/bin"\nprintf "#!/bin/sh\\n" > "$HOME/.local/bin/openhood"\n'
           'chmod +x "$HOME/.local/bin/openhood"',
    "nmcli": "echo wlan0:wifi",
    "systemctl": "exit 0",
    "sleep": "exit 0",
    "chromium": "exit 0",
}


def git(*args, cwd=None):
    # The user's own git config (signing, hooks) stays out of it.
    r = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                       cwd=cwd, capture_output=True, text=True,
                       env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def repo(path, files):
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    for name, data in files.items():
        (path / name).write_bytes(data)
    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "First", cwd=path)
    return path


class Pi:
    def __init__(self, tmp):
        self.home, self.log = tmp / "home", tmp / "sudo.log"
        self.app = self.home / "td5-launcher"
        self.autostart = self.home / ".config" / "labwc" / "autostart"
        self.autostart.parent.mkdir(parents=True)
        (self.autostart.parent / "rc.xml").write_text('<touch mouseEmulation="yes"/>')
        self.log.touch()
        fakes = tmp / "bin"
        fakes.mkdir()
        for name, body in FAKES.items():
            (fakes / name).write_text(f"#!/bin/sh\n{body}\n")
            (fakes / name).chmod(0o755)
        self.d2 = repo(tmp / "github" / "d2", {"README.md": b"d2"})
        launcher = repo(tmp / "github" / "launcher", {
            "launcher.py": b"# from GitHub\n", "td5-setup.sh": (ROOT / "td5-setup.sh").read_bytes()})
        self.env = {**os.environ, "HOME": str(self.home), "PATH": f"{fakes}:{os.environ['PATH']}",
                    "FAKE_LOG": str(self.log), "FAKE_GROUPS": "td5 sudo",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2",
                    "GIT_CONFIG_KEY_0": f"url.{self.d2}.insteadOf", "GIT_CONFIG_VALUE_0": D2_URL,
                    "GIT_CONFIG_KEY_1": f"url.{launcher}.insteadOf", "GIT_CONFIG_VALUE_1": LAUNCHER_URL}

    def sh(self, command, ok=True):
        r = subprocess.run(["bash", "-c", command], env=self.env, cwd=self.home, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r.stdout + r.stderr


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


INSTALL = (f"git clone -q {LAUNCHER_URL} ~/td5-launcher/repo && bash ~/td5-launcher/repo/td5-setup.sh")
AGAIN = "bash ~/td5-launcher/repo/td5-setup.sh"


def test_the_one_command_does_everything(pi):
    out = pi.sh(INSTALL)
    assert "WARNING" not in out and "SKIPPED" not in out, out
    assert (pi.app / "launcher.py").read_bytes() == b"# from GitHub\n"
    assert (pi.home / "discovery2-diag" / "README.md").read_bytes() == b"d2"
    did = pi.log.read_text()
    assert "python3-serial" in did
    assert "usermod -aG dialout td5" in did and "usermod -aG video td5" in did
    assert "updates: ready, following main" in out
    start = pi.autostart.read_text().splitlines()
    assert start[0] == 'python3 "$HOME/td5-launcher/launcher.py" &'      # $HOME left for login to fill in
    assert "exec chromium --kiosk --force-device-scale-factor=0.8" in start[1] and len(start) == 2
    assert "sudo reboot" in out


def test_the_autostart_is_the_one_in_install_md(pi):
    pi.sh(INSTALL)
    assert pi.autostart.read_text() in (ROOT / "INSTALL.md").read_text()
    assert INSTALL.replace("clone -q", "clone").split(" && ")[0] in (ROOT / "INSTALL.md").read_text()


def test_again_leaves_your_launcher_and_autostart_alone(pi):
    pi.sh(INSTALL)
    (pi.app / "launcher.py").write_text("# a newer one, from the Update screen\n")
    pi.autostart.write_text("python3 ~/td5-launcher/launcher.py &\nmy-own-thing &\n")
    (pi.d2 / "README.md").write_text("d2, updated")
    git("commit", "-qam", "Second", cwd=pi.d2)
    password = (pi.app / "hotspot.txt").read_text()
    out = pi.sh(AGAIN)
    assert (pi.app / "launcher.py").read_text() == "# a newer one, from the Update screen\n"
    assert pi.autostart.read_text() == "python3 ~/td5-launcher/launcher.py &\nmy-own-thing &\n"
    assert "already starts the launcher" in out
    assert (pi.home / "discovery2-diag" / "README.md").read_text() == "d2, updated"
    assert (pi.app / "hotspot.txt").read_text() == password


def test_someone_elses_autostart_is_not_touched(pi):
    pi.autostart.write_text("my-own-thing &\n")
    out = pi.sh(INSTALL)
    assert pi.autostart.read_text() == "my-own-thing &\n"
    assert "WARNING" in out and "Starting at login" in out


def test_offline_or_no_launcher(pi):
    shutil.rmtree(pi.d2)
    out = pi.sh(INSTALL)                                    # the rest still gets set up
    assert "couldn't clone discovery2-diag" in out and pi.autostart.exists()
    alone = pi.home / "td5-setup.sh"
    alone.write_bytes((ROOT / "td5-setup.sh").read_bytes())
    shutil.rmtree(pi.app)
    assert "no launcher.py next to this script" in pi.sh("bash ~/td5-setup.sh", ok=False)
    assert not pi.app.exists()
