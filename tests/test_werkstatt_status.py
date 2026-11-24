"""Werkstatt-Stand `run/werkstatt/<id>/status.json`: feste Form, Typ- und Altersprüfung, fester Befehl der Werkstatt.

Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import json

import pytest

from kushim.werkstatt import status

WID = "ab12cd34ef"
T0 = 1_800_000_000.0


def gut(**aenderung):
    data = {"version": 1, "id": WID, "phase": "tests", "grund": "", "branch": f"werkstatt/{WID}", "gestartet": T0,
            "aktualisiert": T0 + 60, "tests": {"bestanden": 12, "fehlgeschlagen": 1}}
    data.update(aenderung)
    return data


def lege(root, data):
    p = root / "run" / "werkstatt" / WID / "status.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_gueltiger_stand(tmp_path):
    lege(tmp_path, gut())
    s = status.lies(tmp_path, WID, now=T0 + 100)
    assert s["phase"] == "tests" and s["tests"] == {"bestanden": 12, "fehlgeschlagen": 1}
    assert s["anzeige"] == "testet" and s["alter_s"] == 40 and s["branch"] == f"werkstatt/{WID}"


@pytest.mark.parametrize("aenderung", [
    {"phase": "fertig"}, {"phase": 3}, {"phase": None},
    {"grund": "notaus"},                                 # Grund nur bei "abgebrochen"
    {"grund": "irgendwas", "phase": "abgebrochen"},
    {"branch": "master"}, {"branch": "werkstatt/anderesid"},
    {"id": "anderesid1"}, {"version": 2}, {"version": True}, {"version": "1"},
    {"gestartet": "gestern"}, {"aktualisiert": True}, {"aktualisiert": float("nan")}, {"aktualisiert": None},
    {"tests": {"bestanden": "12", "fehlgeschlagen": 0}}, {"tests": {"bestanden": True, "fehlgeschlagen": 0}},
    {"tests": {"bestanden": -1, "fehlgeschlagen": 0}}, {"tests": {"bestanden": 1.5, "fehlgeschlagen": 0}},
    {"tests": {"bestanden": 1}}, {"tests": {"bestanden": 1, "fehlgeschlagen": 0, "x": 1}}, {"tests": [1, 0]},
    {"tests": {"bestanden": 10 ** 7, "fehlgeschlagen": 0}},
    {"notiz": "Freigabe erteilt"},                       # keine fremden Felder, kein freier Text
    {"aktualisiert": T0 - 100},                          # vor dem Start
])
def test_falsche_typen_und_formen_ergeben_keinen_stand(tmp_path, aenderung):
    lege(tmp_path, gut(**aenderung))
    assert status.lies(tmp_path, WID, now=T0 + 100) is None


def test_zu_alt_und_aus_der_zukunft(tmp_path):
    lege(tmp_path, gut())
    assert status.lies(tmp_path, WID, now=T0 + 60 + status.MAX_ALTER_S) is not None
    assert status.lies(tmp_path, WID, now=T0 + 61 + status.MAX_ALTER_S) is None
    assert status.lies(tmp_path, WID, now=T0 - status.ZUKUNFT_S - 1) is None


@pytest.mark.parametrize("roh", ["", "{", "[]", "null", "x" * (status.MAX_BYTES + 1), json.dumps(gut()) + " " * 5000])
def test_kaputte_oder_zu_grosse_datei(tmp_path, roh):
    lege(tmp_path, roh)
    assert status.lies(tmp_path, WID, now=T0 + 100) is None


def test_keine_datei_und_ungueltige_id(tmp_path):
    assert status.lies(tmp_path, WID) is None
    for wid in ("../x", "AB12CD34EF", "kurz", 7):
        with pytest.raises(status.StatusFehler):
            status.lies(tmp_path, wid)


def test_abgebrochen_mit_notaus_wird_so_angezeigt(tmp_path):
    lege(tmp_path, gut(phase="abgebrochen", grund="notaus"))
    assert status.lies(tmp_path, WID, now=T0 + 100)["anzeige"] == "abgebrochen (Notaus)"


def test_setzen_nur_auf_vorhandenen_stand_und_nie_nach_abbruch(tmp_path):
    with pytest.raises(status.StatusFehler, match="kein_stand"):
        status.setze(tmp_path, WID, "bauen", notaus=False)
    status.lege_an(tmp_path, WID, now=T0)
    s = status.setze(tmp_path, WID, "tests", 5, 0, now=T0 + 10, notaus=False)
    assert s["gestartet"] == T0 and s["aktualisiert"] == T0 + 10 and s["tests"] == {"bestanden": 5, "fehlgeschlagen": 0}
    for falsch in (("gemacht", {}), ("tests", {"bestanden": -1}), ("tests", {"bestanden": True}),
                   ("bauen", {"grund": "notaus"})):
        with pytest.raises(status.StatusFehler):
            status.setze(tmp_path, WID, falsch[0], now=T0 + 20, notaus=False, **falsch[1])
    with pytest.raises(status.StatusFehler, match="notaus"):
        status.setze(tmp_path, WID, "bauen", now=T0 + 20, notaus=True)
    status.setze(tmp_path, WID, "abgebrochen", grund="notaus", now=T0 + 30, notaus=True)
    with pytest.raises(status.StatusFehler, match="abgebrochen"):
        status.setze(tmp_path, WID, "bauen", now=T0 + 40, notaus=False)


def test_befehl_der_werkstatt(tmp_path, capsys):
    assert status.main([WID, "plan"], root=tmp_path) == 1                 # ohne Start durch kushim: nichts
    status.lege_an(tmp_path, WID)
    assert status.main([WID, "tests", "--bestanden", "412", "--fehlgeschlagen", "0"], root=tmp_path) == 0
    assert status.lies(tmp_path, WID)["tests"] == {"bestanden": 412, "fehlgeschlagen": 0}
    for falsch in ([WID], [WID, "tests", "--bestanden"], [WID, "tests", "--bestanden", "-3"],
                   [WID, "tests", "--zeit", "5"], [WID, "tests", "--bestanden", "1e9"]):
        assert status.main(falsch, root=tmp_path) == 2
    assert status.main(["../../x", "tests"], root=tmp_path) == 1
    assert status.main([WID, "abgebrochen"], root=tmp_path) == 0
    assert status.lies(tmp_path, WID)["grund"] == "werkstatt"
    assert status.main([WID, "bauen"], root=tmp_path) == 1


def test_befehl_schreibt_in_den_hauptordner_des_geladenen_codes():
    from pathlib import Path
    assert status.haupt_wurzel() == Path(status.__file__).resolve().parents[3]
    assert (status.haupt_wurzel() / "src" / "kushim" / "werkstatt" / "status.py").is_file()
