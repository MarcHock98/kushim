"""PreToolUse-Hook der Werkstatt (src/kushim/werkstatt/hook.py): strenge Erlaubt-Liste, fail-closed.

Alles mit Fake-Eingaben (JSON wie von Claude Code) und einem Fake-git-Leser; einige Fälle mit einem echten lokalen git-Repo.
Kein claude-, kushim- oder Werkstatt-Prozess. Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import builtins
import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kushim.werkstatt import hook, status

WID = "ab12cd34ef"
FREMD = "ff00ff00ff"
SPITZE = "b" * 40
ALT = "a" * 40
MERGE = "c" * 40


@pytest.fixture
def welt(tmp_path):
    root = (tmp_path / "kushim").resolve()
    wt = root / ".claude" / "worktrees" / f"werkstatt-{WID}"
    (wt / "ui").mkdir(parents=True)
    r = root.as_posix()
    return {"root": root, "wt": str(wt), "ui": str(wt / "ui"), "R": r, "PY": f"{r}/.venv/Scripts/python.exe",
            "BEFEHL": f"{r}/src/kushim/werkstatt/befehl.py", "SPITZE": SPITZE, "MERGE": MERGE, "ID": WID}


def pruefe(welt, befehl, werkzeug="Bash", cwd=None):
    """None wenn erlaubt, sonst der feste Grund."""
    try:
        hook.pruefe(befehl.format(**welt), cwd or welt["wt"], welt["root"], WID, werkzeug)
    except hook.Abgelehnt as e:
        return str(e)
    return None


class FakeRepo:
    def __init__(self, spitze=SPITZE, schutz=(), master=ALT, eltern=(ALT, SPITZE), kopf="master", sauber=True):
        self.spitze, self.gruende, self.master, self.eltern = spitze, list(schutz), master, eltern
        self.kopf_wert, self.sauber_wert = kopf, sauber
        self.fragen = []

    def kopf(self):
        return self.kopf_wert

    def sauber(self):
        return self.sauber_wert

    def commit(self, ref):
        self.fragen.append(ref)
        if ref == f"refs/heads/werkstatt/{WID}":
            return self.spitze
        if ref == "master":
            return self.master
        if ref == f"{MERGE}^1":
            return self.eltern[0]
        if ref == f"{MERGE}^2":
            return self.eltern[1]
        return None

    def schutz(self, base, head):
        self.fragen.append(("schutz", base, head))
        return self.gruende


def lauf(welt, befehl="", werkzeug="Bash", cwd=None, roh=None, repo=None):
    fehler = io.StringIO()
    daten = roh if roh is not None else json.dumps({"tool_name": werkzeug, "tool_input": {"command": befehl.format(**welt)},
                                                    "cwd": cwd or welt["wt"], "hook_event_name": "PreToolUse"})
    code = hook.main([WID], eingabe=io.StringIO(daten), fehler=fehler, root=welt["root"], repo=repo or FakeRepo())
    return code, fehler.getvalue()


# --- jede erlaubte Form -----------------------------------------------------------------------------------------------

ERLAUBT_WT = [
    "git status", "git status --short", "git diff", "git diff --stat", "git diff --cached", "git diff --name-only",
    "git diff --stat -- src/kushim/stage/x.py", "git log --oneline -20", "git log -1 master", "git log -n 5 --oneline",
    "git log -1 werkstatt/{ID}", "git show --stat", "git show HEAD", "git add src/kushim/stage/x.py",
    "git add src/kushim/stage/rezepte/neu.json tests/test_lorenz.py ui/src/components/X.tsx", 'git commit -m "Rezept Lorenz"',
    "git commit -m 'Rezept: Lorenz mit Reglern'", "git restore --staged src/kushim/stage/x.py",
    "git restore src/kushim/stage/x.py", "git switch werkstatt/{ID}", "git branch --show-current",
    "git -C {R} status", "git -C {R} branch --show-current",
    "{PY} -m pytest", "{PY} -m pytest -q", "{PY} -m pytest -q -x", "{PY} -m pytest -q tests/test_lorenz.py",
    "{PY} -m pytest -x tests tests/test_a.py", "{PY} -I {BEFEHL} status {ID} plan", "{PY} -I {BEFEHL} status {ID} gemergt",
    "{PY} -I {BEFEHL} status {ID} tests --bestanden 412 --fehlgeschlagen 0", "{PY} -I {BEFEHL} schutz master werkstatt/{ID}",
    "cd ui",
]


@pytest.mark.parametrize("befehl", ERLAUBT_WT)
def test_erlaubte_formen_im_worktree(welt, befehl):
    assert pruefe(welt, befehl) is None, befehl
    assert lauf(welt, befehl) == (0, "")


@pytest.mark.parametrize("befehl", ["npm test", "npm run build", "cd .."])
def test_erlaubte_formen_im_ordner_ui(welt, befehl):
    assert pruefe(welt, befehl, cwd=welt["ui"]) is None
    assert pruefe(welt, befehl) in ("npm", "cd")                             # nicht vom Worktree aus


@pytest.mark.parametrize("befehl", ["git status", "git diff --stat", "{PY} -m pytest -q", "git -C {R} status",
                                    "{PY} -I {BEFEHL} status {ID} bauen"])
def test_powershell_dieselben_formen_auch_mit_backslash(welt, befehl):
    assert pruefe(welt, befehl, "PowerShell") is None
    assert pruefe(welt, befehl.format(**welt).replace("/", "\\"), "PowerShell") is None


def test_root_auch_in_git_bash_form(welt):
    posix = "/" + welt["R"][0].lower() + welt["R"][2:] if welt["R"][1] == ":" else welt["R"]
    assert pruefe(welt, f"git -C {posix} status") is None
    assert pruefe(welt, f"{posix}/.venv/Scripts/python.exe -m pytest -q") is None


# --- Merge und Revert: nur der geprüfte Hash, nur der eigene Merge ------------------------------------------------------

MERGE_BEFEHL = 'git -C {R} merge --no-ff {SPITZE} -m "Merge werkstatt/{ID}: Lorenz-Rezept"'


def test_merge_mit_dem_hash_der_spitze_nach_bestandener_schutzpruefung(welt):
    repo = FakeRepo()
    assert lauf(welt, MERGE_BEFEHL, repo=repo) == (0, "")
    assert ("schutz", "master", SPITZE) in repo.fragen
    gemerkt = json.loads((welt["root"] / "run" / "werkstatt" / WID / "merge.json").read_text(encoding="utf-8"))
    assert gemerkt == {"version": 1, "alter_master": ALT, "branch": SPITZE}


def test_merge_blockiert_bei_abgelehnter_schutzpruefung(welt):
    code, text = lauf(welt, MERGE_BEFEHL, repo=FakeRepo(schutz=["GESCHUETZT src/kushim/safety/x.py"]))
    assert code == 2 and "GESCHUETZT src/kushim/safety/x.py" in text
    assert not (welt["root"] / "run" / "werkstatt" / WID / "merge.json").exists()


def test_merge_eines_nachgeschobenen_oder_fremden_hashes_blockiert(welt):
    repo = FakeRepo(spitze="d" * 40)                                         # Spitze inzwischen weiter
    code, text = lauf(welt, MERGE_BEFEHL, repo=repo)
    assert code == 2 and "MERGE_HASH" in text and not any(isinstance(f, tuple) for f in repo.fragen)


@pytest.mark.parametrize("befehl", [
    "git -C {R} merge --no-ff werkstatt/{ID} -m x", "git -C {R} merge werkstatt/{ID}", "git -C {R} merge --no-ff master -m x",
    "git -C {R} merge --no-ff " + "B" * 40 + " -m x", "git -C {R} merge --no-ff " + "b" * 39 + " -m x",
    "git -C {R} merge --no-ff {SPITZE} -m --x", "git -C {R} merge --ff-only {SPITZE} -m x", "git merge master",
    "git merge {SPITZE}",
])
def test_merge_per_branchname_oder_anderer_form_blockiert(welt, befehl):
    assert pruefe(welt, befehl) in ("hauptordner", "git_unterbefehl")


def test_revert_nur_des_eigenen_merges(welt):
    befehl = "git -C {R} revert --no-edit -m 1 {MERGE}"
    assert lauf(welt, befehl)[0] == 2                                        # ohne merge.json: nein
    ziel = welt["root"] / "run" / "werkstatt" / WID / "merge.json"
    ziel.parent.mkdir(parents=True)
    ziel.write_text(json.dumps({"version": 1, "alter_master": ALT, "branch": SPITZE}), encoding="utf-8")
    assert lauf(welt, befehl) == (0, "")
    code, text = lauf(welt, befehl, repo=FakeRepo(eltern=(ALT, "e" * 40)))   # Merge einer anderen Werkstatt
    assert code == 2 and "REVERT_FREMD" in text
    assert pruefe(welt, "git -C {R} revert --no-edit -m 1 HEAD") == "hauptordner"
    assert pruefe(welt, "git -C {R} revert {MERGE}") == "hauptordner"


# --- die Umgehungen aus der Prüfung -----------------------------------------------------------------------------------

UMGEHUNGEN = [
    ("git add src/{{a,b}}.py", "zeichen"),                                     # Klammererweiterung
    ("git log -tC:/Windows/win.ini", "git_argument"), ("{PY} -m pytest -tC:/x", "pytest"),
    ("Get-Content -Path:C:/Windows/win.ini", "unbekannt"), ("git add -Path:C:/x", "git_argument"),
    ("Get-Content FileSystem::C:/x", "zeichen"), ("git add FileSystem::C:/x", "zeichen"),
    ('git commit -m \u201eText\u201c', "zeichen"), ("git commit -m Text\u2014mehr", "zeichen"),
    ("git commit -m \uff54", "zeichen"), ("git -P config core.pager x", "git_global"),
    ("git --no-pager update-ref refs/heads/master HEAD", "git_global"), ("git update-ref refs/heads/master HEAD", "git_unterbefehl"),
    ("git config core.hooksPath x", "git_unterbefehl"), ("{PY} -m pytest --override-ini=cache_dir=x", "pytest"),
    ("{PY} -m pytest -o cache_dir=x", "pytest"), ("{PY} -m pytest -p no:cacheprovider", "wort"),
    ("{PY} -m pytest --basetemp=x", "pytest"), ("{PY} -m pytest ../../../tests", "pytest"),
    ("{PY} -m pytest src/kushim/stage", "pytest"), ("printf -v x y", "unbekannt"), ("Set-Item Env:PATH x", "wort"),
    ("pwsh -e ZQBjAGgAbwA=", "unbekannt"), ("powershell -Command x", "unbekannt"), ("cmd /c whoami", "unbekannt"),
    ("cmd.exe /c dir", "unbekannt"), ("{PY} -I {BEFEHL} status " + FREMD + " plan", "befehl"),
    ("{PY} -I {BEFEHL} schutz master werkstatt/" + FREMD, "befehl"), ("{PY} -I {BEFEHL} schutz master HEAD", "befehl"),
    ("{PY} -I {BEFEHL} status {ID} plan --x 1", "befehl"), ("{PY} -c import os", "python"), ("{PY} -m pip install x", "python"),
    ("python -m pytest -q", "unbekannt"), ("git switch master", "git_switch"), ("git switch -c neu", "git_switch"),
    ("git branch -D werkstatt/{ID}", "git_branch"), ("git commit -m x --amend", "git_commit"), ("git commit -am x", "git_commit"),
    ("git commit -F msg.txt", "git_commit"), ("git log --output=x", "git_argument"), ("git diff --no-index a b", "git_argument"),
    ("git diff --ext-diff", "git_argument"), ("git log -p", "git_argument"), ("git add --pathspec-from-file=x", "git_argument"),
    ("git add .", "git_argument"), ("git add", "git_argument"), ("git add ../../../src/kushim/safety/rules.py", "git_argument"),
    ("git add /c/Users/x", "git_argument"), ("git add C:/Users/x", "git_argument"), ("git add src/kushim/safety/rules.py", "git_argument"),
    ("git add .claude/settings.json", "git_argument"), ("git add src/x/.claude/a.json", "git_argument"),
    ("git add CLAUDE.md", "git_argument"), ("git add docs/CLAUDE.local.md", "git_argument"), ("git add .gitignore", "git_argument"),
    ("git add run/KILL", "git_argument"), ("git add tests/test_werkstatt_x.py", "git_argument"), ("git add -- -x", "git_argument"),
    ("git diff //server/share/x", "wort"), ("git add //server/share/x", "wort"), ("git -C //server/share status", "wort"),
    ("{PY} -m pytest //server/share/tests", "wort"), ("Get-Content //server/x", "wort"),
    ("git -C {R}/../anders status", "git_ordner"), ("git -C {R}/. status", "git_ordner"), ("git -C {R} push", "hauptordner"),
    ("git -C {R} status --porcelain", "hauptordner"), ("git -C {R} checkout master", "hauptordner"),
    ("git -C {R}/.claude/worktrees/werkstatt-{ID} status", "git_ordner"), ("npm test --cache=x", "npm"), ("npm install x", "npm"),
    ("npx vitest run", "unbekannt"), ("cd /", "cd"), ("cd {R}", "cd"), ("cd ui/../..", "cd"), ("ls", "unbekannt"),
    ("cat src/x.py", "unbekannt"), ("Get-ChildItem", "unbekannt"), ("attrib -R x", "unbekannt"), ("git status > x", "zeichen"),
    ("git status | head", "zeichen"), ("git status; ls", "zeichen"), ("git status && ls", "zeichen"), ("echo $(x)", "zeichen"),
    ("echo `x`", "zeichen"), ("git log -1 HEAD~1", "zeichen"), ("git add src/*.py", "zeichen"), ("git log %x", "zeichen"),
    ("git status!", "zeichen"), ("git status\ngit diff", "zeichen"), ("git status\tx", "zeichen"),
    ("git add src\\x.py", "zeichen"), ("git commit -m 'offen", "anfuehrungszeichen"), ("", "befehl_form"), ("   ", "befehl_form"),
    ("x" * 3000, "befehl_form"), ("GIT_DIR=x git status", "unbekannt"),
]


@pytest.mark.parametrize("befehl, grund", UMGEHUNGEN)
def test_umgehungen_werden_blockiert(welt, befehl, grund):
    assert pruefe(welt, befehl) == grund, befehl
    assert lauf(welt, befehl)[0] == 2


@pytest.mark.parametrize("befehl", ["Get-Content -Path C:\\Windows\\win.ini", "Set-Content -Path x -Value 1",
                                    "Copy-Item src\\x.py ..\\..\\x.py", "Remove-Item -Recurse src", "Invoke-Expression x",
                                    "iex x", "Start-Process cmd", "& git status", "git add src\\..\\..\\x.py"])
def test_powershell_umgehungen(welt, befehl):
    assert pruefe(welt, befehl, "PowerShell") is not None


def test_kein_dateisystem_und_kein_netz_fuer_eingabewoerter(welt, monkeypatch):
    """Wörter wie `//server/share/x` werden rein lexikalisch blockiert: kein realpath, kein open, kein stat."""
    gesehen = []
    for modul, name in ((os.path, "realpath"), (os.path, "abspath"), (os.path, "exists"), (os.path, "isdir"), (os, "stat"),
                        (builtins, "open"), (Path, "resolve"), (Path, "exists")):
        echt = getattr(modul, name)

        def spion(*a, _echt=echt, _name=name, **k):
            gesehen.append((_name, a))
            return _echt(*a, **k)
        monkeypatch.setattr(modul, name, spion)
    for befehl in ("git diff //server/share/x", "git -C //server/share status", "{PY} -m pytest //server/s/tests",
                   "git add \\\\server\\share\\x", "Get-Content //server/x", "git add FileSystem::/server/x"):
        for werkzeug in ("Bash", "PowerShell"):
            assert pruefe(welt, befehl, werkzeug) is not None
    assert not any("server" in repr(a) for _, a in gesehen), gesehen


def test_arbeitsordner_nur_worktree_oder_ui(welt):
    for cwd in (str(welt["root"]), welt["wt"] + "/src", str(welt["root"] / ".claude" / "worktrees" / f"werkstatt-{FREMD}"),
                "//server/share", "\\\\server\\share", welt["wt"] + "/../werkstatt-" + WID, "", None, 5):
        with pytest.raises(hook.Abgelehnt, match="arbeitsordner"):
            hook.pruefe("git status", cwd, welt["root"], WID, "Bash")
    assert pruefe(welt, "git status", cwd=welt["wt"].replace("/", "\\")) is None
    assert pruefe(welt, "git status", cwd=welt["wt"] + "/") is None
    assert pruefe(welt, "git status", cwd=welt["ui"]) == "git_global"         # git nur vom Worktree aus


# --- Werkzeuge und Eingabe ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("werkzeug", ["Read", "Edit", "Write", "Glob", "Grep", "ToolSearch", "Task", "Agent",
                                      "TaskStop", "TodoWrite"])
def test_datei_werkzeuge_gehen_weiter(welt, werkzeug):
    roh = json.dumps({"tool_name": werkzeug, "tool_input": {"file_path": "x"}, "cwd": welt["wt"]})
    assert lauf(welt, roh=roh) == (0, "")


@pytest.mark.parametrize("werkzeug", ["Monitor", "RemoteTrigger", "PushNotification", "CronCreate", "CronDelete", "CronList",
                                      "ScheduleWakeup", "SendMessage", "ListAgents", "EnterWorktree", "ExitWorktree",
                                      "NotebookEdit", "WebFetch", "WebSearch", "mcp__computer-use__screenshot",
                                      "mcp__claude-in-chrome__navigate", "Unbekannt", "", None, 5])
def test_ausfuehrende_und_unbekannte_werkzeuge_blockiert(welt, werkzeug):
    roh = json.dumps({"tool_name": werkzeug, "tool_input": {"command": "git status"}, "cwd": welt["wt"]})
    code, text = lauf(welt, roh=roh)
    assert code == 2 and "werkzeug" in text


@pytest.mark.parametrize("roh", ["kein json", "[]", '{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": {}}',
                                 '{"tool_name": "Bash", "tool_input": {"command": 5}}', "zu_gross"])
def test_kaputte_eingaben_blockieren(welt, roh):
    if roh == "zu_gross":
        roh = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status " + "x" * hook.MAX_EINGABE}})
    assert lauf(welt, roh=roh)[0] == 2


@pytest.mark.parametrize("argv", [[], ["../x"], [WID, "noch"], ["ABCDEFGH"]])
def test_falscher_aufruf_blockiert(welt, argv):
    assert hook.main(argv, eingabe=io.StringIO("{}"), fehler=io.StringIO(), root=welt["root"], repo=FakeRepo()) == 2


def test_ein_fehler_im_git_leser_blockiert(welt):
    class Kaputt(FakeRepo):
        def commit(self, ref):
            raise RuntimeError("git weg")
    code, text = lauf(welt, MERGE_BEFEHL, repo=Kaputt())
    assert code == 2 and "hook_fehler" in text


def test_die_meldung_nennt_nie_den_befehl(welt):
    code, text = lauf(welt, "git add vault/GEHEIMWORT.txt; x")
    assert code == 2 and "GEHEIMWORT" not in text


def test_hook_ohne_subprozess_und_ohne_netz():
    src = Path(hook.__file__).read_text(encoding="utf-8")
    rumpf = src.split('"""', 2)[2]
    for wort in ("subprocess", "os.system", "urllib", "socket", "realpath", "open("):
        assert wort not in rumpf, wort
    assert hook.haupt_wurzel() == Path(hook.__file__).resolve().parents[3]


# --- mit einem echten lokalen Repo (nur lesend, dazu merge.json) -----------------------------------------------------------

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


def _neu(repo, name, text="X = 1\n", ordner="src/kushim/stage"):
    (repo / ordner).mkdir(parents=True, exist_ok=True)
    (repo / ordner / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


def test_echtes_repo_merge_revert_und_gemergt(repo):
    sha = _neu(repo, "b.py")
    _git(repo, "checkout", "-q", "master")
    leser = hook.GitLeser(repo)
    assert hook.pruefe_merge(repo, WID, "d" * 40, leser)                       # nicht die Spitze
    status.lege_an(repo, WID)
    status.setze(repo, WID, "bereit", notaus=False)
    assert hook.pruefe_merge(repo, WID, sha, leser) == []
    assert status.main([WID, "gemergt"], root=repo) == 1                       # gemerkt, aber noch nicht gemergt
    _git(repo, "merge", "-q", "--no-ff", sha, "-m", "Merge")
    merge = _git(repo, "rev-parse", "HEAD")
    assert hook.pruefe_revert(repo, WID, merge, leser) == []
    assert hook.pruefe_revert(repo, WID, sha, leser) == ["REVERT_FREMD"]
    assert status.main([WID, "gemergt"], root=repo) == 0


def test_echtes_repo_geschuetzte_aenderung_blockiert_den_merge(repo):
    sha = _neu(repo, "rules.py", "REGEL = 0\n", "src/kushim/safety")
    _git(repo, "checkout", "-q", "master")
    gruende = hook.pruefe_merge(repo, WID, sha, hook.GitLeser(repo))
    assert "GESCHUETZT src/kushim/safety/rules.py" in gruende
    assert not (repo / "run" / "werkstatt" / WID / "merge.json").exists()


def test_echtes_repo_nachgeschobener_commit_wird_nicht_gemergt(repo):
    sha = _neu(repo, "b.py")
    _neu(repo, "c.py")                                                         # danach nachgeschoben
    _git(repo, "checkout", "-q", "master")
    assert hook.pruefe_merge(repo, WID, sha, hook.GitLeser(repo))[0].startswith("MERGE_HASH")


@pytest.mark.parametrize("daten", [{"version": 1, "alter_master": "x", "branch": "a" * 40},
                                   {"version": True, "alter_master": "a" * 40, "branch": "b" * 40},
                                   {"version": 1.0, "alter_master": "a" * 40, "branch": "b" * 40},
                                   {"version": 1, "alter_master": "a" * 40, "branch": "b" * 40, "x": 1}, "kaputt"])
def test_merge_json_nur_in_fester_form(tmp_path, daten):
    ziel = tmp_path / "run" / "werkstatt" / WID / "merge.json"
    ziel.parent.mkdir(parents=True)
    ziel.write_text(json.dumps(daten), encoding="utf-8")
    assert status.lies_merge(tmp_path, WID) is None and not status.merge_geprueft(tmp_path, WID)


# --- Nachprüfung 3 (2026-11-27): unabhängig von kushim, Skill, Texte, Frist, Hauptordner -----------------------------------

import ast  # noqa: E402
import importlib.util  # noqa: E402
import sys  # noqa: E402

WERKSTATT = Path(hook.__file__).resolve().parent


@pytest.mark.parametrize("datei", ["hook.py", "schutz.py", "befehl.py", "status.py"])
def test_nur_standardbibliothek_und_nachbardateien(datei):
    baum = ast.parse((WERKSTATT / datei).read_text(encoding="utf-8"))
    module = set()
    for n in ast.walk(baum):
        if isinstance(n, ast.Import):
            module |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            assert n.level == 0, f"{datei}: relativer Import"                 # kein `from ..procflags`, kein `from .`
            module.add((n.module or "").split(".")[0])
    erlaubt = set(sys.stdlib_module_names) | {"__future__"}
    assert module <= erlaubt, module - erlaubt
    quelle = (WERKSTATT / datei).read_text(encoding="utf-8")
    assert not any("kushim" in z for z in quelle.splitlines() if z.lstrip().startswith(("import ", "from ")))


def _frei_laden(datei, monkeypatch):
    """Lädt eine werkstatt-Datei per Pfad wie `python -I <pfad>` (ohne Paket) und prüft, dass kein kushim-Modul geladen wird."""
    for k in [k for k in sys.modules if k == "kushim" or k.startswith("kushim.")]:
        monkeypatch.delitem(sys.modules, k)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if "kushim" not in p.lower() or "site-packages" in p.lower()])
    spec = importlib.util.spec_from_file_location(f"werkstatt_probe_{Path(datei).stem}", WERKSTATT / datei)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hook_per_pfad_laedt_weder_kushim_init_noch_procflags(welt, monkeypatch):
    try:
        mod = _frei_laden("hook.py", monkeypatch)
        daten = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": welt["wt"]})
        assert mod.main([WID], eingabe=io.StringIO(daten), fehler=io.StringIO(), root=welt["root"], repo=FakeRepo()) == 0
        assert not any(k == "kushim" or k.startswith("kushim.") for k in sys.modules)
        assert Path(sys.modules["schutz"].__file__).resolve() == WERKSTATT / "schutz.py"
        assert Path(sys.modules["status"].__file__).resolve() == WERKSTATT / "status.py"
    finally:
        for k in ("schutz", "status", "werkstatt_probe_hook"):
            sys.modules.pop(k, None)


def test_befehl_per_pfad_laedt_weder_kushim_init_noch_procflags(monkeypatch, capsys):
    try:
        mod = _frei_laden("befehl.py", monkeypatch)
        assert mod.main(["schutz", "--repo", "x", "a", "b"]) == 2
        assert mod.main(["status", "../x", "plan"]) == 1                       # ungültige id: nichts geschrieben
        assert not any(k == "kushim" or k.startswith("kushim.") for k in sys.modules)
        with pytest.raises(ImportError):
            mod._geschwister("launch")                                         # nur status und schutz
    finally:
        for k in ("schutz", "status", "werkstatt_probe_befehl"):
            sys.modules.pop(k, None)


def test_status_notaus_marke_wie_der_killswitch():
    from kushim.safety import killswitch
    assert status.NOTAUS_MARKE == killswitch.MARKER


def test_ein_importfehler_ergibt_exit_2(welt, monkeypatch):
    monkeypatch.setattr(hook, "_MODULE", {})

    def kaputt(name):
        raise ImportError(name)
    monkeypatch.setattr(hook, "_geschwister", kaputt)
    code, text = lauf(welt, "git status")
    assert code == 2 and "hook_fehler" in text
    roh = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x"}, "cwd": welt["wt"]})
    assert lauf(welt, roh=roh)[0] == 2                                         # auch für Datei-Werkzeuge: fail-closed


@pytest.mark.parametrize("eingabe, code", [({"skill": "kushim-werkstatt", "args": WID}, 0), ({"skill": "kushim-werkstatt"}, 0),
                                           ({"skill": "kushim-restart"}, 2), ({"skill": "update-config"}, 2),
                                           ({"skill": "Kushim-Werkstatt"}, 2), ({}, 2), ("kushim-werkstatt", 2)])
def test_skill_nur_kushim_werkstatt(welt, eingabe, code):
    roh = json.dumps({"tool_name": "Skill", "tool_input": eingabe, "cwd": welt["wt"]})
    assert lauf(welt, roh=roh)[0] == code


@pytest.mark.parametrize("befehl, grund", [
    ("git commit -m Merge,routine/foo", "git_commit"), ('git commit -m "x"" y"', "anfuehrungszeichen"),
    ("git commit -m 'a' 'b'", "anfuehrungszeichen"), ("git commit -m \"a'", "anfuehrungszeichen"),
    ("git commit -m a@b", "git_commit"), ("git commit -m a#b", "git_commit"), ("git commit -m a+b", "git_commit"),
    ("git commit -m a=b", "git_commit"), ('git commit -m "a, b"', "git_commit"), ("git commit -m x\"y\"", "anfuehrungszeichen"),
    ("git commit -m \"\"", "anfuehrungszeichen"), ('git -C {R} merge --no-ff {SPITZE} -m "Merge, routine"', "hauptordner"),
    ('git -C {R} merge --no-ff {SPITZE} -m "a"" b"', "anfuehrungszeichen"),
])
def test_nachrichten_nur_mit_fester_zeichenklasse(welt, befehl, grund):
    assert pruefe(welt, befehl) == grund


@pytest.mark.parametrize("befehl", ["git commit -m Merge,routine/foo", "git status, x", "git add a,b"])
def test_powershell_kein_komma(welt, befehl):
    assert pruefe(welt, befehl, "PowerShell") == "zeichen"


def test_nachricht_mit_erlaubten_zeichen(welt):
    assert pruefe(welt, 'git commit -m "Rezept: Lorenz-Attraktor v1.2 in stage/rezepte"') is None
    assert pruefe(welt, 'git commit -m "Rezept Lorenz"', "PowerShell") is None
    assert pruefe(welt, MERGE_BEFEHL) is None


@pytest.mark.parametrize("repo, grund", [(FakeRepo(kopf="routine/x"), "MERGE_HAUPTORDNER"), (FakeRepo(kopf=None), "MERGE_HAUPTORDNER"),
                                         (FakeRepo(sauber=False), "MERGE_HAUPTORDNER")])
def test_merge_nur_auf_sauberem_master(welt, repo, grund):
    code, text = lauf(welt, MERGE_BEFEHL, repo=repo)
    assert code == 2 and grund in text
    assert not any(isinstance(f, tuple) for f in repo.fragen)                 # keine Schutzprüfung mehr angefangen


def test_git_leser_mit_gesamtfrist(repo, monkeypatch):
    jetzt = [0.0]
    leser = hook.GitLeser(repo, frist_s=10, uhr=lambda: jetzt[0])
    assert leser.kopf() == f"werkstatt/{WID}" and leser.sauber()
    zeiten = []
    echt = hook._schutz().subprocess.run

    def spion(argv, **kw):
        zeiten.append(kw["timeout"])
        jetzt[0] += 4                                                       # jeder Aufruf „dauert“ 4 s
        return echt(argv, **kw)
    monkeypatch.setattr(hook._schutz().subprocess, "run", spion)
    leser.commit("master")
    assert zeiten and zeiten[-1] <= 10
    assert leser.schutz("master", f"werkstatt/{WID}") == ["GIT_FEHLER"]   # die Frist reicht nicht: abgelehnt
    assert all(t <= 10 for t in zeiten) and min(zeiten) < 10
    jetzt[0] = 100
    with pytest.raises(RuntimeError):
        leser.commit("master")


def test_merge_frist_unter_dem_hook_limit():
    vorlage = json.loads((Path(hook.__file__).resolve().parents[3] / ".claude" / "werkstatt-settings.json").read_text(encoding="utf-8"))
    limit = vorlage["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
    assert hook.MERGE_FRIST_S < 100 and hook.MERGE_FRIST_S < limit


def test_schutz_git_nutzt_die_restzeit(tmp_path, monkeypatch):
    schutz = hook._schutz()
    gesehen = []
    monkeypatch.setattr(schutz.subprocess, "run", lambda argv, **kw: gesehen.append(kw["timeout"]) or
                        subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b""))
    schutz._git("git", tmp_path, ["status"])
    schutz.mit_frist(lambda: 5.0, schutz._git, "git", tmp_path, ["status"])
    with pytest.raises(RuntimeError):
        schutz.mit_frist(lambda: 0.0, schutz._git, "git", tmp_path, ["status"])
    assert gesehen == [schutz.GIT_TIMEOUT_S, 5.0] and schutz._FRIST is None
