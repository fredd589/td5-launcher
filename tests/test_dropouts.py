"""Lost connections: when the link to the vehicle drops, what the Pi finds at its own end (power, the
USB cable), what's logged and what isn't, and that openhood's real event stream leads to it."""
import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FAKES = ROOT / "test" / "fakes" / "bin"
FINE = {"now": False, "earlier": False}


class Proc:
    """Stands in for the program holding the connection."""
    def __init__(self, code=None):
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def until(check, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        time.sleep(0.02)
    raise AssertionError("it never happened")


class Pi:
    """The Pi's own side, as the launcher sees it. Tests change it to stage a fault."""
    def __init__(self):
        self.power, self.cable, self.kernel = dict(FINE), {"present": True, "id": "1-1 4"}, []
        self.boot = "boot-1"


@pytest.fixture
def pi(launcher, monkeypatch, tmp_path):
    pi = Pi()
    monkeypatch.setattr(launcher, "LOG_DIR", tmp_path / "td5-logs")
    monkeypatch.setattr(launcher, "DROPOUT_SETTLE", 0)
    monkeypatch.setattr(launcher, "power_state", lambda: pi.power and dict(pi.power))
    monkeypatch.setattr(launcher, "cable_state", lambda: dict(pi.cable))
    monkeypatch.setattr(launcher, "kernel_lines", lambda since: [{"t": 1.0, "text": k} for k in pi.kernel])
    monkeypatch.setattr(launcher, "boot_id", lambda: pi.boot)
    monkeypatch.setattr(launcher, "clock_synced", lambda: True)
    return pi


@pytest.fixture
def drops(launcher, pi, monkeypatch):
    d = launcher.Dropouts()
    monkeypatch.setattr(launcher, "DROPOUTS", d)
    return d


def connect(d, unit="engine", via="openhood", proc=None):
    """Connected, with the picture of the Pi taken."""
    proc = proc or Proc()
    d.connected(unit, via, proc)
    until(lambda: d._marker().exists())
    return proc


def drop(d, proc, n=1, **facts):
    """Lost, and looked into: the newest entry."""
    d.lost(proc, **facts)
    return until(lambda: len(d.listing()["drops"]) >= n and d.listing()["drops"][0])


# --- what it finds ------------------------------------------------------------------------------

def test_the_ecu_went_quiet(drops):
    e = drop(drops, connect(drops), rpm=0, speed=0, battery=12.4)
    assert e["cause"] == "quiet" and e["title"] == "The engine ECU went quiet"
    assert "power and the USB cable were both fine" in e["detail"] and "ignition was switched off" in e["detail"]
    assert (e["rpm"], e["speed"], e["battery"], e["via"]) == (0, 0, 12.4, "openhood")


def test_a_drop_on_the_move_isnt_put_down_to_the_key(drops):
    e = drop(drops, connect(drops), rpm=2100, speed=72)
    assert "probably wasn't the key" in e["detail"] and "OBD plug" in e["detail"]


@pytest.mark.parametrize("after,kernel", [
    ({"now": True, "earlier": True}, []),                                   # low right now
    ({"now": False, "earlier": True}, []),                                  # newly flagged since it connected
    (FINE, ["hwmon hwmon1: Undervoltage detected!"]),                       # the Pi 5's words
    (FINE, ["Under-voltage detected! (0x00050005)"]),                       # and an older Pi's
])
def test_a_power_dip(drops, pi, after, kernel):
    p = connect(drops)
    pi.power, pi.kernel = dict(after), kernel
    e = drop(drops, p)
    assert e["cause"] == "power" and "power supply" in e["detail"]


def test_an_old_power_dip_isnt_blamed(drops, pi):
    """The Pi's flag stays set until it's restarted, so one from before proves nothing about now."""
    pi.power = {"now": False, "earlier": True}
    e = drop(drops, connect(drops))
    assert e["cause"] == "quiet" and "had dipped before this connection" in e["detail"]


@pytest.mark.parametrize("cable,kernel,came_back", [
    ({"present": False, "id": None}, [], False),
    ({"present": True, "id": "1-1 5"}, [], True),                           # found again as a new device
    ({"present": True, "id": "1-1 4"}, ["ftdi_sio ttyUSB0: FTDI USB Serial Device converter now disconnected from ttyUSB0"], True),
])
def test_the_cable_disappeared(drops, pi, cable, kernel, came_back):
    p = connect(drops)
    pi.cable, pi.kernel = cable, kernel
    e = drop(drops, p)
    assert e["cause"] == "cable" and ("came back" in e["detail"]) is came_back


def test_another_usb_device_isnt_the_cable(drops, pi):
    p = connect(drops)
    pi.kernel = ["usb 1-1.3: USB disconnect, device number 7"]
    e = drop(drops, p)
    assert e["cause"] == "quiet" and e["kernel"][0]["text"].startswith("usb 1-1.3")


def test_both_at_once(drops, pi):
    p = connect(drops)
    pi.power, pi.cable = {"now": True, "earlier": True}, {"present": False, "id": None}
    e = drop(drops, p)
    assert e["cause"] == "both" and "dip most likely came first" in e["detail"]


def test_a_pi_that_cant_tell_its_power_says_so(drops, pi):
    pi.power = None
    e = drop(drops, connect(drops))
    assert e["cause"] == "quiet" and "can't say whether its power was" in e["detail"]


def test_openhood_stopping_by_itself(launcher, drops):
    launcher.LOG_DIR.mkdir()
    (launcher.LOG_DIR / "openhood.log").write_text("\n=== start\nConnected.\nTypeError: x is not a function\n")
    e = drop(drops, connect(drops), exited=True)
    assert e["cause"] == "openhood" and e["said"] == "TypeError: x is not a function"


def test_the_abs_unit_going_quiet(drops):
    e = drop(drops, connect(drops, "abs", "the ABS live view"), said="The ABS unit stopped answering.", moved=True)
    assert e["title"] == "The ABS unit went quiet" and "once the vehicle moves" in e["detail"] and e["moved"]


def test_the_words_have_no_em_dashes(launcher):
    for unit in ("engine", "abs"):
        for e in ({"restart": True}, {"cable": False}, {"cable": True, "exited": True, "via": "x"}, {"cable": True},
                  {"cable": True, "power": FINE, "rpm": 800}, {"cable": False, "power": {"now": True}}):
            assert chr(0x2014) not in "".join(launcher.dropout_words({"unit": unit, **e}))


# --- what's a drop and what isn't -----------------------------------------------------------------

def test_stopping_it_on_purpose_isnt_a_drop(drops):
    p = connect(drops)
    drops.ended(p)
    drops.lost(p, exited=True)            # the stream closing as openhood ends
    drops.connected("engine", "openhood", p)   # a last value that was still on its way
    time.sleep(0.1)
    assert drops.listing()["drops"] == [] and drops.link is None and not drops._marker().exists()


def test_never_having_connected_isnt_a_drop(drops):
    drops.lost(Proc())
    time.sleep(0.1)
    assert drops.listing()["drops"] == []


def test_one_drop_is_logged_once(drops):
    p = connect(drops)
    drop(drops, p)
    drops.lost(p)
    drops.lost(p, exited=True)
    time.sleep(0.1)
    assert len(drops.listing()["drops"]) == 1


def test_coming_back_is_noted(drops):
    p = connect(drops)
    assert drop(drops, p)["waiting"] is True and drops.current()["cause"] == "quiet"
    time.sleep(0.1)
    drops.connected("engine", "openhood", p)
    e = until(lambda: drops.listing()["drops"][0]["back"] is not None and drops.listing()["drops"][0])
    assert 0.1 <= e["back"] < 5 and e["waiting"] is False and drops.current() is None
    assert len(drops.listing()["drops"]) == 1


def test_a_later_bench_isnt_the_last_one_coming_back(drops):
    drop(drops, connect(drops, "abs", "the ABS bleed"))
    connect(drops, "abs", "the ABS bleed")
    time.sleep(0.1)
    assert drops.listing()["drops"][0]["back"] is None


def test_only_so_many_are_kept(launcher, drops, monkeypatch):
    monkeypatch.setattr(launcher, "DROPOUT_KEEP", 3)
    for n in range(5):
        drops._save_locked({"id": str(n), "at": 1000 + n, "unit": "engine", "via": "openhood", "looked": True})
    assert [e["id"] for e in drops.listing()["drops"]] == ["4", "3", "2"]


def test_half_a_line_is_skipped(drops):
    drop(drops, connect(drops))
    with open(drops._log(), "a") as f:
        f.write('{"id": "9", "at"')
    assert len(drops.listing()["drops"]) == 1


def test_an_error_while_looking_never_gets_out(launcher, drops, monkeypatch, capsys):
    p = connect(drops)
    monkeypatch.setattr(launcher, "cable_state", lambda: 1 / 0)
    drops.lost(p)
    until(lambda: "couldn't log a lost connection" in capsys.readouterr().err)


# --- the Pi going off while connected ---------------------------------------------------------------

def test_the_pi_losing_power_is_noted_when_it_starts_again(launcher, drops, pi):
    connect(drops)
    again = launcher.Dropouts()          # the launcher after the Pi started again
    pi.boot = "boot-2"
    again.after_restart()
    (e,) = again.listing()["drops"]
    assert e["cause"] == "restart" and "normal if the Pi's power goes off with the ignition" in e["detail"]
    assert not again._marker().exists()
    again.after_restart()
    assert len(again.listing()["drops"]) == 1


def test_the_launcher_restarting_on_its_own_isnt(launcher, drops):
    connect(drops)
    again = launcher.Dropouts()
    again.after_restart()
    assert again.listing()["drops"] == [] and not again._marker().exists()


# --- what the Pi is asked --------------------------------------------------------------------------

def test_kernel_lines_are_only_the_ones_that_matter(launcher, monkeypatch):
    out = "\n".join(["[  100.000001] td5 kernel: usb 1-1: USB disconnect, device number 4",
                     "[  200.500000] td5 kernel: hwmon hwmon1: Undervoltage detected!",
                     "[  201.000000] td5 kernel: brcmfmac: brcmf_cfg80211_set_power_mgmt: power save enabled",
                     "[  202.000000] td5 kernel: ftdi_sio ttyUSB0: FTDI USB Serial Device converter now disconnected from ttyUSB0",
                     "not a kernel line"])
    monkeypatch.setattr(launcher, "run", lambda cmd, **k: (0, out))
    got = launcher.kernel_lines(150)
    assert [k["t"] for k in got] == [200.5, 202.0]
    monkeypatch.setattr(launcher, "run", lambda cmd, **k: (1, "no permission"))
    assert launcher.kernel_lines(0) == []


def test_cable_state_follows_the_port(launcher, monkeypatch, tmp_path):
    port = tmp_path / "ttyUSB0"
    port.write_text("")
    monkeypatch.setenv("TD5_CABLE", str(port))
    first = launcher.cable_state()
    assert first["present"] and first["id"]
    port.unlink()
    assert launcher.cable_state() == {"present": False, "id": None}
    (tmp_path / "other").write_text("")   # so the new port can't get the old one's inode
    port.write_text("")
    assert launcher.cable_state()["present"]


# --- from the programs that hold the connection --------------------------------------------------------

@pytest.mark.parametrize("error,died,yes", [("The engine ECU stopped answering.", False, True),
                                            ("It stopped before it finished.", True, True),
                                            ("blocked a request: 31 c0", False, False), (None, False, False)])
def test_which_job_endings_are_drops(launcher, error, died, yes):
    assert launcher.lost_it(error, died) is yes


class Helper(Proc):
    def __init__(self, lines):
        super().__init__(0)
        self.stdout, self.stdin = iter(lines), None

    def kill(self):
        pass

    terminate = kill


FRAME = {"t": 0, "current": "00", "50": None, "44": None, "42": None, "48": None, "43": "7c007c007c007c00"}


@pytest.mark.parametrize("lines,logged", [
    (["FRAME " + json.dumps(FRAME), 'ABSTOOL {"mode": "watch", "error": "The ABS unit stopped answering."}'], 1),
    (["FRAME " + json.dumps(FRAME), 'ABSTOOL {"mode": "watch", "stopped": true}'], 0),
    (["FRAME " + json.dumps(FRAME), "serial.serialutil.SerialException: device disconnected"], 1),
    (['ABSTOOL {"mode": "watch", "error": "No answer from the ABS unit."}'], 0),
])
def test_the_abs_live_view(launcher, drops, monkeypatch, lines, logged):
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: Helper(lines))
    monkeypatch.setattr(launcher.MGR, "stop", lambda: None)
    t = launcher.AbsTools()
    t.mode = "watch"
    t._run("/dev/null", "watch")
    time.sleep(0.2)
    got = drops.listing()["drops"]
    assert len(got) == logged
    if logged:
        assert got[0]["unit"] == "abs" and got[0]["via"] == "the ABS live view" and got[0]["said"]


@pytest.mark.parametrize("end,logged", [('END {"error": "The engine ECU stopped answering."}', 1), ("END {}", 0),
                                        ('END {"error": "blocked a request: 31 c0", "blocked": []}', 0)])
def test_the_benches(launcher, drops, monkeypatch, end, logged):
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda *a, **k: Helper(['READY {"rpm": 0, "volts": 12.5}', end]))
    monkeypatch.setattr(launcher.MGR, "stop", lambda: None)
    b = launcher.Bench("engine", "the engine output tests", "", {})
    b._run("/dev/null")
    time.sleep(0.2)
    got = drops.listing()["drops"]
    assert len(got) == logged
    if logged:
        assert got[0]["battery"] == 12.5 and got[0]["via"] == "the engine output tests"


def port_busy(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture
def openhood(launcher, drops, monkeypatch, tmp_path):
    """start(mode) runs the fake openhood through the launcher's own Manager, with nothing asking for
    the gauges: drops have to be logged whichever screen is open."""
    if port_busy(4848):
        pytest.skip("port 4848 is in use: stop the dev launcher first")
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("TD5_TEST_STATE", str(state))
    monkeypatch.setenv("TD5_CABLE", "/dev/null")
    monkeypatch.setattr(launcher, "openhood_exe", lambda: str(FAKES / "openhood"))
    monkeypatch.setattr(launcher, "VEHICLE_FILE", tmp_path / "vehicle.json")
    feed = launcher.GaugeFeed()
    monkeypatch.setattr(launcher, "GAUGES", feed)

    def start(mode):
        (state / "gaugemode").write_text(mode)
        launcher.MGR.start("openhood", quiet=0)
        return feed
    yield start
    launcher.MGR.stop()
    feed.wanted_until = 0
    until(lambda: not (feed.thread and feed.thread.is_alive()))


def test_openhood_losing_the_car_and_finding_it_again(openhood, drops):
    openhood("drop")
    e = until(lambda: (drops.listing()["drops"] or [None])[0], 20)
    assert e["cause"] == "quiet" and e["said"].startswith("Lost the car") and e["battery"] == 13.9 and e["rpm"] > 0
    e = until(lambda: drops.listing()["drops"][0]["back"] and drops.listing()["drops"][0], 15)
    assert 5 < e["back"] < 12 and len(drops.listing()["drops"]) == 1


def test_openhood_giving_up_with_the_cable_gone(openhood, drops, pi):
    feed = openhood("die")
    until(lambda: drops.link and drops.link["before"], 20)
    pi.cable = {"present": False, "id": None}
    e = until(lambda: (drops.listing()["drops"] or [None])[0], 20)
    assert e["cause"] == "cable"
    until(lambda: feed.state()["tool"] == "exited")
    time.sleep(1)
    assert len(drops.listing()["drops"]) == 1 and feed.state()["drop"]["title"] == "The USB cable disappeared"


def test_stopping_openhood_logs_nothing(launcher, openhood, drops):
    openhood("live")
    until(lambda: drops.link and drops._marker().exists(), 20)
    launcher.MGR.stop()
    time.sleep(3.5)
    assert drops.listing()["drops"] == [] and not drops._marker().exists()


def test_openhood_being_killed_is_a_drop(launcher, openhood, drops):
    openhood("live")
    until(lambda: drops.link and drops._marker().exists(), 20)
    launcher.MGR.proc.kill()
    e = until(lambda: (drops.listing()["drops"] or [None])[0], 20)
    assert e["cause"] == "openhood" and e["exited"]
