"""Stand einer Werkstatt für die Anzeige: `run/werkstatt/<id>/status.json` (nur Anzeige, steuert nichts).

Feste Form (nichts anderes, keine freien Texte):
    {"version": 1, "id": "<id>", "phase": <PHASEN>, "grund": <GRUENDE>, "branch": "werkstatt/<id>",
     "gestartet": <Unix-Sekunden>, "aktualisiert": <Unix-Sekunden>, "tests": {"bestanden": n, "fehlgeschlagen": n}}

Schreiber:
- `launch.start` legt die Datei an (phase "plan"), `launch` setzt beim Notaus oder Abbrechen "abgebrochen" mit Grund.
- Die Werkstatt meldet ihre Phase NUR über den festen Befehl (aus dem Hauptordner geladen, siehe Skill kushim-werkstatt):
  `<root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N]
  [--fehlgeschlagen N]` (= `main`). Zeiten setzt immer dieser Code, nie die Werkstatt. Ohne vorhandene, gültige Datei (also
  ohne Start durch kushim) oder nach "abgebrochen" schreibt er nichts. Über `main` nur vorwärts (PHASEN-Reihenfolge, dieselbe
  Phase für neue Testzahlen); "gemergt" nur, wenn kushim den Merge selbst prüft (`merge_geprueft`: der Hook hat vor dem Merge
  die Schutzprüfung bestanden und die Stände gemerkt, die Spitze von werkstatt/<id> ist jetzt in master, und die Schutzprüfung
  `<alter master>..master` ist OK).
Leser (`lies`): vertraut der Datei nicht (wie `voice/statefile`): falsche Typen, fremde Felder, unbekannte Phase, fremder
Branch, Zeiten in der Zukunft oder älter als MAX_ALTER_S ergeben None ("kein Stand").
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

PHASEN = ("plan", "bauen", "tests", "testmanager", "sicherheit", "vorschau", "bereit", "gemergt", "abgebrochen", "fehler")
ENDPHASEN = ("gemergt", "abgebrochen", "fehler")
GRUENDE = ("", "notaus", "nutzer", "fenster", "werkstatt")        # nur bei "abgebrochen"; "" sonst
ANZEIGE = {"plan": "plant", "bauen": "baut", "tests": "testet", "testmanager": "Test-Manager prüft",
           "sicherheit": "Sicherheitsprüfung", "vorschau": "Vorschau", "bereit": "bereit zum Merge", "gemergt": "gemergt",
           "abgebrochen": "abgebrochen", "fehler": "Fehler"}
GRUND_ANZEIGE = {"notaus": "Notaus", "nutzer": "vom Nutzer", "fenster": "Fenster geschlossen", "werkstatt": "von der Werkstatt"}
FELDER = frozenset({"version", "id", "phase", "grund", "branch", "gestartet", "aktualisiert", "tests"})
TEST_FELDER = frozenset({"bestanden", "fehlgeschlagen"})
VERSION = 1
DIR = Path("run") / "werkstatt"
DATEI = "status.json"
MAX_BYTES = 4096
MAX_ALTER_S = 24 * 3600            # älter: kein Stand mehr (eine Werkstatt dauert Stunden, nicht Tage)
ZUKUNFT_S = 60                     # Uhren dürfen leicht abweichen, mehr nicht
MAX_TESTS = 10 ** 6
ID = re.compile(r"[a-z0-9]{8,16}")
NOTAUS_MARKE = Path("run") / "KILL"          # wie safety/killswitch.MARKER; nur Standardbibliothek (Nachprüfung H1)


def _geschwister(name: str) -> Any:
    """Ein Modul aus src/kushim/werkstatt/ (im Paket oder, als Skript per Pfad geladen, als Nachbardatei)."""
    import importlib
    return importlib.import_module(f"{__package__}.{name}" if __package__ else name)


class StatusFehler(ValueError):
    """Fester Code, nie Text aus einer Datei."""


def pruefe_id(wid: object) -> str:
    if not isinstance(wid, str) or not ID.fullmatch(wid):
        raise StatusFehler("bad_id")
    return wid


def ordner(root: Path, wid: str) -> Path:
    """`run/werkstatt/<id>` unter `root` (id geprüft, bleibt unter run/werkstatt)."""
    pruefe_id(wid)
    basis = (Path(root) / DIR).resolve()
    pfad = (basis / wid).resolve()
    if pfad.parent != basis:
        raise StatusFehler("bad_id")
    return pfad


def pfad(root: Path, wid: str) -> Path:
    return ordner(root, wid) / DATEI


def _zahl(v: object) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _anzahl(v: object) -> bool:
    return not isinstance(v, bool) and isinstance(v, int) and 0 <= v <= MAX_TESTS


def _gueltig(data: Any, wid: str, now: float) -> bool:
    if not isinstance(data, dict) or set(data) != FELDER:
        return False
    tests = data["tests"]
    if not (type(data["version"]) is int and data["version"] == VERSION and data["id"] == wid
            and isinstance(data["phase"], str) and data["phase"] in PHASEN
            and isinstance(data["grund"], str) and data["grund"] in GRUENDE
            and (data["grund"] == "" or data["phase"] == "abgebrochen")
            and data["branch"] == f"werkstatt/{wid}"
            and _zahl(data["gestartet"]) and _zahl(data["aktualisiert"])
            and isinstance(tests, dict) and set(tests) == TEST_FELDER and all(_anzahl(tests[k]) for k in TEST_FELDER)):
        return False
    if data["gestartet"] < 0 or data["aktualisiert"] < 0 or data["aktualisiert"] + 1 < data["gestartet"]:
        return False
    if data["aktualisiert"] > now + ZUKUNFT_S or data["gestartet"] > now + ZUKUNFT_S:
        return False
    return now - data["aktualisiert"] <= MAX_ALTER_S


def _roh(root: Path, wid: str, now: float) -> dict[str, Any] | None:
    try:
        with open(pfad(root, wid), "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, StatusFehler):
        return None
    return data if _gueltig(data, wid, now) else None


def lies(root: Path, wid: str, now: float | None = None) -> dict[str, Any] | None:
    """Der Stand zur Anzeige oder None (keine, kaputte, fremde oder zu alte Datei). Ungültige id: StatusFehler."""
    pruefe_id(wid)
    now = time.time() if now is None else now
    data = _roh(root, wid, now)
    if data is None:
        return None
    text = ANZEIGE[data["phase"]]
    if data["grund"]:
        text += f" ({GRUND_ANZEIGE[data['grund']]})"
    return {**data, "tests": dict(data["tests"]), "anzeige": text, "alter_s": max(0.0, now - data["aktualisiert"])}


def _schreibe(root: Path, wid: str, data: dict[str, Any]) -> None:
    ziel = pfad(root, wid)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(DATEI + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, ziel)


def lege_an(root: Path, wid: str, now: float | None = None) -> dict[str, Any]:
    """Neuer Stand beim Start (nur `launch.start`): phase "plan", Zähler 0."""
    now = time.time() if now is None else now
    data = {"version": VERSION, "id": pruefe_id(wid), "phase": "plan", "grund": "", "branch": f"werkstatt/{wid}",
            "gestartet": now, "aktualisiert": now, "tests": {"bestanden": 0, "fehlgeschlagen": 0}}
    _schreibe(root, wid, data)
    return data


def setze(root: Path, wid: str, phase: str, bestanden: int | None = None, fehlgeschlagen: int | None = None,
          grund: str = "", now: float | None = None, notaus: bool | None = None) -> dict[str, Any]:
    """Neue Phase (und Testzahlen) in einen vorhandenen, gültigen Stand schreiben. "abgebrochen" bleibt für immer
    (kein Neustart über die Anzeige). Bei aktivem Notaus nur noch "abgebrochen". StatusFehler mit festem Code sonst."""
    pruefe_id(wid)
    now = time.time() if now is None else now
    if not isinstance(phase, str) or phase not in PHASEN:
        raise StatusFehler("bad_phase")
    if not isinstance(grund, str) or grund not in GRUENDE or (grund and phase != "abgebrochen"):
        raise StatusFehler("bad_grund")
    for n in (bestanden, fehlgeschlagen):
        if n is not None and not _anzahl(n):
            raise StatusFehler("bad_tests")
    if notaus is None:
        notaus = (Path(root) / NOTAUS_MARKE).exists()
    if notaus and phase != "abgebrochen":
        raise StatusFehler("notaus")
    alt = _roh(root, wid, now)
    if alt is None:
        raise StatusFehler("kein_stand")
    if alt["phase"] == "abgebrochen":
        raise StatusFehler("abgebrochen")
    tests = dict(alt["tests"])
    if bestanden is not None:
        tests["bestanden"] = bestanden
    if fehlgeschlagen is not None:
        tests["fehlgeschlagen"] = fehlgeschlagen
    data = {**alt, "phase": phase, "grund": grund, "aktualisiert": max(now, alt["gestartet"]), "tests": tests}
    _schreibe(root, wid, data)
    return data


def haupt_wurzel() -> Path:
    """Der Ordner, aus dem dieser Code geladen ist (src/kushim/werkstatt/status.py -> drei Ebenen höher). Die Werkstatt ruft
    den Befehl mit PYTHONPATH auf den Hauptordner auf, damit der Stand dort landet und nicht im Worktree."""
    return Path(__file__).resolve().parents[3]


HILFE = ("Aufruf: python -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N] [--fehlgeschlagen N]\n"
         "phase: " + ", ".join(PHASEN))
MERGE_DATEI = "merge.json"
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def lies_merge(root: Path, wid: str) -> dict[str, Any] | None:
    """`run/werkstatt/<id>/merge.json` vom Hook (Stände vor dem Merge) in fester Form, sonst None."""
    try:
        with open(ordner(root, wid) / MERGE_DATEI, "rb") as f:
            raw = f.read(1025)
        if len(raw) > 1024:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, StatusFehler):
        return None
    if not isinstance(data, dict) or set(data) != {"version", "alter_master", "branch"}:
        return None
    if type(data["version"]) is not int or data["version"] != 1:
        return None
    if not all(isinstance(data[k], str) and _SHA.fullmatch(data[k]) for k in ("alter_master", "branch")):
        return None
    return data


def merge_geprueft(root: Path, wid: str) -> bool:
    """Prüft selbst (nur lesend), ob werkstatt/<id> wirklich nach master gemergt ist und der neue master-Stand die
    Schutzprüfung besteht. Nie aus Angaben der Werkstatt, nur aus git und der merge.json des Hooks."""
    daten = lies_merge(root, wid)
    if daten is None:
        return False
    schutz = _geschwister("schutz")
    programm = schutz._git_programm()
    if programm is None:
        return False
    repo = Path(root).resolve()
    try:
        master = schutz._commit(programm, repo, "master")
        spitze = schutz._commit(programm, repo, f"werkstatt/{wid}")
        if master is None or spitze != daten["branch"] or master == daten["alter_master"]:
            return False
        for vorfahr in (daten["branch"], daten["alter_master"]):
            code, _ = schutz._git(programm, repo, ["merge-base", "--is-ancestor", vorfahr, master], codes=(0, 1))
            if code != 0:
                return False
    except (OSError, RuntimeError, ValueError):
        return False
    return schutz.pruefe_commits(repo, daten["alter_master"], master).ok


def main(argv: list[str], root: Path | None = None, merge_pruefung: Any = None) -> int:
    """Kommandozeile der Werkstatt: setzt die Phase, nur vorwärts; "gemergt" nur nach `merge_geprueft`. Rückgabe 0 ok,
    1 abgelehnt (fester Code), 2 falscher Aufruf."""
    args = list(argv)
    if len(args) < 2:
        print(HILFE)
        return 2
    wid, phase, rest = args[0], args[1], args[2:]
    zahlen: dict[str, int] = {}
    while rest:
        if len(rest) < 2 or rest[0] not in ("--bestanden", "--fehlgeschlagen") or not re.fullmatch(r"\d{1,7}", rest[1]):
            print(HILFE)
            return 2
        zahlen[rest[0][2:]] = int(rest[1])
        rest = rest[2:]
    grund = "werkstatt" if phase == "abgebrochen" else ""
    ziel = haupt_wurzel() if root is None else root
    try:
        pruefe_id(wid)
        if phase not in PHASEN:
            raise StatusFehler("bad_phase")
        alt = lies(ziel, wid)
        if alt is not None and PHASEN.index(phase) < PHASEN.index(alt["phase"]):
            raise StatusFehler("rueckwaerts")         # nur vorwärts; dieselbe Phase für neue Testzahlen
        if phase == "gemergt" and not (merge_pruefung or merge_geprueft)(ziel, wid):
            raise StatusFehler("merge_nicht_geprueft")
        setze(ziel, wid, phase, zahlen.get("bestanden"), zahlen.get("fehlgeschlagen"), grund=grund)
    except StatusFehler as e:
        print(f"nicht gesetzt: {e}")
        return 1
    print(f"Stand: {phase}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
