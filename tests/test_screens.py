"""Every screen at the Pi's 1000x600 CSS px: no page errors, no em dashes, nothing wider than the
screen, and the main screens (Home and both Gauges pages) don't scroll.

Starts launcher.py with the fakes, like tools/run-dev.sh but in a temporary home, on port 8000
(the port is fixed in launcher.py), so stop a running dev launcher first. Screenshots go to
test/screens/. Needs Playwright for Python: pip install playwright && playwright install chromium.
TD5_CHROMIUM can point at a Chromium binary to use instead of Playwright's own.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fake_github import FakeGitHub

playwright = pytest.importorskip("playwright.sync_api", reason="Playwright for Python isn't installed")

pytestmark = pytest.mark.screens
ROOT = Path(__file__).resolve().parent.parent
FAKES = ROOT / "test" / "fakes"
SHOTS = ROOT / "test" / "screens"
BASE = "http://127.0.0.1:8000"
HOME = {}   # the dev launcher's temporary home, for the screens that change it


def chromium_for_pdfs():
    """The History screen's PDFs: Playwright's own Chromium stands in for the Pi's."""
    exe = os.environ.get("TD5_CHROMIUM")
    if not exe:
        with playwright.sync_playwright() as p:
            exe = p.chromium.executable_path
    return exe


def port_busy(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture(scope="module")
def dev_launcher(tmp_path_factory, d2_copy):
    if port_busy(8000) or port_busy(4848):
        pytest.skip("port 8000 or 4848 is in use: stop the dev launcher first")
    home = tmp_path_factory.mktemp("screens-home")
    state = home / "state"
    for d in ("td5-launcher", "td5-logs", ".local/bin", "bl/10-0045"):
        (home / d).mkdir(parents=True)
    state.mkdir()
    (home / "bl/10-0045/max_brightness").write_text("255")
    (home / "bl/10-0045/brightness").write_text("255")
    (state / "pedal").write_text("03 C2")
    (home / ".local/bin/openhood").symlink_to(FAKES / "bin" / "openhood")
    shutil.copytree(d2_copy("serial-wabco"), home / "discovery2-diag")
    os.remove(home / "discovery2-diag" / "src" / "sitecustomize.py")      # no attacks here
    shutil.copy(ROOT / "reference" / "defender-1999" / "ecu-info.json", home / "td5-launcher")
    # The Update screen: a stand-in for GitHub with newer launchers than the one installed.
    gh = FakeGitHub(tmp_path_factory.mktemp("github"), home / "td5-launcher")
    base = (ROOT / "launcher.py").read_bytes()
    gh.commit("Test: the version installed", base + b"\n# 1\n")
    gh.commit("Test: README only", readme="test")
    gh.commit("Test: a second version", base + b"\n# 2\n")
    gh.commit("Test: a third version, with a longer subject line to see how the list wraps on the "
              "Pi's screen", base + b"\n# 3\n")
    gh.set_up()
    gh.install(base + b"\n# 1\n")
    HOME["dir"], HOME["state"] = home, state
    env = {**os.environ, "HOME": str(home), "TD5_CABLE": "/dev/null",
           "TD5_BACKLIGHT_GLOB": str(home / "bl" / "*"), "TD5_TEST_STATE": str(state),
           "FAKE_SERIAL_LOG": str(state / "serial.log"), "FAKE_WABCO_MODE": "normal",
           "FAKE_WABCO_STATE": str(state / "wabco.json"),
           "FAKE_TD5_SERIAL": str(FAKES / "serial-td5" / "serial" / "__init__.py"),
           "PATH": f"{FAKES / 'bin'}{os.pathsep}{os.environ['PATH']}",
           "TD5_CHROMIUM_BIN": os.environ.get("TD5_CHROMIUM_BIN") or chromium_for_pdfs()}
    for k in ("TD5_ATTACK_PLAN", "TD5_ATTACK_LOG"):
        env.pop(k, None)
    running = []

    def stop():
        proc = running.pop()
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()

    def start():
        proc = subprocess.Popen([sys.executable, str(ROOT / "launcher.py")], cwd=ROOT, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        running.append(proc)
        end = time.monotonic() + 15
        while not port_busy(8000):
            if time.monotonic() > end or proc.poll() is not None:
                proc.kill()
                pytest.fail("launcher.py didn't start")
            time.sleep(0.2)
    HOME["restart"] = lambda: (stop(), start())
    start()
    yield state
    stop()


@pytest.fixture(scope="module")
def page(dev_launcher):
    SHOTS.mkdir(exist_ok=True)
    with playwright.sync_playwright() as p:
        exe = os.environ.get("TD5_CHROMIUM")
        browser = p.chromium.launch(**({"executable_path": exe} if exe else {}))
        pg = browser.new_page(viewport={"width": 1000, "height": 600})
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(f"page error: {e}"))
        pg.on("console", lambda m: m.type == "error" and pg.errors.append(f"console: {m.text}"))
        pg.on("response", lambda r: r.status >= 400 and pg.errors.append(f"{r.status} {r.url}"))
        pg.goto(BASE + "/")
        pg.wait_for_timeout(1500)
        yield pg
        browser.close()


# Every bit of text you can see: its size, its colour against what's behind it, and whether it's cut off.
TEXT = """() => {
    const rgb = (c) => { const m = c.match(/[\\d.]+/g).map(Number); return m.length < 4 ? [...m, 1] : m; };
    const lum = (c) => { const [r, g, b] = c.slice(0, 3).map((v) => { v /= 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
                         return .2126 * r + .7152 * g + .0722 * b; };
    const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
    const behind = (el) => { const stack = []; for (let e = el; e; e = e.parentElement) stack.push(rgb(getComputedStyle(e).backgroundColor));
                             return stack.reverse().reduce((under, c) => over(c, under), [255, 255, 255, 1]); };
    const small = [], faint = [], cut = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
        const t = walk.currentNode.textContent.trim(), el = walk.currentNode.parentElement;
        if (!t || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || el.closest('script, style, iframe')) continue;
        const cs = getComputedStyle(el), svg = el.closest('svg'), px = parseFloat(cs.fontSize);
        const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        if (!r.width) continue;
        const box = svg && svg.getBoundingClientRect(), vb = svg && svg.viewBox.baseVal;
        const scale = svg && vb.width ? Math.min(box.width / vb.width, box.height / vb.height) : 1;
        if (px * scale < 14.9) small.push(`${(px * scale).toFixed(1)}px ${t.slice(0, 50)}`);
        if (!svg && el.scrollWidth > el.clientWidth + 1 && cs.overflowX !== 'visible' && cs.display !== 'inline') cut.push(t.slice(0, 60));
        if (svg || el.closest('[disabled]') || !hit || !(el.contains(hit) || hit.contains(el))) continue;     // drawings, or under a sheet
        const back = behind(el), a = lum(over(rgb(cs.color), back)), b = lum(back);
        const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05), big = px >= 24 || (px >= 18.6 && cs.fontWeight >= 700);
        if (ratio < (big ? 3 : 4.5)) faint.push(`${ratio.toFixed(1)}:1 ${t.slice(0, 50)}`);
    }
    return { small, faint, cut };
}"""


def night(page, on):
    page.evaluate("(on) => { if (on) document.documentElement.dataset.theme = 'night'; else delete document.documentElement.dataset.theme; }", on)


def look(page, name):
    page.wait_for_timeout(600)
    page.screenshot(path=str(SHOTS / f"{name}.png"))
    day = page.evaluate(TEXT)
    night(page, True)
    dark = page.evaluate(TEXT)
    page.screenshot(path=str(SHOTS / f"night-{name}.png"))
    night(page, False)
    info = page.evaluate("""() => {
        const panel = [...document.querySelectorAll('main > section.panel')].find((s) => !s.hidden);
        const doc = document.scrollingElement;
        return {panel: panel && panel.id, docScrolls: doc.scrollHeight > innerHeight || doc.scrollWidth > innerWidth,
                overY: Math.max(0, ...[panel, ...document.querySelectorAll('#g-drive, #g-check')]
                    .map((e) => e && !e.hidden && e.checkVisibility() ? e.scrollHeight - e.clientHeight : 0)),
                overX: panel ? panel.scrollWidth - panel.clientWidth : 0,
                emDash: document.body.innerText.includes('\\u2014')};
    }""")
    info["small"], info["cut"] = day["small"], day["cut"]
    info["faint"] = day["faint"] + [f"at night: {f}" for f in dark["faint"]]
    errors, page.errors[:] = list(page.errors), []
    return info, errors


def api(page, path, method="GET"):
    return page.evaluate("""([path, method]) => fetch(path, {method, headers: {'X-Launcher': '1'}})
                            .then((r) => r.json())""", [path, method])


def wait_api(page, path, done, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = api(page, path)
        if done(st):
            return st
        time.sleep(1)
    raise AssertionError(f"{path} didn't finish")


def go_home(page):
    page.keyboard.press("Escape")   # closes a picker or the keypad left open by the screen before
    page.click("#home")
    page.wait_for_timeout(500)


# (name, how to get there, main screen?)
def home(page): go_home(page)
def gauges_driving(page): page.click("#gauges-nav"); page.wait_for_timeout(4000)
def gauges_check(page): page.click("#gauges-nav"); page.click("[data-gpage='check']"); page.wait_for_timeout(2500)
def record_ready(page):
    page.wait_for_selector("#g-rec:not([disabled])", timeout=30000)


def recording(page):
    """Recording diagnostic data, whichever screen ran before, with no picker left open."""
    page.keyboard.press("Escape")
    if not api(page, "/api/gauges").get("recording"):
        gauges_record_choose(page)
        page.click("#rp-diag")
        page.wait_for_timeout(2500)


def gauges_record_choose(page):
    page.keyboard.press("Escape")
    gauges_check(page)
    record_ready(page)
    page.click("#g-rec")
def gauges_recording_diag(page): recording(page)
def gauges_mark(page): recording(page); page.click("#g-mark")


def gauges_marked(page):
    gauges_mark(page)
    page.click("#mp-keys [data-i='1']")
    page.wait_for_timeout(300)


def gauges_diag_saved(page):
    recording(page)
    page.click("#g-rec")
    page.wait_for_selector("#msg-title")


def vehicle_unset(page): go_home(page); page.click("#open-vehicle"); page.wait_for_timeout(500)


def vehicle_set(page):
    vehicle_unset(page)
    assert page.text_content("#veh-name") == "Not set yet"
    page.click("[data-model='defender']")
    page.wait_for_timeout(500)
    page.click("[data-aircon='false']")
    page.wait_for_timeout(800)
    assert page.text_content("#veh-msg") == "Saved."
    assert page.evaluate("getComputedStyle(document.querySelector('#veh-msg')).color") == "rgb(24, 111, 60)"   # --go-ink
    assert page.get_attribute("[data-model='defender']", "aria-pressed") == "true"
    assert page.get_attribute("[data-aircon='false']", "aria-pressed") == "true"
    assert page.text_content("#veh-name") == "Defender Td5"
    assert api(page, "/api/health")["vehicle"] == {"reg": "", "model": "defender", "aircon": False, "revcounter": None}


def network(page): go_home(page); page.click("#open-net")
def brake(page): go_home(page); page.click("#open-brake")
def abs_start(page): go_home(page); page.click("#open-abs")
def clear_confirm(page): abs_start(page); page.click("#abs-clear-btn")
def pump_confirm(page): abs_start(page); page.click("#abs-pump-btn")
def ecu_saved(page): go_home(page); page.click("#open-ecu")


def abs_result(page):
    abs_start(page)
    page.click("#abs-run")
    wait_api(page, "/api/abscheck", lambda st: not st["running"])
    page.wait_for_timeout(1500)


def abs_live(page):
    abs_start(page)
    page.click("#abs-live-btn")
    wait_api(page, "/api/abstools", lambda st: st["live"] and st["live"]["t"] is not None)
    page.wait_for_timeout(1500)


def pump_result(page):
    pump_confirm(page)
    page.click("#abstool-go")
    wait_api(page, "/api/abstools", lambda st: not st["running"])
    page.wait_for_timeout(1500)


def faults_start(page): go_home(page); page.click("#open-faults")
def faults_engine_confirm(page): faults_start(page); page.click("[data-fc='engine-ask']")


def faults_engine_read(page):
    faults_start(page)
    page.click("[data-fc='engine-read']")
    wait_api(page, "/api/enginefaults", lambda st: not st["running"])
    page.wait_for_timeout(1500)


def faults_engine_cleared(page):
    faults_engine_confirm(page)
    page.click("[data-fc='engine-clear']")
    wait_api(page, "/api/enginefaults", lambda st: not st["running"])
    page.wait_for_timeout(1500)


def faults_abs_cleared(page):
    faults_start(page)
    page.click("[data-fc='abs-ask']")
    page.click("[data-fc='abs-clear']")
    wait_api(page, "/api/abstools", lambda st: not st["running"] and st["mode"] == "clear")
    page.wait_for_timeout(1500)


def faults_both(page):
    faults_start(page)
    last = api(page, "/api/abscheck")["finished"] or 0
    page.click("#fc-both")
    wait_api(page, "/api/enginefaults", lambda st: not st["running"])
    # Read both starts the ABS check once the engine read is done
    wait_api(page, "/api/abscheck", lambda st: not st["running"] and (st["finished"] or 0) > last)
    page.wait_for_timeout(1500)


def earlier_checks_differ():
    """Rewrite the last saved read of each unit, so the next one finds changes of every kind."""
    folder, done = HOME["dir"] / "td5-logs" / "history", set()
    jobs = [(j["seq"], path, i) for path in folder.glob("*.json") for i, j in enumerate(json.loads(path.read_text())["jobs"])]
    for _, path, i in sorted(jobs, key=lambda x: -x[0]):
        rep = json.loads(path.read_text())
        kind, r = rep["jobs"][i]["kind"], rep["jobs"][i]["result"]
        if not kind.endswith("_read") or kind in done:
            break
        done.add(kind)
        if kind == "abs_read":
            r["current"]["faults"] = []
            r["logged"]["faults"].append({"code": "04-05", "text": "FL wheel sensor - output low", "kind": ""})
        else:
            r["faults"].update(raw="", stored=[{"text": "MAF sensor, signal low", "kind": ""}])
        path.write_text(json.dumps(rep))
    assert done == {"abs_read", "engine_read"}


def faults_changed(page):
    earlier_checks_differ()
    faults_both(page)
    text = page.inner_text("#fc-abs-body")
    assert "Now current" in text and "04-05 FL wheel sensor, output low" in text, text
    assert "Gone\nMAF sensor, signal low" in page.inner_text("#fc-engine-body .diff")


def quick_changed(page):
    earlier_checks_differ()
    quick_result(page)
    text = page.inner_text("#qc-list")
    assert "1 now current, 1 gone since the last check." in text and "1 gone since the last check." in text, text


def quick_start(page): go_home(page); page.click("#open-quick")


def quick_result(page):
    quick_start(page)
    page.click("#qc-run")
    wait_api(page, "/api/enginefaults", lambda st: not st["running"])
    page.wait_for_timeout(2500)
    wait_api(page, "/api/abscheck", lambda st: not st["running"])
    page.wait_for_timeout(1500)


def outputs_start(page): go_home(page); page.click("#open-outputs")


def pump_heard(page):
    pump_result(page)
    assert "Did you hear the pump?" in page.inner_text("#abstool-body")
    page.click("#abstool-body [data-worked='true']")
    page.wait_for_selector("#abstool-body [data-worked='true'][aria-pressed='true']")
    text = page.inner_text("#abstool-body")
    assert "measure the voltage at the pump" in text and "fuse and relay. If they're fine" not in text, text


def pump_not_heard(page):
    page.click("#abstool-body [data-worked='false']")
    page.wait_for_selector("#abstool-body [data-worked='false'][aria-pressed='true']")
    assert "Check the ABS pump fuse and relay" in page.inner_text("#abstool-body")
    assert "Still running after 10 seconds? Turn the key off." in page.inner_text("#abstool-body")


def history(page): go_home(page); page.click("#open-history"); page.wait_for_timeout(1200)


def history_keypad(page):
    history(page)
    page.click("#hist-reg-btn")
    for key in ("A", "B", "1", "2", "space", "C", "D", "E"):
        page.click(f"#kp-keys [data-k='{key}']")


def history_reg_saved(page):
    page.click("#kp-done")
    page.wait_for_timeout(1200)
    assert page.text_content("#hist-plate") == "AB12 CDE"


def history_mileage(page):
    page.click("[data-ha='mileage']")
    page.keyboard.type("123456")


def history_message(page, button):
    page.click(f"[data-ha='{button}']")
    page.wait_for_function("() => { const t = document.querySelector('#hist-msg').textContent; "
                           "return t && !t.endsWith('\u2026'); }", timeout=90000)
    page.wait_for_timeout(1000)


def history_pdf(page):
    page.click("#kp-done")
    page.wait_for_timeout(1000)
    history_message(page, "pdf")
    assert page.text_content("#hist-msg").startswith("Saved the PDF"), page.text_content("#hist-msg")


def history_usb(page):
    (HOME["state"] / "usbstick").mkdir(exist_ok=True)
    history_message(page, "usb")
    assert "You can take the stick out" in page.text_content("#hist-msg"), page.text_content("#hist-msg")
    assert list((HOME["state"] / "usbstick" / "td5-reports").glob("AB12CDE-*.pdf"))


def storage(page): history(page); page.click("#open-storage"); page.wait_for_timeout(800)


def gauges_dropped(page):
    """openhood loses the car while the Pi's power dips: the gauges say so, then it comes back."""
    state = HOME["state"]
    api(page, "/api/stop", "POST")
    (state / "gaugemode").write_text("drop")
    try:
        gauges_check(page)
        page.click("[data-gpage='drive']")
        page.wait_for_function("() => /Live from/.test(document.querySelector('#g-state').textContent)", timeout=30000)
        page.wait_for_timeout(1500)
        (state / "throttled").write_text("throttled=0x50005\n")
        page.wait_for_function("() => /power dipped/.test(document.querySelector('#g-state').textContent)", timeout=30000)
    finally:
        (state / "gaugemode").write_text("live")
        (state / "throttled").unlink(missing_ok=True)


def drops_samples():
    """One lost connection of each kind, as the launcher logs them."""
    now, fine = time.time(), {"now": False, "earlier": False}
    base = {"clock_ok": True, "back": None, "exited": False, "said": "", "cable": True, "cable_changed": False,
            "power": fine, "power_before": fine, "kernel": [], "unit": "engine", "via": "openhood"}
    lost = "Lost the car (no answer from the car). Trying again in 5 s."
    return [{**base, "id": str(n), "at": now - ago, **e} for n, (ago, e) in enumerate([
        (9 * 86400, {"unit": "abs", "via": "the ABS live view", "lasted": 48, "moved": True, "said": "The ABS unit stopped answering."}),
        (8 * 86400, {"lasted": 400, "exited": True, "said": "TypeError: Cannot read properties of undefined"}),
        (3 * 86400, {"restart": True}),
        (2 * 86400, {"lasted": 1310, "rpm": 0, "speed": 0, "battery": 12.3, "said": lost}),
        (90000, {"lasted": 760, "rpm": 2150, "speed": 77, "battery": 13.9, "cable_changed": True, "back": 21.4, "said": lost,
                 "kernel": [{"t": 1, "text": "usb 1-1.2: USB disconnect, device number 4"},
                            {"t": 2, "text": "ftdi_sio ttyUSB0: FTDI USB Serial Device converter now disconnected from ttyUSB0"}]}),
        (3600, {"lasted": 95, "rpm": 780, "speed": 0, "battery": 13.8, "power": {"now": False, "earlier": True}, "back": 8.2,
                "said": lost, "kernel": [{"t": 1, "text": "hwmon hwmon1: Undervoltage detected!"}]})])]


def drops(page):
    (HOME["dir"] / "td5-logs" / "dropouts.log").write_text("".join(json.dumps(e) + "\n" for e in drops_samples()))
    history(page)
    page.click("#open-drops")
    page.wait_for_timeout(800)
    assert page.eval_on_selector_all("#drop-list .lamp", "els => els.map((e) => e.textContent)") == \
        ["Power", "USB cable", "Went quiet", "Pi off", "openhood", "Went quiet"]


def storage_confirm(page): storage(page); page.click("[data-st='logs-ask']")


def outputs_ran(page):
    outputs_start(page)
    page.click("#ot-conn")
    wait_api(page, "/api/bench/engine", lambda st: st["ready"])
    page.wait_for_timeout(1200)
    for cmd, answer, shown in (("injector_2", "true", "Clicked"), ("glow_plugs", "false", "Didn't work")):
        page.click(f"[data-ot='{cmd}']")
        wait_api(page, "/api/bench/engine", lambda st: not st["busy"] and any(r["cmd"] == cmd for r in st["results"]))
        page.click(f"#ot-note [data-worked='{answer}']", timeout=5000)
        page.wait_for_selector(f"#ot-note [data-worked='{answer}'][aria-pressed='true']", timeout=5000)
        assert shown in page.inner_text(f"[data-ot='{cmd}']")
    assert "Saved in the History report." in page.inner_text("#ot-note")
    page.wait_for_timeout(1200)


def history_tests(page):
    """The tests just run are in the newest report, with what was said about them."""
    history(page)
    rep = api(page, "/api/history")["reports"][0]
    assert rep["tests"] == {"worked": 1, "failed": 2, "unknown": 0}, rep
    assert "Tests: 1 worked, 2 didn't" in page.inner_text("#hist-list li:first-child")
    text = page.frame_locator("#hist-frame").locator("body").inner_text()
    for part in ("Engine ECU, output tests", "Injector 2", "Yes", "Glow plugs", "No", "ABS, pump run"):
        assert part in text, (part, text)
    page.frame_locator("#hist-frame").locator("table.tests").last.scroll_into_view_if_needed()


def bleed_start(page): go_home(page); page.click("#open-bleed")


def bleed_running(page):
    bleed_start(page)
    page.click("#bl-conn")
    wait_api(page, "/api/bench/abs", lambda st: st["ready"])
    page.wait_for_timeout(1200)
    page.click("[data-bl='power_bleed']")
    wait_api(page, "/api/bench/abs", lambda st: st["busy"] == "power_bleed")
    page.wait_for_timeout(2500)


def bleed_done(page):
    page.click("[data-bl='power_stop']")
    wait_api(page, "/api/bench/abs", lambda st: not st["busy"])
    page.click("[data-bl='modulator_bleed']")
    wait_api(page, "/api/bench/abs", lambda st: not st["busy"] and len(st["results"]) >= 2)
    page.wait_for_timeout(1200)


def updates(page): go_home(page); page.click("#update")


def updates_not_set_up(page):
    repo = HOME["dir"] / "td5-launcher" / "repo"
    repo.rename(repo.with_name("repo-off"))
    try:
        updates(page)
        page.wait_for_timeout(300)
    finally:
        repo.with_name("repo-off").rename(repo)


def updates_checked(page):
    updates(page)
    page.click("#up-check")
    wait_api(page, "/api/selfupdate", lambda st: not st["busy"])
    page.wait_for_timeout(1200)


def updates_installed(page):
    page.click("#up-install")
    wait_api(page, "/api/selfupdate", lambda st: not st["busy"])
    page.wait_for_timeout(1200)
    st = api(page, "/api/selfupdate")
    assert st["ok"] and st["installed"]["subject"].startswith("Test: a third version"), st["log"]


def gaugevals(**values):
    """What the fake openhood reads from now on, instead of its made-up drive. Nothing: back to that."""
    (HOME["state"] / "gaugevals").write_text(json.dumps(values))


WARM_IDLE = {"rpm": 760, "speed": 0, "coolant": 88, "battery": 14.1, "boost": 0.02}


def road_start(page): go_home(page); page.click("#open-road"); page.wait_for_timeout(1200)


def road_running(page):
    """Driving, then parked and idling, warm."""
    gaugevals()
    road_start(page)
    if page.inner_text("#rt-go") != "Stop":
        page.click("#rt-go")
        wait_api(page, "/api/roadtest", lambda st: st["running"] and (st["seconds"] or 0) >= 6)
    gaugevals(**WARM_IDLE)
    wait_api(page, "/api/roadtest", lambda st: st["so_far"]["idle"] >= 11)
    page.wait_for_timeout(1200)


def road_report(page):
    """Stop, the fault read, and the report opens by itself."""
    road_running(page)
    page.click("#rt-go")
    page.wait_for_selector("#history:not([hidden])", timeout=90000)
    gaugevals()
    page.wait_for_timeout(1200)


SCREENS = [("home", home, True), ("vehicle", vehicle_unset, True), ("vehicle-set", vehicle_set, True),
           ("gauges-driving", gauges_driving, True),
           ("gauges-engine-check", gauges_check, True), ("gauges-record-choose", gauges_record_choose, True),
           ("gauges-recording-diag", gauges_recording_diag, True), ("gauges-mark", gauges_mark, True),
           ("gauges-marked", gauges_marked, True), ("gauges-diag-saved", gauges_diag_saved, False),
           ("network", network, False),
           ("brake", brake, False), ("abs", abs_start, False), ("abs-result", abs_result, False),
           ("abs-live", abs_live, False), ("abs-clear-confirm", clear_confirm, False),
           ("abs-pump-confirm", pump_confirm, False), ("abs-pump-result", pump_result, False),
           ("abs-pump-heard", pump_heard, False), ("abs-pump-not-heard", pump_not_heard, False),
           ("ecu-info-saved", ecu_saved, False), ("quick", quick_start, False),
           ("quick-result", quick_result, False), ("faults", faults_start, False),
           ("faults-engine-read", faults_engine_read, False),
           ("faults-engine-clear-confirm", faults_engine_confirm, False),
           ("faults-engine-cleared", faults_engine_cleared, False), ("faults-abs-cleared", faults_abs_cleared, False),
           ("faults-both", faults_both, False), ("faults-changed", faults_changed, False),
           ("quick-changed", quick_changed, False),
           ("outputs", outputs_start, False), ("outputs-ran", outputs_ran, False),
           ("history-tests", history_tests, True),
           ("bleed", bleed_start, False), ("bleed-running", bleed_running, False), ("bleed-done", bleed_done, False),
           ("updates-not-set-up", updates_not_set_up, False), ("updates", updates, False),
           ("updates-checked", updates_checked, False), ("updates-installed", updates_installed, False),
           ("history", history, True), ("history-keypad", history_keypad, True),
           ("history-reg-saved", history_reg_saved, True), ("history-mileage", history_mileage, True),
           ("history-pdf", history_pdf, True), ("history-usb", history_usb, True),
           ("storage", storage, True), ("storage-confirm", storage_confirm, True),
           ("gauges-dropped", gauges_dropped, True), ("drops", drops, False),
           ("road", road_start, True), ("road-running", road_running, True), ("road-report", road_report, True),
           ("home-after-faults", home, True)]


@pytest.mark.parametrize("name,goto,main", SCREENS, ids=[s[0] for s in SCREENS])
def test_screen(page, name, goto, main):
    goto(page)
    info, errors = look(page, name)
    assert not errors
    assert not info["emDash"]
    assert not info["docScrolls"], "the page itself scrolls"
    assert info["overX"] <= 0, f"{info['overX']} px wider than the screen"
    assert not info["small"], "text under 15 px, about 2 mm on the Pi's screen"
    assert not info["faint"], "text too close to its background's colour"
    if main:
        assert info["overY"] <= 0, f"a main screen scrolls by {info['overY']} px"


def visible_panel(page):
    page.wait_for_timeout(700)
    return page.evaluate("""() => { const p = [...document.querySelectorAll('main > section.panel')]
                                    .find((s) => !s.hidden); return p ? p.id : 'view'; }""")


def press_back(page):
    page.locator("main > section.panel:not([hidden]) button:visible", has_text="Back").first.click()
    return visible_panel(page)


# (what to tap from Home, the screen that opens, where its Back goes)
BACK_TRIPS = [
    (["#open-quick"], "quick", "chooser"), (["#open-faults"], "faults", "chooser"),
    (["#open-gauges"], "gauges", "chooser"), (["#gauges-nav"], "gauges", "chooser"),
    (["#open-outputs"], "outputs", "chooser"), (["#open-brake"], "brake", "chooser"),
    (["#open-ecu"], "ecu", "chooser"), (["#open-abs"], "abs", "chooser"),
    (["#open-pump"], "abstool", "chooser"),              # not ABS check: it wasn't opened from there
    (["#open-bleed"], "bleed", "chooser"), (["#open-net"], "network", "chooser"),
    (["#chip-net"], "network", "chooser"), (["#update"], "updates", "chooser"),
    (["#open-abs", "#abs-pump-btn"], "abstool", "abs"), (["#open-abs", "#abs-clear-btn"], "abstool", "abs"),
    (["#open-abs", "#abs-live-btn"], "abslive", "abs"),
    (["#open-quick", "[data-qc='faults']"], "faults", "quick"), (["#open-quick", "[data-qc='abs']"], "abs", "quick"),
    (["#open-quick", "[data-qc='ecu']"], "ecu", "quick"), (["#open-faults", "#gauges-nav"], "gauges", "faults"),
    (["#open-history"], "history", "chooser"), (["#open-history", "#open-storage"], "storage", "history"),
    (["#open-history", "#open-drops"], "drops", "history"),
    (["#open-quick", "#qc-report"], "history", "quick"), (["#open-faults", "#fc-report"], "history", "faults"),
    (["#open-vehicle"], "vehicle", "chooser"),
]


@pytest.mark.parametrize("taps,screen,back_to", BACK_TRIPS, ids=["-".join(t[0]) for t in BACK_TRIPS])
def test_back_goes_where_you_came_from(page, taps, screen, back_to):
    go_home(page)
    for tap in taps:
        page.click(tap)
        page.wait_for_timeout(500)
    assert visible_panel(page) == screen
    assert press_back(page) == back_to
    assert not page.errors


def test_back_walks_back_out(page):
    go_home(page)
    for tap in ("#open-quick", "[data-qc='abs']", "#abs-pump-btn"):
        page.click(tap)
        page.wait_for_timeout(500)
    assert [press_back(page) for _ in range(3)] == ["abs", "quick", "chooser"]


def test_diagnostic_recording_keeps_every_line_and_the_marks(page):
    if api(page, "/api/gauges").get("recording"):
        api(page, "/api/gauges/record/stop", "POST")
    go_home(page)
    gauges_record_choose(page)
    assert "for testing" in page.inner_text("#rp-diag").lower()
    page.click("#rp-diag")
    page.wait_for_timeout(3000)
    assert page.inner_text("#g-rec").endswith("Diagnostic data")
    page.click("#g-mark")
    page.click("#mp-keys [data-i='0']")
    page.wait_for_timeout(1500)
    assert page.inner_text("#g-mark") == "Marked 1"
    page.click("#g-mark")
    assert page.inner_text("#mp-last").startswith("Last mark: 1, Idle, at 0:0")
    page.click("#mp-cancel")
    page.click("#g-rec")
    page.wait_for_timeout(800)
    assert page.inner_text("#msg-title") == "Diagnostic data saved"
    assert "for testing" in page.inner_text("#msg-text") and "Copy to USB" in page.inner_text("#msg-text")
    assert page.inner_text("#msg-log").endswith("* ~/Downloads/")
    logs = HOME["dir"] / "td5-logs"
    diag = max(logs.glob("drive-*-diagnostic.txt"))
    text = diag.read_text()
    assert text.startswith("# Td5 diagnostic data, for testing\n") and "Engine ECU: map sttlp005" in text
    assert " -> 82 13 F1 21 1B C2\n" in text and " 61 1C " in text and " MARK 1 Idle\n" in text
    assert text.index("# Record pressed") < text.index(" MARK 1 Idle")
    rows = (logs / diag.name.replace("-diagnostic.txt", ".csv")).read_text().splitlines()
    assert rows[0].endswith(",mark") and sum(r.endswith(",1 Idle") for r in rows) == 1
    assert not page.errors


def test_a_slow_tap_isnt_lost(page):
    """The screens that poll draw their buttons again every second. A finger that was down at that
    moment used to lose its tap, on the bleed's Stop button too."""
    def slow_tap(selector):
        box = page.locator(selector).bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(2300)          # at least two polls
        page.mouse.up()

    bleed_start(page)
    page.click("#bl-conn")
    wait_api(page, "/api/bench/abs", lambda st: st["ready"])
    page.wait_for_timeout(1200)
    slow_tap("[data-bl='power_bleed']")
    page.wait_for_selector("[data-bl='power_stop']", timeout=5000)
    slow_tap("[data-bl='power_stop']")
    st = wait_api(page, "/api/bench/abs", lambda st: not st["busy"])
    assert st["results"][-1]["stopped_by"] and st["results"][-1]["ran"] < 9, st["results"]
    faults_start(page)
    page.wait_for_timeout(1200)
    slow_tap("[data-fc='engine-ask']")
    page.wait_for_selector("[data-fc='engine-cancel']", timeout=3000)
    page.click("[data-fc='engine-cancel']")
    assert not page.errors


def test_report_button_opens_the_saved_report(page):
    go_home(page)
    page.click("#open-quick")
    page.wait_for_timeout(800)
    rid = page.get_attribute("#qc-report", "data-id")
    assert rid and page.is_visible("#qc-report")
    page.click("#qc-report")
    page.wait_for_timeout(1200)
    assert page.get_attribute(f"[data-hist='{rid}']", "aria-current") == "true"
    assert page.get_attribute("#hist-frame", "src").startswith(f"/api/history/{rid}/report")


def test_rev_counter_sweep_follows_your_vehicle(page):
    """Not fitted: Output tests leaves the sweep out. Fitted: it's back."""
    vfile = HOME["dir"] / "td5-launcher" / "vehicle.json"
    saved = json.loads(vfile.read_text()) if vfile.exists() else {}
    try:
        go_home(page)
        page.click("#open-vehicle")
        page.wait_for_timeout(500)
        for fitted in (False, True):
            page.click(f"[data-revcounter='{str(fitted).lower()}']")
            page.wait_for_timeout(800)
            assert page.text_content("#veh-msg") == "Saved."
            assert page.get_attribute(f"[data-revcounter='{str(fitted).lower()}']", "aria-pressed") == "true"
            assert page.get_attribute(f"[data-revcounter='{str(not fitted).lower()}']", "aria-pressed") == "false"
            assert api(page, "/api/health")["vehicle"]["revcounter"] is fitted
        page.click("[data-revcounter='false']")
        page.wait_for_timeout(800)
        outputs_start(page)
        page.wait_for_timeout(1000)
        shown = page.eval_on_selector_all("#ot-tests [data-ot]", "els => els.map((e) => e.dataset.ot)")
        assert shown == ["fuel_pump", "glow_plugs", "mil_lamp", "temp_gauge"]
        go_home(page)
        page.click("#open-vehicle")
        page.wait_for_timeout(500)
        page.click("[data-revcounter='true']")
        page.wait_for_timeout(800)
        outputs_start(page)
        page.wait_for_timeout(1000)
        assert page.is_visible("#ot-tests [data-ot='rev_counter']")
    finally:
        vfile.write_text(json.dumps(saved))
        page.reload()
        page.wait_for_timeout(1000)


def test_air_con_faults_follow_your_vehicle(page):
    """Not set: the air con faults count, with a hint. Fitted: they count. Not fitted: grey, and not counted."""
    vfile = HOME["dir"] / "td5-launcher" / "vehicle.json"
    saved = json.loads(vfile.read_text()) if vfile.exists() else {}
    try:
        for aircon, grey, hint in ((None, False, True), (True, False, False), (False, True, False)):
            v = {k: x for k, x in saved.items() if k != "aircon"}
            if aircon is not None:
                v["aircon"] = aircon
            vfile.write_text(json.dumps(v))
            page.reload()
            page.wait_for_timeout(1500)
            faults_start(page)
            page.wait_for_timeout(1500)
            if "Current faults" not in page.inner_text("#fc-engine-body"):
                faults_engine_read(page)
            text = page.inner_text("#faults")
            lists = page.inner_text("#fc-engine-body").split("Tap a fault")[0]
            assert ("normal with none fitted" in text) is grey, text
            assert ("No air con fitted?" in text) is hint, text
            assert ("ir conditioning" in lists) is not grey, text
    finally:
        vfile.write_text(json.dumps(saved))
        page.reload()


# --- night mode, the fault sheets, More, and what's kept over a restart ----------------------------

def sheet(page):
    return page.inner_text("#sheet-title"), page.inner_text("#sheet-body")


def looks_right(page, name):
    info, errors = look(page, name)
    assert not errors and not info["emDash"] and not info["docScrolls"]
    assert not info["small"] and not info["faint"] and info["overX"] <= 0, info


def test_night_mode_is_kept(page):
    def is_night():
        return page.evaluate("document.documentElement.dataset.theme === 'night'")
    go_home(page)
    assert not is_night() and page.get_attribute("#night", "aria-pressed") == "false"
    page.click("#night")
    page.wait_for_timeout(3500)             # past a health poll, which mustn't turn it off again
    assert is_night() and page.get_attribute("#night", "aria-pressed") == "true"
    page.reload(wait_until="commit")
    page.wait_for_selector("#night", state="attached")
    assert is_night()                       # from the first paint, not once the script has run
    page.wait_for_timeout(1500)
    history(page)
    body = page.frame_locator("#hist-frame").locator("body")
    assert body.evaluate("(b) => getComputedStyle(b).backgroundColor") == "rgb(18, 24, 21)"
    page.screenshot(path=str(SHOTS / "night-report.png"))
    page.click("#night")
    page.wait_for_timeout(1500)
    assert not is_night() and body.evaluate("(b) => getComputedStyle(b).backgroundColor") != "rgb(18, 24, 21)"
    assert api(page, "/api/health")["night"] is False and not page.errors


def test_tapping_a_fault_says_what_to_check(page):
    faults_both(page)
    page.click("#fc-abs-body [data-key='01-05']")
    page.wait_for_selector("#sheet-body [data-report]")
    title, body = sheet(page)
    assert "01-05" in title and "ump" in title, title
    for part in ("What it means", "What to check, in order", "When it's been seen", "saved ABS report"):
        assert part in body, body
    looks_right(page, "sheet-abs-fault")
    page.click("#sheet-body [data-report]")                 # a date opens that check's report
    page.wait_for_timeout(1200)
    assert visible_panel(page) == "history" and not page.is_visible("#sheet")
    assert press_back(page) == "faults"
    page.click("#fc-abs-body [data-key='01-05']")
    page.keyboard.press("Escape")
    assert not page.is_visible("#sheet") and visible_panel(page) == "faults" and not page.errors


def test_every_fault_name_has_checks(page, launcher, d2_copy):
    """Every name the two decoders can give says what it means and has something to check."""
    bits = json.loads((d2_copy("serial-wabco") / "src/d2diag/td5/faultmap.json").read_text())["bits"]
    names = {"abs": sorted(set(launcher.WABCO_FAULTS.values())),
             "engine": sorted({launcher._FAULT_STATUS.sub("", n) for n in bits.values()})}
    assert len(names["abs"]) > 40 and len(names["engine"]) > 60, {k: len(v) for k, v in names.items()}
    bad = page.evaluate("""(names) => Object.entries(names).flatMap(([unit, list]) => list.filter((name) => {
        const h = faultHelp(unit, name);
        return !h || !(h.means || "").length || !(h.checks || []).length;
    }).map((name) => `${unit}: ${name}`))""", names)
    assert not bad, bad


MORE = [("#open-quick", "quick"), ("#open-outputs", "outputs"), ("#open-bleed", "bleed"), ("#open-brake", "brake"),
        ("#open-abs", "abs"), ("#open-ecu", "ecu"), ("#open-faults", "faults"), ("#update", "updates"),
        ("#open-road", "road")]


@pytest.mark.parametrize("tap,name", MORE, ids=[m[1] for m in MORE])
def test_more_explains_the_screen(page, tap, name):
    go_home(page)
    page.click(tap)
    page.wait_for_timeout(600)
    page.click(f"[data-more='{name}']")
    title, body = sheet(page)
    assert title and len(body) > 40, (title, body)
    looks_right(page, f"more-{name}")
    page.click("#sheet-close")
    assert not page.is_visible("#sheet")


def test_a_road_test_is_one_page(page):
    road_running(page)
    assert "You can use any screen" in page.inner_text("#rt-state")
    assert page.locator("#rt-steps .step.done").count() == 1            # warm: the idle needs 30 s
    go_home(page)
    assert "Road test" in page.inner_text("#chip-rec") and page.inner_text("#lamp-road") == "Running"
    assert page.inner_text("#running") == "Road test running" and not page.is_visible("#stop")
    looks_right(page, "home-road-test")
    faults_start(page)
    page.click("[data-fc='engine-read']")                               # the cable is taken
    page.wait_for_selector("#msg-title:visible")
    assert "road test is running" in page.inner_text("#msg-text")
    assert all("409" in e for e in page.errors), page.errors            # that refusal, and nothing else
    page.errors.clear()
    page.click("#chip-rec")
    page.wait_for_timeout(1200)
    assert visible_panel(page) == "road" and page.inner_text("#rt-go") == "Stop"
    page.click("#rt-go")
    page.wait_for_timeout(1500)
    assert "Reading the engine's fault codes" in page.inner_text("#rt-state") and page.is_disabled("#rt-go")
    looks_right(page, "road-reading")
    page.wait_for_selector("#history:not([hidden])", timeout=90000)     # it opens by itself
    page.wait_for_timeout(1500)
    report = page.frame_locator("#hist-frame").locator("body").inner_text()
    assert report.index("Road test\n") < report.index("fault codes read")
    for words in ("Road test report", "Highest boost", "Hottest coolant", "Injector balance", "Cylinder 3 outside",
                  "Engine ECU, fault codes read"):
        assert words in report, report
    assert "Road test: " in page.inner_text("#hist-list .hist-item[aria-current='true']")
    assert press_back(page) == "road"                                   # and doesn't open again by itself
    page.wait_for_timeout(2500)
    assert visible_panel(page) == "road" and "Last one: " in page.inner_text("#rt-state")
    assert page.inner_text("#rt-go") == "Start a new one"
    page.click("#rt-report")
    page.wait_for_timeout(800)
    assert visible_panel(page) == "history" and not page.errors


def test_a_hot_engine_warns_on_any_screen(page):
    gaugevals(coolant=88)
    gauges_driving(page)
    wait_api(page, "/api/gauges", lambda g: g["status"] == "connected" and g["values"].get("coolant") == 88)
    go_home(page)
    assert not page.is_visible("#alert")
    gaugevals(coolant=107)
    page.wait_for_selector("#alert:not([hidden])", timeout=12000)
    assert "Getting hot: 107 °C" in page.inner_text("#alert")
    looks_right(page, "alert-hot")
    page.click("#alert-hide")
    page.wait_for_timeout(3500)                                         # past a health poll
    assert not page.is_visible("#alert")
    gaugevals(coolant=112)
    page.wait_for_selector("#alert.stop:not([hidden])", timeout=12000)  # worse: it's back
    assert "Too hot: 112 °C" in page.inner_text("#alert") and "Stop as soon as it's safe." in page.inner_text("#alert")
    looks_right(page, "alert-too-hot")
    page.click("#alert-text")
    title, body = sheet(page)
    assert title == "Too hot: 112 °C" and "coolant cap" in body and "oil pressure" in body
    looks_right(page, "alert-sheet")
    page.click("#sheet-close")
    page.click("#alert-gauges")
    page.wait_for_timeout(1500)
    assert visible_panel(page) == "gauges" and page.is_visible("#alert")
    looks_right(page, "alert-gauges")
    gaugevals(coolant=88)
    page.wait_for_selector("#alert", state="hidden", timeout=12000)
    gaugevals()
    for w in ({"id": "charging", "level": "warn", "value": 12.43}, {"id": "lost", "level": "warn", "value": None}):
        page.evaluate("(w) => { stopPolling(); renderAlerts([w]); }", w)
        looks_right(page, f"alert-{w['id']}")
        page.evaluate("(w) => { renderAlerts([w]); document.querySelector('#alert-text').click(); }", w)
        assert len(sheet(page)[1]) > 100
        looks_right(page, f"alert-{w['id']}-sheet")
        page.click("#sheet-close")
    page.evaluate("renderAlerts([])")
    assert not page.is_visible("#alert") and not page.errors


def test_home_remembers_after_a_restart(page):
    faults_both(page)
    go_home(page)
    lamps = "els => Object.fromEntries(els.map((e) => [e.id, e.innerText.replace(/\\s+/g, ' ')]))"
    before = page.eval_on_selector_all("#chooser .lamp[id]", lamps)
    HOME["restart"]()
    page.wait_for_timeout(500)
    page.errors.clear()                     # the page's own calls while it was down
    page.goto(BASE + "/")
    page.wait_for_timeout(1500)
    after = page.eval_on_selector_all("#chooser .lamp[id]", lamps)
    looks_right(page, "home-after-restart")
    for lamp in ("lamp-faults", "lamp-abs", "lamp-outputs", "lamp-pump", "lamp-bleed"):
        assert before[lamp] not in ("Not run", "Not read"), before
        word = before[lamp].split(" ")[0]
        assert after[lamp].startswith(word) and ":" in after[lamp], (lamp, before[lamp], after[lamp])
        assert "was" in page.get_attribute(f"#{lamp}", "class").split(), lamp
    faults_start(page)
    page.wait_for_timeout(800)
    for unit in ("engine", "abs"):
        text = page.inner_text(f"#fc-{unit}-body")
        assert text.startswith("From ") and "Press Read to see what's there now." in text, text
    looks_right(page, "faults-after-restart")
    page.click("#fc-abs-body [data-key='01-05']")          # still says what to check
    assert "01-05" in sheet(page)[0]
    page.keyboard.press("Escape")
    abs_start(page)
    page.wait_for_timeout(600)
    looks_right(page, "abs-after-restart")
    quick_start(page)
    page.wait_for_timeout(600)
    assert "From the last check." in page.inner_text("#qc-list")
    assert page.locator("#qc-list .lamp.was small").count() == 4       # each one dated
    looks_right(page, "quick-after-restart")
    assert not page.errors
