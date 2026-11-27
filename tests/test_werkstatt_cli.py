"""Werkstatt in CLI und API: `kushim werkstatt status|abbrechen|rueckgaengig`, `werkstatt.status`/`werkstatt.abbrechen`, der
Schutz-Befehl `python -m kushim.werkstatt.schutz` und der Revert nur nach „ja“ im Terminal. Alles mit Fakes.

Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import json
import subprocess
from argparse import Namespace
from pathlib import Path

import pytest

from kushim import cli
from kushim.api.protocol import ApiCore
from kushim.werkstatt import launch, lauf_api, rueckgaengig, schutz, status

WID = "ab12cd34ef"
TOKEN = "t" * 40
GIT = "git"
MERGE = "a" * 40
SPITZE = "b" * 40


# --- CLI ------------------------------------------------------------------------------------------------------------

def test_hilfe_nennt_die_werkstatt():
    assert "kushim werkstatt status <id>" in cli.HELP and "kushim werkstatt rueckgaengig <id>" in cli.HELP


def test_cli_status(tmp_path, capsys):
    args = Namespace(cmd="werkstatt", sub="status", id=WID)
    assert cli._werkstatt(args, tmp_path) == 1
    status.lege_an(tmp_path, WID)
    status.setze(tmp_path, WID, "tests", 7, 1, notaus=False)
    assert cli._werkstatt(args, tmp_path) == 0
    out = capsys.readouterr().out
    assert "testet" in out and "7 bestanden / 1 fehlgeschlagen" in out and f"werkstatt/{WID}" in out
    assert cli._werkstatt(Namespace(cmd="werkstatt", sub="status", id="../x"), tmp_path) == 2


def test_cli_abbrechen(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(launch, "abbrechen", lambda root, wid: seen.append((root, wid)) or True)
    assert cli._werkstatt(Namespace(cmd="werkstatt", sub="abbrechen", id=WID), tmp_path) == 0
    assert seen == [(tmp_path, WID)]
    monkeypatch.setattr(launch, "abbrechen", lambda root, wid: False)
    assert cli._werkstatt(Namespace(cmd="werkstatt", sub="abbrechen", id=WID), tmp_path) == 1


def test_cli_wird_ueber_main_erreicht(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_werkstatt", lambda args, root: seen.append((args.sub, args.id)) or 0)
    assert cli.main(["werkstatt", "status", WID]) == 0
    assert cli.main(["werkstatt", "rueckgaengig", WID]) == 0
    assert seen == [("status", WID), ("rueckgaengig", WID)]


class FakeGit:
    """Antwortet auf die git-Aufrufe von rueckgaengig.py; merkt sich alles."""

    def __init__(self, kopf="master", offen="", merges=None):
        self.kopf, self.offen, self.calls = kopf, offen, []
        self.merges = merges if merges is not None else f"{'c' * 40} {'d' * 40}\n{MERGE} {'e' * 40} {SPITZE}\n"

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        args = argv[argv.index("core.quotepath=false") + 1:]
        out, code = "", 0
        if args[0] == "symbolic-ref":
            out = self.kopf + "\n"
        elif args[0] == "status":
            out = self.offen
        elif args[0] == "rev-parse" and "--quiet" in args:
            out = SPITZE + "\n"
        elif args[0] == "rev-parse":
            out = "f" * 40 + "\n"
        elif args[0] == "log" and "--merges" in args:
            out = self.merges
        elif args[0] == "log":
            out = "Merge werkstatt/ab12cd34ef: Lorenz\n"
        elif args[0] == "revert":
            out = ""
        return subprocess.CompletedProcess(argv, code, stdout=out.encode(), stderr=b"")

    def befehle(self):
        return [c[0][c[0].index("core.quotepath=false") + 1:] for c in self.calls]


def test_rueckgaengig_nur_nach_ja(tmp_path):
    git = FakeGit()
    with pytest.raises(rueckgaengig.RevertFehler, match="nicht_bestaetigt"):
        rueckgaengig.rueckgaengig(tmp_path, WID, lambda frage: False, run=git, git=GIT, ausgabe=lambda s: None)
    assert not any(b[0] == "revert" for b in git.befehle())
    sha = rueckgaengig.rueckgaengig(tmp_path, WID, lambda frage: True, run=git, git=GIT, ausgabe=lambda s: None)
    assert sha == "f" * 40
    assert ["revert", "--no-edit", "-m", "1", MERGE] in git.befehle()
    for argv, kw in git.calls:
        assert isinstance(argv, list) and kw["shell"] is False and kw["timeout"]


@pytest.mark.parametrize("git, code", [
    (FakeGit(kopf="routine/x"), "nicht_master"),
    (FakeGit(offen=" M src/kushim/cli.py\n"), "nicht_sauber"),
    (FakeGit(merges=f"{MERGE} {'e' * 40} {'9' * 40}\n"), "kein_merge"),
])
def test_rueckgaengig_vorbedingungen(tmp_path, git, code):
    with pytest.raises(rueckgaengig.RevertFehler) as e:
        rueckgaengig.rueckgaengig(tmp_path, WID, lambda frage: True, run=git, git=GIT, ausgabe=lambda s: None)
    assert e.value.code == code
    assert not any(b[0] == "revert" for b in git.befehle())


def test_cli_rueckgaengig_fragt_im_terminal(tmp_path, monkeypatch, capsys):
    gefragt = []

    def fake(root, wid, bestaetige):
        gefragt.append(bestaetige("Wirklich? "))
        if not gefragt[-1]:
            raise rueckgaengig.RevertFehler("nicht_bestaetigt")
        return "f" * 40
    monkeypatch.setattr(rueckgaengig, "rueckgaengig", fake)
    args = Namespace(cmd="werkstatt", sub="rueckgaengig", id=WID)
    assert cli._werkstatt(args, tmp_path, eingabe=lambda t: "nein") == 1
    assert cli._werkstatt(args, tmp_path, eingabe=lambda t: "ja") == 0
    assert cli._werkstatt(args, tmp_path, eingabe=lambda t: (_ for _ in ()).throw(EOFError())) == 1
    assert gefragt == [False, True, False]
    assert "Nicht bestätigt" in capsys.readouterr().out


# --- API ------------------------------------------------------------------------------------------------------------

def rufe(core, **msg):
    return json.loads(core.handle(json.dumps({"token": TOKEN, **msg})))


def test_api_status_und_abbrechen(tmp_path):
    core = ApiCore(TOKEN)
    abgebrochen = []
    lauf_api.register_werkstatt_lauf(core, tmp_path, abbrechen=lambda r, w: abgebrochen.append(w) or True)
    assert rufe(core, type="werkstatt.status", id=WID) == {"ok": True, "vorhanden": False, "laeuft": False}
    status.lege_an(tmp_path, WID)
    antwort = rufe(core, type="werkstatt.status", id=WID)
    assert antwort["vorhanden"] is True and antwort["phase"] == "plan" and antwort["tests"] == {"bestanden": 0, "fehlgeschlagen": 0}
    assert rufe(core, type="werkstatt.status", id="../x") == {"ok": False, "error": "bad_id"}
    assert rufe(core, type="werkstatt.status") == {"ok": False, "error": "bad_request"}
    assert rufe(core, type="werkstatt.abbrechen", id=WID) == {"ok": False, "error": "confirm_required"}
    assert rufe(core, type="werkstatt.abbrechen", id=WID, confirm="true") == {"ok": False, "error": "confirm_required"}
    assert abgebrochen == []
    assert rufe(core, type="werkstatt.abbrechen", id=WID, confirm=True) == {"ok": True, "abgebrochen": True}
    assert abgebrochen == [WID]


def test_api_abbrechen_auch_bei_notaus(tmp_path):
    from kushim.safety import killswitch
    killswitch.trigger(tmp_path)
    core = ApiCore(TOKEN)
    lauf_api.register_werkstatt_lauf(core, tmp_path, abbrechen=lambda r, w: True)
    assert rufe(core, type="werkstatt.abbrechen", id=WID, confirm=True)["abgebrochen"] is True


def test_api_startet_nichts():
    quelle = Path(lauf_api.__file__).read_text(encoding="utf-8")
    assert "start(" not in quelle.replace("starte_nach_annahme(", "")


# --- Schutz-Befehl --------------------------------------------------------------------------------------------------

def test_schutz_befehl(monkeypatch, capsys):
    gesehen = []

    def fake(repo, base, head):
        gesehen.append((repo, base, head))
        if head == "master":
            return schutz.Ergebnis(False, (schutz.Grund("GESCHUETZT", "src/kushim/safety/x.py"),))
        return schutz.Ergebnis(True)
    monkeypatch.setattr(schutz, "pruefe_commits", fake)
    assert schutz.main(["master", f"werkstatt/{WID}"]) == 0
    assert capsys.readouterr().out.strip() == "OK"
    assert schutz.main(["--repo", "x", "a" * 40, "master"]) == 1
    assert capsys.readouterr().out.splitlines() == ["ABGELEHNT", "GESCHUETZT src/kushim/safety/x.py"]
    for falsch in ([], ["master"], ["a", "b", "c"], ["--repo"], ["-x", "master"]):
        assert schutz.main(falsch) == 2
    assert gesehen == [(".", "master", f"werkstatt/{WID}"), ("x", "a" * 40, "master")]


def test_rueckgaengig_ohne_hooks_fsmonitor_und_git_variablen(tmp_path, monkeypatch):
    """Nachprüfung 2026-11-27: kein Hook und kein fsmonitor aus der Konfiguration, keine GIT_*-Variablen der Umgebung."""
    monkeypatch.setenv("GIT_DIR", "C:/anderswo/.git")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.hooksPath=x'")
    git = FakeGit()
    rueckgaengig.rueckgaengig(tmp_path, WID, lambda frage: True, run=git, git=GIT, ausgabe=lambda s: None)
    assert git.calls
    for argv, kw in git.calls:
        assert argv[:8] == [GIT, "-C", str(tmp_path.resolve()), "-c", "core.hooksPath=", "-c", "core.fsmonitor=false", "-c"]
        assert not any(k.upper().startswith("GIT_") and k not in ("GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM") for k in kw["env"])
