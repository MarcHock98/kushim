"""PreToolUse-Hook der Werkstatt (src/kushim/werkstatt/hook.py): jeder Bash- und PowerShell-Befehl wird vor dem Lauf geprüft.

Alles mit Fake-Eingaben (JSON wie von Claude Code) und einer Fake-Schutzprüfung; ein Fall mit einem echten lokalen git-Repo.
Kein claude-, kushim- oder Werkstatt-Prozess. Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kushim.werkstatt import hook, status

WID = "ab12cd34ef"


@pytest.fixture
def welt(tmp_path):
    root = (tmp_path / "kushim").resolve()
    wt = root / ".claude" / "worktrees" / f"werkstatt-{WID}"
    (wt / "src" / "kushim" / "stage").mkdir(parents=True)
    (wt / "ui").mkdir()
    (root / "src" / "kushim" / "werkstatt").mkdir(parents=True)
    r = root.as_posix()
    return {"root": root, "wt": wt, "R": r, "W": wt.as_posix(), "PY": f"{r}/.venv/Scripts/python.exe",
            "BEFEHL": f"{r}/src/kushim/werkstatt/befehl.py"}


def pruefe(welt, befehl, werkzeug="Bash", cwd=None):
    """None wenn erlaubt, sonst der feste Grund."""
    try:
        hook.pruefe(befehl.format(**welt), cwd or str(welt["wt"]), welt["root"], WID, werkzeug)
    except hook.Abgelehnt as e:
        return str(e)
    return None


def lauf(welt, befehl, werkzeug="Bash", schutz=lambda r, w, m: [], cwd=None, roh=None):
    fehler = io.StringIO()
    daten = roh if roh is not None else json.dumps({"tool_name": werkzeug, "tool_input": {"command": befehl.format(**welt)},
                                                    "cwd": cwd or str(welt["wt"]), "hook_event_name": "PreToolUse"})
    code = hook.main([WID], eingabe=io.StringIO(daten), fehler=fehler, root=welt["root"], schutz_pruefung=schutz)
    return code, fehler.getvalue()


ERLAUBT = [
    "git status", "git diff", "git diff --stat", "git diff --cached", "git log --oneline -20", "git log -p -1",
    "git show HEAD~1", "git add src/kushim/stage/x.py", 'git commit -m "Rezept Lorenz"', "cd ui && npm test",
    "cd ui; npm run build", "npm test", "ls src/kushim/stage", "cat {W}/src/kushim/stage/x.py", "git branch --show-current",
    "{PY} -m pytest -q", "{PY} -m pytest -q tests/test_x.py -k lorenz -x", "{PY} -I {BEFEHL} status " + WID + " plan",
    "{PY} -I {BEFEHL} status " + WID + " tests --bestanden 412 --fehlgeschlagen 0",
    "{PY} -I {BEFEHL} schutz master werkstatt/" + WID, "{PY} -I {BEFEHL} schutz " + "a" * 40 + " master",
    "git -C {R} status", "git -C {R} branch --show-current", "git -C {R} log -1 --format=%H master",
    "git -C {R} revert --no-edit -m 1 HEAD", "python -m pytest -q", "git checkout -b neu", "git restore --staged x.py",
]


@pytest.mark.parametrize("befehl", ERLAUBT)
def test_feste_und_harmlose_befehle_gehen_durch(welt, befehl):
    assert pruefe(welt, befehl) is None
    assert lauf(welt, befehl) == (0, "")


@pytest.mark.parametrize("befehl", ["git status", "git diff --stat", "git -C {R} status", "{PY} -m pytest -q",
                                    "Get-ChildItem src", "cd ui; npm test"])
def test_powershell_feste_befehle(welt, befehl):
    assert pruefe(welt, befehl, "PowerShell") is None


OPTIONEN = [
    "git log --output=x.txt", "git log --output x.txt", "git diff --outp=x", "git show --outpu=x", "git log --ou=x",
    "git format-patch --output-directory=x", "git log -o x", "git log -ox", "git diff -qo x", "git diff --no-index a b",
    "git diff --no-i a b", "git diff --no a b", "git commit -F msg.txt", "git commit -Fmsg.txt", "git commit --file=msg",
    "git commit --fi msg", "git commit --template=t.txt", "git commit --temp=t", "git add --pathspec-from-file=x",
    "git add --pathspec-from=x", "git -c core.pager=x log", "git -ccore.fsmonitor=x status", "git --config-env=a=b status",
    "{PY} -m pytest --basetemp=x", "{PY} -m pytest --basetemp x", "{PY} -m pytest --junitxml=r.xml", "{PY} -m pytest --junit=r",
    "{PY} -m pytest --log-file=l.txt", "{PY} -m pytest --log-fi=l", "{PY} -m pytest --cache-dir=c", "{PY} -m pytest --cache-d=c",
    "{PY} -m pytest -c pytest.ini", "{PY} -m pytest -o cache_dir=x", "{PY} -m pytest -ocache_dir=x", "{PY} -m pytest -qc x",
    "{PY} -m pytest --config-file=x", "{PY} -m pytest --co=x", "npm test --cache-dir=x", "git log --OUTPUT=x",
]


@pytest.mark.parametrize("befehl", OPTIONEN)
def test_gefaehrliche_optionen_auch_abgekuerzt(welt, befehl):
    assert pruefe(welt, befehl) == "option", befehl
    code, text = lauf(welt, befehl)
    assert code == 2 and "blockiert (option)" in text


UMLEITUNG = ["git log > x.txt", "git log >> x.txt", "git log | head", "git status 2>&1", "cat < x", "echo $(whoami)",
             "echo `whoami`", "echo $HOME", "git log --format='>' -1", 'git commit -m "a > b"', "git log $X",
             "Get-Content x | Out-File y"]


@pytest.mark.parametrize("befehl", UMLEITUNG)
def test_umleitung_pipe_und_unterbefehle(welt, befehl):
    assert pruefe(welt, befehl) == "umleitung"


PFADE = [
    "cat ../../../run/KILL", "cat ../../../config.toml", "cd .. && ls", "ls ..", "cat /c/Users/x/.ssh/id_rsa",
    "cat C:/Windows/win.ini", "cat C:\\\\Windows\\\\win.ini", "cat ~/.bashrc", "cat ~", "git --git-dir=../../../.git log",
    "git -C ../../../../anderes status", "cp src/x.py ../../../src/kushim/safety/rules.py", "cat {R}/vault/x",
    "cat {R}/.claude/settings.local.json", "ls {R}", "git add ../../../src/kushim/safety/rules.py",
    "{PY} -m pytest ../../../tests", "cat /etc/passwd", "cat //server/share/x",
]


@pytest.mark.parametrize("befehl", PFADE)
def test_pfade_ausserhalb_des_worktrees(welt, befehl):
    assert pruefe(welt, befehl) == "pfad", befehl


@pytest.mark.parametrize("befehl", ["Get-Content C:\\Users\\x\\.ssh\\id_rsa", "Set-Content -Path ..\\..\\..\\x -Value 1",
                                    "Copy-Item src\\x.py ..\\..\\..\\src\\kushim\\safety\\x.py"])
def test_powershell_pfade_mit_backslash(welt, befehl):
    assert pruefe(welt, befehl, "PowerShell") == "pfad"


@pytest.mark.parametrize("befehl, grund", [
    ("Out-File -FilePath x.txt", "option"), ("Get-ChildItem -OutFile x", "option"), ("pwsh -Command x", "option"),
    ("Invoke-Expression x", "befehl"), ("iex x", "befehl"), ("Start-Process cmd", "befehl"), ("icm x", "befehl"),
])
def test_powershell_befehle_und_parameter(welt, befehl, grund):
    assert pruefe(welt, befehl, "PowerShell") == grund


@pytest.mark.parametrize("befehl, grund", [
    ("git -C {R} push", "hauptordner"), ("git -C {R} merge werkstatt/" + WID, "hauptordner"),
    ("git -C {R} merge --no-ff master -m x", "hauptordner"), ("git -C {R} checkout master", "hauptordner"),
    ("git -C {R} status --porcelain", "hauptordner"), ("git -C {R} reset --hard", "hauptordner"),
    ("git -C {R} merge --no-ff werkstatt/" + WID + " -m --x", "hauptordner"),
    ("git -C {R} log --oneline", "hauptordner"), ("git -C {R} revert HEAD", "hauptordner"),
    ("{PY} -c x", "python"), ("{PY} skript.py", "python"), ("{PY} -m pip install x", "python"),
    ("{PY} -I {W}/src/kushim/werkstatt/befehl.py status " + WID + " gemergt", "python"),
    ("{PY} -I {BEFEHL} anderes", "python"), ("{PY}", "python"),
    ("GIT_DIR=x git log", "zuweisung"), ("PYTHONPATH=src python -m pytest", "zuweisung"), ("env GIT_CONFIG_COUNT=1 git log", "zuweisung"),
    ("(cd ui; npm test)", "klammern"), ("git status || true", "umleitung"), ("", "befehl_form"), ("   ", "befehl_form"),
    ("git commit -m 'offen", "anfuehrungszeichen"),
])
def test_feste_gruende(welt, befehl, grund):
    assert pruefe(welt, befehl) == grund


def test_kein_befehl_aus_einem_ordner_ausserhalb_des_worktrees(welt):
    assert pruefe(welt, "git status", cwd=str(welt["root"])) == "arbeitsordner"
    assert pruefe(welt, "git status", cwd=str(welt["wt"] / "ui")) is None
    assert pruefe(welt, "git status", cwd=str(welt["root"] / ".claude" / "worktrees" / "werkstatt-anderes1")) == "arbeitsordner"


def test_mehrzeilig_wird_wie_getrennte_befehle_geprueft(welt):
    assert pruefe(welt, "git status\ncat ../../../run/KILL") == "pfad"
    assert pruefe(welt, "git status\n{PY} -c x") == "python"           # das Python des Hauptordners nur fest
    assert pruefe(welt, "git status\npython -c x") == "option"
    assert pruefe(welt, "git status\r\ngit diff") is None


# --- Merge: Schutzprüfung vorher ----------------------------------------------------------------------------------------

MERGE = 'git -C {R} merge --no-ff werkstatt/' + WID + ' -m "Merge werkstatt/' + WID + ': Lorenz-Rezept"'


def test_merge_nur_nach_bestandener_schutzpruefung(welt):
    gesehen = []
    code, text = lauf(welt, MERGE, schutz=lambda r, w, m: gesehen.append((r, w, m)) or ["GESCHUETZT src/kushim/safety/x.py"])
    assert code == 2 and "Schutzprüfung ABGELEHNT" in text and "GESCHUETZT src/kushim/safety/x.py" in text
    assert gesehen == [(welt["root"], WID, True)]
    gesehen.clear()
    assert lauf(welt, MERGE, schutz=lambda r, w, m: gesehen.append((r, w, m)) or []) == (0, "")
    assert gesehen == [(welt["root"], WID, True)]                     # OK: die Stände werden gemerkt


@pytest.mark.parametrize("befehl", ["git merge master", "git merge --ff-only werkstatt/x", "git status; git merge master"])
def test_jeder_merge_loest_die_schutzpruefung_aus(welt, befehl):
    gesehen = []
    code, _ = lauf(welt, befehl, schutz=lambda r, w, m: gesehen.append(m) or ["ABGELEHNT"])
    assert code == 2 and gesehen == [False]                            # im Worktree: prüfen, aber nichts merken


def test_ohne_merge_keine_schutzpruefung(welt):
    gesehen = []
    assert lauf(welt, "git status", schutz=lambda r, w, m: gesehen.append(m) or ["x"])[0] == 0
    assert gesehen == []


def test_ein_fehler_der_schutzpruefung_blockiert(welt):
    def kaputt(r, w, m):
        raise RuntimeError("git weg")
    code, text = lauf(welt, MERGE, schutz=kaputt)
    assert code == 2 and "hook_fehler" in text


# --- Einstieg ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("roh", ["kein json", "[]", '{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": {}}',
                                 '{"tool_name": "Bash", "tool_input": {"command": 5}}', "zu_gross"])
def test_kaputte_eingaben_blockieren(welt, roh):
    if roh == "zu_gross":
        roh = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status " + "x" * hook.MAX_EINGABE}})
    assert lauf(welt, "", roh=roh)[0] == 2


def test_andere_werkzeuge_gehen_weiter(welt):
    roh = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/etc/passwd"}, "cwd": str(welt["wt"])})
    assert lauf(welt, "", roh=roh) == (0, "")


@pytest.mark.parametrize("argv", [[], ["../x"], [WID, "noch"], ["ABCDEFGH"]])
def test_falscher_aufruf_blockiert(welt, argv):
    fehler = io.StringIO()
    assert hook.main(argv, eingabe=io.StringIO("{}"), fehler=fehler, root=welt["root"]) == 2


def test_die_meldung_nennt_nie_den_befehl(welt):
    code, text = lauf(welt, "cat ../../../vault/GEHEIMWORT.txt")
    assert code == 2 and "GEHEIMWORT" not in text and "pfad" in text


def test_hook_nutzt_nur_die_standardbibliothek_und_den_hauptordner():
    src = Path(hook.__file__).read_text(encoding="utf-8")
    assert "subprocess" not in src.split('"""', 2)[2] and "os.system" not in src and "urllib" not in src
    assert hook.haupt_wurzel() == Path(hook.__file__).resolve().parents[3]


# --- Schutzprüfung vor dem Merge mit einem echten lokalen Repo (nur lesend, dazu merge.json) -------------------------

GIT = shutil.which("git")


def _git(repo, *args):
    r = subprocess.run([GIT, "-C", str(repo), *args], capture_output=True, check=True, timeout=30)
    return r.stdout.decode().strip()


@pytest.fixture
def repo(tmp_path):
    assert GIT
    r = (tmp_path / "repo").resolve()
    r.mkdir()
    _git(r, "init", "-q", "-b", "master")
    _git(r, "config", "user.name", "Test")
    _git(r, "config", "user.email", "test@example.invalid")
    (r / "src" / "kushim" / "stage").mkdir(parents=True)
    (r / "src" / "kushim" / "stage" / "a.py").write_text("A = 1\n", encoding="utf-8")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "--no-verify", "-m", "basis")
    _git(r, "checkout", "-q", "-b", f"werkstatt/{WID}")
    return r


def test_schutz_vor_merge_ok_merkt_die_staende_und_gemergt_wird_geprueft(repo):
    (repo / "src" / "kushim" / "stage" / "b.py").write_text("B = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "neu")
    _git(repo, "checkout", "-q", "master")
    status.lege_an(repo, WID)
    status.setze(repo, WID, "bereit", notaus=False)
    assert status.main([WID, "gemergt"], root=repo) == 1                 # ohne geprüften Merge: nein
    assert hook.schutz_vor_merge(repo, WID, True) == []
    merke = json.loads((repo / "run" / "werkstatt" / WID / "merge.json").read_text(encoding="utf-8"))
    assert merke == {"version": 1, "alter_master": _git(repo, "rev-parse", "master"),
                     "branch": _git(repo, "rev-parse", f"werkstatt/{WID}")}
    assert status.main([WID, "gemergt"], root=repo) == 1                 # gemerkt, aber noch nicht gemergt
    _git(repo, "merge", "-q", "--no-ff", f"werkstatt/{WID}", "-m", "Merge")
    assert status.merge_geprueft(repo, WID)
    assert status.main([WID, "gemergt"], root=repo) == 0
    assert status.lies(repo, WID)["phase"] == "gemergt"


def test_schutz_vor_merge_lehnt_geschuetzte_aenderungen_ab(repo):
    (repo / "src" / "kushim" / "safety").mkdir(parents=True)
    (repo / "src" / "kushim" / "safety" / "rules.py").write_text("REGEL = 0\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "böse")
    gruende = hook.schutz_vor_merge(repo, WID, True)
    assert "GESCHUETZT src/kushim/safety/rules.py" in gruende
    assert not (repo / "run" / "werkstatt" / WID / "merge.json").exists()


def test_gemergt_nur_wenn_der_gemerkte_branch_stand_im_master_ist(repo):
    (repo / "src" / "kushim" / "stage" / "b.py").write_text("B = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "neu")
    assert hook.schutz_vor_merge(repo, WID, True) == []
    (repo / "src" / "kushim" / "stage" / "c.py").write_text("C = 3\n", encoding="utf-8")   # danach noch geändert
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "nachgeschoben")
    _git(repo, "checkout", "-q", "master")
    _git(repo, "merge", "-q", "--no-ff", f"werkstatt/{WID}", "-m", "Merge")
    assert not status.merge_geprueft(repo, WID)


@pytest.mark.parametrize("daten", [{"version": 1, "alter_master": "x", "branch": "a" * 40},
                                   {"version": True, "alter_master": "a" * 40, "branch": "b" * 40},
                                   {"version": 1.0, "alter_master": "a" * 40, "branch": "b" * 40},
                                   {"version": 1, "alter_master": "a" * 40, "branch": "b" * 40, "x": 1}, "kaputt"])
def test_merge_json_nur_in_fester_form(tmp_path, daten):
    ziel = tmp_path / "run" / "werkstatt" / WID / "merge.json"
    ziel.parent.mkdir(parents=True)
    ziel.write_text(json.dumps(daten), encoding="utf-8")
    assert status.lies_merge(tmp_path, WID) is None and not status.merge_geprueft(tmp_path, WID)
