"""Driving warnings and the road test: both are worked out from the values openhood is already
reading, so these tests feed values in and look at what's said, saved and printed."""
import json
import time

import pytest

from test_dropouts import Proc, pi, until   # noqa: F401  pi is a fixture

IDLE = {"rpm": 760, "speed": 0, "coolant": 88, "battery": 14.1, "boost": 0.02, "fuelTemp": 50, "airTemp": 25,
        "balance1": 2, "balance2": -1, "balance3": 6, "balance4": 0, "balance5": -3}


@pytest.fixture
def warn(launcher):
    return launcher.Warnings()


def feed(what, seconds, start, **values):
    """Values five times a second for so long, as the gauges' listener hands them on. Returns the time after."""
    for i in range(int(seconds * 5)):
        what.values(dict(values), start + i / 5)
    return start + seconds


def ids(warn, now, away=None):
    return [(w["id"], w["level"]) for w in warn.current(now, away)]


# --- warnings ---

def test_hot_coolant_warns_then_says_stop(warn):
    t = feed(warn, 60, 0, coolant=96, rpm=2500)
    assert ids(warn, t) == []
    t = feed(warn, 2, t, coolant=106)
    assert ids(warn, t) == []                       # not yet: it has to hold
    t = feed(warn, 2, t, coolant=106)
    assert warn.current(t) == [{"id": "coolant", "level": "warn", "value": 106}]
    t = feed(warn, 4, t, coolant=111)
    assert ids(warn, t) == [("coolant", "stop")]
    t = feed(warn, 4, t, coolant=104)
    assert ids(warn, t) == [("coolant", "stop")]    # no flickering on the way down
    t = feed(warn, 1, t, coolant=101)
    assert ids(warn, t) == []


def test_a_glitch_isnt_hot_coolant(warn):
    t = 0
    for _ in range(20):
        t = feed(warn, 1, t, coolant=90)
        t = feed(warn, 0.2, t, coolant=125)         # one odd reading, again and again
    assert ids(warn, t) == []


def test_not_charging_waits_for_the_glow_plugs_and_a_steady_reading(warn):
    t = feed(warn, 30, 0, rpm=0, battery=12.1)      # key on: nothing to say about charging
    t = feed(warn, 50, t, rpm=760, battery=12.6)    # just started, glow plugs still drawing
    assert ids(warn, t) == []
    t = feed(warn, 120, t, rpm=760, battery=14.0)
    t = feed(warn, 10, t, rpm=760, battery=12.8)    # a big load for a moment
    t = feed(warn, 5, t, rpm=760, battery=13.9)
    assert ids(warn, t) == []
    t = feed(warn, 16, t, rpm=2200, battery=12.4)
    assert warn.current(t) == [{"id": "charging", "level": "warn", "value": 12.4}]
    t = feed(warn, 1, t, rpm=2200, battery=13.1)
    assert ids(warn, t) == [("charging", "warn")]   # between the two: leave it as it is
    t = feed(warn, 1, t, rpm=2200, battery=13.6)
    assert ids(warn, t) == []


def test_switching_off_isnt_not_charging(warn):
    t = feed(warn, 100, 0, rpm=760, battery=12.4)
    assert ids(warn, t) == [("charging", "warn")]
    t = feed(warn, 1, t, rpm=0, battery=12.4)
    assert ids(warn, t) == []


def test_the_worst_comes_first(warn):
    t = feed(warn, 100, 0, rpm=2000, battery=12.2, coolant=112)
    assert ids(warn, t) == [("coolant", "stop"), ("charging", "warn")]


def test_a_lost_connection_says_nothing_is_watching(warn):
    t = feed(warn, 10, 0, rpm=2000, coolant=90)
    assert ids(warn, t, (2000, 3)) == []                    # it's often back in a few seconds
    assert ids(warn, t, (2000, 9)) == [("lost", "warn")]
    assert ids(warn, t, (2000, 121)) == []                  # not for ever
    assert ids(warn, t, (0, 30)) == []                      # the engine was off: just the key


def test_a_hot_engine_is_still_hot_when_the_connection_goes(warn):
    t = feed(warn, 10, 0, rpm=2000, coolant=112)
    assert ids(warn, t + 30, (2000, 30)) == [("coolant", "stop"), ("lost", "warn")]
    assert ids(warn, t + 130, (2000, 130)) == []            # too old to go on
    assert ids(warn, t + 30, (0, 30)) == []                 # switched off


def test_warnings_come_from_openhoods_stream_and_go_with_it(launcher, pi, monkeypatch):
    monkeypatch.setattr(launcher, "WARN", launcher.Warnings())
    monkeypatch.setattr(launcher, "DROPOUTS", launcher.Dropouts())
    monkeypatch.setattr(launcher.MGR, "tool", "openhood")
    clock = [1000.0]
    monkeypatch.setattr(launcher.time, "monotonic", lambda: clock[0])
    g = launcher.GaugeFeed()
    for _ in range(20):
        clock[0] += 0.3
        g._apply({"type": "values", "values": {"rpm": 2000, "coolant": 112}})
    assert launcher.health()["warnings"] == [{"id": "coolant", "level": "stop", "value": 112}]
    g._clear()                                              # openhood stopped
    assert launcher.driving_warnings() == []
    for _ in range(20):
        clock[0] += 0.3
        g._apply({"type": "values", "values": {"rpm": 2000, "coolant": 112}})
    monkeypatch.setattr(launcher.MGR, "tool", None)         # Stop it, on Home
    assert launcher.driving_warnings() == []


def test_the_dropout_log_says_when_its_news(launcher, pi, monkeypatch):
    d = launcher.Dropouts()
    p = Proc()
    d.connected("engine", "openhood", p)
    assert d.away() is None
    assert d.lost(p, rpm=1800) is True and d.lost(p, rpm=1800) is False
    rpm, gone = d.away()
    assert rpm == 1800 and gone >= 0
    d.ended(p)
    assert d.away() is None


# --- the road test ---

@pytest.fixture
def road(launcher, monkeypatch, tmp_path):
    """A road test with nothing to start or stop, and its reports in a folder of their own."""
    monkeypatch.setattr(launcher, "LOG_DIR", tmp_path)
    monkeypatch.setattr(launcher, "HISTORY_DIR", tmp_path / "history")
    monkeypatch.setattr(launcher, "VEHICLE_FILE", tmp_path / "vehicle.json")
    monkeypatch.setattr(launcher, "clock_synced", lambda: True)
    started, reads = [], []
    monkeypatch.setattr(launcher.MGR, "start", lambda tool, **k: started.append(tool))
    monkeypatch.setattr(launcher.MGR, "running", lambda tool: True)
    monkeypatch.setattr(launcher.ENGINE_FAULTS, "start", reads.append)
    r = launcher.RoadTest()
    monkeypatch.setattr(launcher, "ROAD", r)
    r.started, r.reads = started, reads
    yield r
    r.run = None                                            # ends its thread


def drive(road, start=1000.0):
    """Cold start, a run with one hard pull, then a warm idle. About 13 minutes."""
    t = feed(road, 120, start, **{**IDLE, "coolant": 40, "battery": 12.7})
    t = feed(road, 300, t, **{**IDLE, "rpm": 2200, "speed": 80, "coolant": 82, "boost": 0.5})
    t = feed(road, 10, t, **{**IDLE, "rpm": 3900, "speed": 96, "boost": 1.05, "coolant": 91, "airTemp": 44})
    t = feed(road, 300, t, **{**IDLE, "rpm": 2000, "speed": 64, "boost": 0.4, "coolant": 89})
    return feed(road, 45, t, **IDLE)


def only_job(launcher):
    reps = launcher.HISTORY.listing()["reports"]
    assert len(reps) == 1, reps
    return launcher.HISTORY.get(reps[0]["id"])["jobs"], reps[0]


def test_a_road_test_end_to_end(launcher, road):
    road.start()
    assert road.started == ["openhood"] and road.seconds() == 0
    drive(road)
    road.stop()
    jobs, summary = only_job(launcher)
    r = jobs[0]["result"]
    assert [j["kind"] for j in jobs] == ["road_test"]
    assert r["seconds"] == 774 and r["ended"] == "Stopped." and r["drops"] == 0
    assert r["peaks"] == {"rpm": 3900, "speed": 96, "boost": 1.05, "coolant": 91, "fuelTemp": 50, "airTemp": 44}
    assert 7.5 <= r["miles"] <= 7.8                         # 5 min at 80, 10 s at 96, 5 min at 64 km/h
    assert r["balance"] == [2, -1, 6, 0, -3] and 38 <= r["idle"] <= 41
    assert r["charging"] == {"mean": 14.0, "low": 12.7, "high": 14.1}
    assert road.reads == ["read"] and road.last["faults"] == "reading"      # the existing read-only job, once
    assert summary["road"] == {"seconds": 774, "miles": r["miles"]}
    assert summary["engine"] is None and summary["tests"] is None
    assert launcher.HISTORY.listing()["last"]["road"]["seconds"] == 774


def test_the_page_it_makes(launcher, road):
    road.start()
    drive(road)
    road.stop()
    jobs, summary = only_job(launcher)
    page = launcher.report_html(launcher.HISTORY.get(summary["id"]))
    for words in ("Road test report", "13 minutes, about 7.6 miles.", "3,900 rpm", "60 mph", "1.05 bar", "91 °C", "Normal",
                  "14.0 V, from 12.7 to 14.1", "Good", "+2.0, -1.0, +6.0, +0.0, -3.0", "Cylinder 3 outside 4 either way"):
        assert words in page, words
    assert "\u2014" not in page and "No Stop" not in page and "Lost connections" not in page


def test_a_cold_short_run_says_what_wasnt_measured(launcher, road):
    road.start()
    feed(road, 40, 0, **{**IDLE, "coolant": 30})
    road.stop()
    page = launcher.report_html(launcher.HISTORY.get(only_job(launcher)[1]["id"]))
    assert "40 seconds" in page or "39 seconds" in page
    assert page.count("Not measured") == 2 and "It never warmed up" in page


def test_trouble_is_marked(launcher, road):
    road.start()
    t = feed(road, 200, 0, **{**IDLE, "coolant": 112, "battery": 12.4, "boost": 1.5})
    road.lost()
    feed(road, 10, t + 30, **{**IDLE, "coolant": 112})
    road.stop()
    jobs, summary = only_job(launcher)
    assert jobs[0]["result"]["drops"] == 1
    page = launcher.report_html(launcher.HISTORY.get(summary["id"]))
    for words in ("Too hot.", "Check the alternator", "High for a Td5", "Lost connections"):
        assert words in page, words


def test_a_glitch_isnt_a_peak(road):
    road.start()
    t = 0
    for _ in range(30):
        t = feed(road, 2, t, **{**IDLE, "rpm": 2000, "boost": 0.6})
        t = feed(road, 0.2, t, **{**IDLE, "rpm": 5900, "boost": 2.9, "coolant": 128})
    peaks = road.state()["so_far"]["peaks"]
    assert (peaks["rpm"], peaks["boost"], peaks["coolant"]) == (2000, 0.6, 88)


def test_switching_off_at_the_end_isnt_a_drop(launcher, road):
    road.start()
    drive(road)
    road.lost()                                             # the key, then Stop
    road.stop()
    assert only_job(launcher)[0][0]["result"]["drops"] == 0


def test_the_distance_doesnt_jump_over_a_gap(road):
    road.start()
    t = feed(road, 60, 0, **{**IDLE, "rpm": 2000, "speed": 60})
    road.lost()
    feed(road, 60, t + 600, **{**IDLE, "rpm": 2000, "speed": 60})     # ten minutes away
    assert 1.2 <= road.state()["so_far"]["miles"] <= 1.3               # two minutes at 60 km/h


def test_a_power_cut_keeps_whats_been_saved(launcher, road):
    road.start()
    run = road.run
    feed(road, 60, 0, **IDLE)
    road._save(run)
    first = only_job(launcher)[0][0]
    feed(road, 60, 60, **{**IDLE, "coolant": 95})
    road._save(run)                                         # in its place, not a second one
    jobs, summary = only_job(launcher)
    assert len(jobs) == 1 and jobs[0]["seq"] == first["seq"]
    assert jobs[0]["result"]["peaks"]["coolant"] == 95 and jobs[0]["result"]["ended"] is None
    assert "the power went off first" in launcher.report_html(launcher.HISTORY.get(summary["id"]))


def test_it_saves_itself_as_it_goes(launcher, road, monkeypatch):
    monkeypatch.setattr(launcher, "ROAD_KEEP", 0.2)
    road.start()
    feed(road, 60, 0, **IDLE)
    until(lambda: launcher.HISTORY.listing()["reports"])


def test_a_deleted_report_comes_back_with_the_next_save(launcher, road):
    road.start()
    feed(road, 60, 0, **IDLE)
    road._save(road.run)
    launcher.HISTORY.delete(only_job(launcher)[1]["id"])
    road.stop()
    assert only_job(launcher)[0][0]["result"]["ended"] == "Stopped."


def test_the_fault_read_after_it_goes_in_the_same_report(launcher, road):
    road.start()
    run = road.run
    run["at"] = time.time() - 3 * 3600                      # a long drive
    feed(road, 60, 0, **IDLE)
    road._save(run)
    road.stop()
    names = ["fuel pump drive open load (Current)"]
    launcher.HISTORY.add("engine_read", {"mode": "read", "faults": {"raw": "00", "names": names,
                                                                    **launcher.group_engine_faults(names, "")}})
    jobs, summary = only_job(launcher)
    assert [j["kind"] for j in jobs] == ["road_test", "engine_read"] and summary["engine"]["current"] == 1
    page = launcher.report_html(launcher.HISTORY.get(summary["id"]))
    assert "Road test report" in page and "uel pump drive" in page


def test_its_a_page_of_its_own(launcher, road):
    """Straight after a Quick check, it doesn't go at the end of that report."""
    names = ["high speed crank (Logged)"]
    read = {"mode": "read", "faults": {"raw": "00", "names": names, **launcher.group_engine_faults(names, "")}}
    before = launcher.HISTORY.add("engine_read", read)
    road.start()
    feed(road, 60, 0, **IDLE)
    road.stop()
    after = launcher.HISTORY.add("engine_read", read)
    assert after == road.last["saved"]["id"] != before
    assert [j["kind"] for j in launcher.HISTORY.get(after)["jobs"]] == ["road_test", "engine_read"]
    assert launcher.HISTORY.get(after)["jobs"][1]["changes"]["since"]        # still compared with the one before


def test_too_short_to_save(launcher, road):
    road.start()
    feed(road, 5, 0, **IDLE)
    road.stop()
    assert launcher.HISTORY.listing()["reports"] == [] and road.reads == []
    assert road.state()["last"]["saved"] is None


def test_never_connected(launcher, road):
    road.start()
    assert road.state()["seconds"] == 0 and road.state()["so_far"]["peaks"] == {}
    road.stop()
    assert launcher.HISTORY.listing()["reports"] == []


def test_one_at_a_time_and_it_keeps_the_cable(launcher, road):
    with pytest.raises(launcher.LaunchError, match="no road test"):
        road.stop()
    road.start()
    with pytest.raises(launcher.LaunchError, match="already running"):
        road.start()
    with pytest.raises(launcher.LaunchError, match="road test is running"):
        launcher.cable_free_for_check()
    assert launcher.health()["road"] == 0
    road.stop()
    launcher.cable_free_for_check()
    assert launcher.health()["road"] is None


def test_a_refused_fault_read_still_keeps_the_test(launcher, road, monkeypatch):
    def refuse(mode):
        raise launcher.LaunchError("No USB cable found.")
    monkeypatch.setattr(launcher.ENGINE_FAULTS, "start", refuse)
    road.start()
    feed(road, 60, 0, **IDLE)
    road.stop()
    assert road.state()["last"]["faults"] == "No USB cable found." and only_job(launcher)


def test_it_ends_when_openhood_does(launcher, road, monkeypatch):
    monkeypatch.setattr(launcher.MGR, "running", lambda tool: False)
    road.start()
    feed(road, 60, 0, **IDLE)
    until(lambda: road.run is None, timeout=15)
    until(lambda: road.last)
    assert "openhood stopped" in only_job(launcher)[0][0]["result"]["ended"] and road.reads == []


def test_powering_off_keeps_it(launcher, road):
    road.start()
    feed(road, 60, 0, **IDLE)
    road.closing("The Pi was powered off, so the test ended.")
    jobs, summary = only_job(launcher)
    assert "powered off" in launcher.report_html(launcher.HISTORY.get(summary["id"])) and road.reads == []
    road.closing("again")                                   # nothing running: nothing to do
    assert json.dumps(jobs) == json.dumps(only_job(launcher)[0])


def test_openhoods_stream_feeds_it(launcher, road, pi):
    g = launcher.GaugeFeed()
    road.start()
    g._apply({"type": "values", "values": {"rpm": 2000, "coolant": 429.0}})
    g._apply({"type": "values", "values": {"rpm": 2100, "coolant": 90}})
    so_far = road.state()["so_far"]
    assert so_far["peaks"] == {"rpm": 2000}                 # the impossible reading never got here
