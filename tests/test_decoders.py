"""Decoders, checked against what the reference Defender actually answered (CLAUDE.md, reference/defender-1999)."""
import json
from pathlib import Path

import pytest

H = bytes.fromhex
REFERENCE = Path(__file__).resolve().parent.parent / "reference" / "defender-1999"


# --- decode_wabco -------------------------------------------------------------------------

def test_wabco_current_faults_on_the_reference_defender(launcher):
    # 21 47 on 12 Dec: current 01-05, pump failure, pump sticking
    assert launcher.decode_wabco("10" + "00" * 15) == [
        {"code": "01-05", "text": "pump failure - pump sticking", "kind": "pump"}]


def test_wabco_stored_faults_on_the_reference_defender(launcher):
    # 21 11 on 12 Dec: stored 01-05 and 01-07, shuttle valve switch long-term failure
    assert launcher.decode_wabco("50" + "00" * 15) == [
        {"code": "01-05", "text": "pump failure - pump sticking", "kind": "pump"},
        {"code": "01-07", "text": "shuttle valve switch - long-term failure", "kind": "shuttle"}]


@pytest.mark.parametrize("raw,code,text", [
    ("00 02" + " 00" * 14, "02-02", "engine PWM signal bad (from the engine ECU)"),
    ("00" * 10 + "10" + "00" * 5, "11-05", "shuttle valve switch - electrical failure"),
    ("00 00 00 10" + " 00" * 12, "04-05", "front right wheel sensor - output low"),
    ("00 00 01" + " 00" * 13, "03-01", "front right inlet valve - open circuit"),
])
def test_wabco_codes_defender_owners_post(launcher, raw, code, text):
    assert [(f["code"], f["text"]) for f in launcher.decode_wabco(H(raw).hex())] == [(code, text)]


def test_wabco_unknown_bit_is_named_not_dropped(launcher):
    assert launcher.decode_wabco("00" * 11 + "01" + "00" * 4) == [
        {"code": "12-01", "text": "not in the list (byte 11, bit 0)", "kind": ""}]


def test_wabco_reads_only_the_16_byte_block(launcher):
    assert launcher.decode_wabco("00" * 16 + "ffff") == []


# --- engine fault numbers -----------------------------------------------------------------

@pytest.mark.parametrize("byte,bit,num", [
    (27, 6, "28-07"),      # owners post 28-7 for the topside switch
    (3, 0, "04-01"),       # and 04-01 for the inlet air temperature
    (9, 1, "10-02"), (11, 1, "12-02"), (13, 1, "14-02"),      # fuel pump drive open load
    (0, 0, "01-01"), (34, 7, "35-08"),
])
def test_engine_fault_numbers(launcher, byte, bit, num):
    assert launcher.fault_number(byte, bit) == num


def test_engine_faults_keep_their_own_number(launcher):
    b = launcher.group_engine_faults(
        ["fuel pump drive open load (Logged)", "fuel pump drive open load (Current)", "byte15.bit6"], "", [[9, 1], [13, 1]])
    assert b["stored"] == [{"text": "fuel pump drive open load", "kind": "fuelpump", "num": "10-02"}]
    assert b["current"] == [{"text": "fuel pump drive open load", "kind": "fuelpump", "num": "14-02"}]
    assert b["unnamed"] == [{"text": "byte 15, bit 6", "num": "16-07"}]
    assert not any("code" in f for k in b for f in b[k])       # What's changed goes by the name


def test_engine_faults_without_places_have_no_number(launcher):
    b = launcher.group_engine_faults(["air conditioning fan drive open load (Current)"], "", None)
    assert b["current"] == [{"text": "air conditioning fan drive open load", "kind": "aircon"}]


# --- wheel speeds and sensor volts (21 43, 21 50) -------------------------------------------

@pytest.mark.parametrize("speeds,still", [
    ("7c 00 7c 00 7c 00 7c 00", True),       # the reference Defender and a Discovery 2
    ("82 00 7c 00 82 00 82 00", True),       # the four patterns a second Defender gave at a stop
    ("7c 00 7c 00 82 00 82 00", True),
    ("82 00 82 00 7c 00 7c 00", True),
    ("82 00 82 00 82 00 82 00", True),
    ("83 00 82 00 82 00 82 00", False),      # that Defender's wheel, turned slowly by hand
    ("7c 00 7c 00 7c 00 85 00", False),
    ("7c 01 7c 00 7c 00 7c 00", False),      # the high byte counts too
    ("00 00 7c 00 7c 00 7c 00", False),      # no reading isn't proof of standing still
    ("7d 00 7c 00 7c 00 7c 00", False),
    ("7c 00 7c 00 7c 00", False),            # a short answer
    ("7c 00 7c 00 7c 00 7c 00 7c 00", False),
    ("", False),
    (None, False),
])
def test_wheels_still_gate(launcher, speeds, still):
    """The check in front of the pump run and the bleeds, as the helpers run it."""
    ns = {}
    exec(launcher.WHEELS_STILL, ns)
    assert ns["wheels_still"](speeds) is still
    if speeds and len(H(speeds)) == 8:       # the live view has to agree with it
        tools = launcher.AbsTools()
        tools._take_frame({"t": 0, "43": speeds})
        live = tools._live_locked()
        assert live["still"] is still
        assert bool(tools.turned) is not still


def test_volts_and_speeds_use_their_own_wheel_order(launcher):
    tools = launcher.AbsTools()
    # one byte of volts and one wheel's speed out of line at a time, so a swap can't hide
    volts = ["front right", "rear left", "front left", "rear right"]     # unplug test, Discovery 2
    speeds = ["front right", "front left", "rear right", "rear left"]    # front pair, then rear pair
    for i in range(4):
        b50, b43 = bytearray(H("72727272")), bytearray(H("7c007c007c007c00"))
        b50[i], b43[2 * i] = 0, 0xA5
        tools._take_frame({"t": i, "50": b50.hex(" "), "43": b43.hex(" ")})
        live = tools._live_locked()
        assert [s["wheel"] for s in live["sensors"] if not s["ok"]] == [volts[i]]
        assert [s["wheel"] for s in live["speeds"] if s["turning"]] == [speeds[i]]


# --- decode_ecu_info ------------------------------------------------------------------------

def reference_21_32():
    saved = json.loads((REFERENCE / "ecu-info.json").read_text())
    return H(saved["raw"]["21 32"])


def test_ecu_info_from_the_reference_defender(launcher):
    assert launcher.decode_ecu_info({"21 32": reference_21_32()}) == {
        "config_tune": "sttlp005", "fuel_tune": "sthle016", "homologation": "4143", "family": None}


def test_ecu_info_refused_vin_means_msb(launcher):
    info = launcher.decode_ecu_info({"21 32": reference_21_32(), "1A 87": b""})
    assert (info["family"], info["family_from"]) == ("MSB", "VIN answer")
    assert "vin" not in info


def test_ecu_info_long_vin_means_nnn(launcher):
    vin = b"SALLDHMF7XA" + H("12 34 56") + bytes(range(1, 26))
    info = launcher.decode_ecu_info({"21 32": reference_21_32(), "1A 87": vin})
    assert info["vin"] == "SALLDHMF7XA123456"
    assert (info["family"], info["family_from"]) == ("NNN", "VIN answer")


def test_ecu_info_part_number_wins(launcher):
    info = launcher.decode_ecu_info({"21 32": reference_21_32(), "1A 87": b"x" * 40,
                                     "1A 9A": b"NNN" + H("00 01 20")})
    assert info["part_number"] == "NNN000120"
    assert (info["family"], info["family_from"]) == ("NNN", "part number")


def test_ecu_info_short_answers_decode_nothing(launcher):
    assert launcher.decode_ecu_info({"21 32": b"sttlp005"}) == {"family": None}
    assert launcher.decode_ecu_info({}) == {"family": None}


# --- _pedal_tracks ----------------------------------------------------------------------------

@pytest.fixture
def feed(launcher):
    return launcher.GaugeFeed()   # a fresh one, so the dropped count starts at 0


def test_pedal_tracks_8_byte_answer_from_the_reference_defender(feed):
    # The reference 1999 Defender: 61 1B 02 66 11 42 00 00 13 9D, checksum F1 (raw-td5-20261210-171333.log)
    out = feed._pedal_tracks("12.345 <- 0A 61 1B 02 66 11 42 00 00 13 9D F1")
    assert out == {"pedal": 0.614, "pedal2": 4.418, "pedal3": 0.0, "pedalSupply": 5.021}


def test_pedal_tracks_10_byte_answer(feed):
    # openhood's 1999 Defender: five words, the supply at offset 8
    data = [0x61, 0x1B] + [b for w in (300, 4700, 4680, 0, 5020) for b in (w >> 8, w & 255)]
    frame = [0x80 | len(data), 0xF1, 0x13] + data
    frame.append(sum(frame) & 255)
    out = feed._pedal_tracks("1.000 <- " + " ".join("%02X" % b for b in frame))
    assert out == {"pedal": 0.3, "pedal2": 4.7, "pedal3": 4.68, "pedalSupply": 5.02}


def test_pedal_tracks_ignores_other_lines(feed):
    assert feed._pedal_tracks("1.0 -> 82 13 F1 21 1B C2") == {}
    assert feed._pedal_tracks("1.0 <- 05 61 1B 02 66 CB") == {}       # too short to hold tracks


def test_pedal_tracks_drop_impossible_readings(feed):
    out = feed._pedal_tracks("1.0 <- 0A 61 1B 17 70 11 42 00 00 13 9D 00")   # track 1 at 6.0 V
    assert "pedal" not in out and out["pedal2"] == 4.418
    assert feed.dropped == 1


# --- _manifold and _fuelling: the other raw answers openhood reads ---------------------------
# Answers from the reference Defender, 10 Dec 2026 (reference/defender-1999/discovery2-diag-logs).

def test_manifold_with_the_key_on(feed):
    out = feed._raw_values("1.0 <- 0A 61 1C 26 9A 26 C5 00 2E 00 3B 9B")     # raw-td5-20261210-171333.log
    assert out == {"mapKpa": 98.82, "mafVolts": 0.059}                         # outside air pressure, engine off


def test_manifold_at_idle(feed):
    out = feed._raw_values("1.0 <- 0A 61 1C 26 42 26 6D 02 45 07 CE 9E")     # 829 rpm, 58.1 kg/h
    assert out == {"mapKpa": 97.94, "mafVolts": 1.998}


def test_fuelling_wastegate_at_idle(feed):
    out = feed._raw_values("1.0 <- 14 61 1D FE 0C 11 4E 18 53 05 4B 06 5F 0C 94 0B 45 05 4B 00 20 7B")
    assert out == {"wastegate": 12.5}                                          # 0x20 of 255


def test_no_egr_value_from_the_fuel_figure(feed):
    # Offsets 14 and 15 repeat the injected fuel (05 4B at offset 6), so byte 15 isn't the EGR valve
    out = feed._raw_values("1.0 <- 14 61 1D FE 0C 11 4E 18 53 05 4B 06 5F 0C 94 0B 45 05 4B 00 20 7B")
    assert set(out) == {"wastegate"}


def test_short_or_other_answers_give_nothing(feed):
    assert feed._raw_values("1.0 -> 82 13 F1 21 1C C3") == {}
    assert feed._raw_values("1.0 <- 06 61 1C 26 9A 26 00") == {}              # too short
    assert feed._raw_values("1.0 <- 0A 61 1D FE 0C 11 4E 18 53 05 00") == {}   # too short for offset 17
    assert feed._raw_values("1.0 <- 0A 61 09 03 3D 00") == {}


def test_impossible_manifold_readings_are_dropped(feed):
    out = feed._raw_values("1.0 <- 0A 61 1C B0 04 26 6D 02 45 07 CE 00")      # 450 kPa: a glitch
    assert "mapKpa" not in out and out["mafVolts"] == 1.998
    assert feed.dropped == 1


def test_recordings_have_the_new_columns_at_the_end(launcher):
    assert launcher.RECORD_KEYS[-3:] == ["mapKpa", "mafVolts", "wastegate"]
    assert all(k in launcher.PLAUSIBLE for k in launcher.RECORD_KEYS)


def test_gauge_values_glitches_are_dropped_and_counted(feed):
    assert feed._clean({"coolant": 429.0, "rpm": 780, "brake": True, "battery": 13.9}) == {
        "rpm": 780, "battery": 13.9}
    assert feed.dropped == 1      # the 429 °C coolant; a bool isn't a reading, so it isn't counted


# --- brake_verdict ------------------------------------------------------------------------------

def reading(raw):
    db1, db2 = H(raw)
    return {"db1": db1, "db2": db2, "raw": "61 1E " + raw, "main_pressed": not db2 & 0x80,
            "second_bit": db1 & 1, "via": "test"}


def verdict(launcher, released, hard, light, released2):
    r = dict(zip(launcher.BRAKE_STEPS, map(reading, (released, hard, light, released2))))
    return launcher.brake_verdict(r)


def test_brake_reference_defender_passes(launcher):
    # 12 Dec: 61 1E 03 C2 released, 03 42 pressed; the second contact sits at 1 (no cruise)
    v = verdict(launcher, "03 C2", "03 42", "03 42", "03 C2")
    assert v["status"] == "pass"
    assert any("isn't reported by this engine ECU" in r for r in v["reasons"])


def test_brake_discovery2_with_cruise_passes(launcher):
    assert verdict(launcher, "00 82", "01 02", "01 02", "00 82")["status"] == "pass"


def test_brake_stuck_on_fails(launcher):
    v = verdict(launcher, "03 42", "03 42", "03 42", "03 42")
    assert v["status"] == "fail"
    assert "pressed with your foot off" in v["reasons"][0]


def test_brake_never_pressed_fails(launcher):
    v = verdict(launcher, "03 C2", "03 C2", "03 C2", "03 C2")
    assert v["status"] == "fail"
    assert any("didn't see the pedal being pressed" in r for r in v["reasons"])


def test_brake_second_contact_sticking_fails(launcher):
    assert verdict(launcher, "00 82", "01 02", "01 02", "01 82")["status"] == "fail"


def test_brake_light_touch_only_one_contact_is_a_check(launcher):
    assert verdict(launcher, "00 82", "01 02", "00 02", "00 82")["status"] == "check"


def test_brake_no_verdict_until_all_four(launcher):
    r = {"released": reading("03 C2"), "hard": reading("03 42")}
    assert launcher.brake_verdict(r) is None
