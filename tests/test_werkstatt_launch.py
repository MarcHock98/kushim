"""Werkstatt-Fenster (P7 Stufe 2): Befehlszeile, Start nur nach Annahme mit passendem Hash, Worktree, Notaus-Wächter.

Alles mit Fakes: kein echter claude-, kushim- oder git-Prozess. Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kushim import procflags
from kushim.werkstatt import launch, schutz, status

REPO = Path(__file__).resolve().parents[1]
WID = "ab12cd34ef"
EXE = Path("C:/Programme/claude/claude.exe") if os.name == "nt" else Path("/opt/claude/claude")
GIT = "C:/Programme/Git/cmd/git.exe" if os.name == "nt" else "/usr/bin/git"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
BODY = {"titel": "Lorenz-Rezept", "ziel": "Ein Rezept fuer den Lorenz-Attraktor mit drei Reglern.", "art": "rezept",
        "abnahme": ["Rezept laedt", "Regler wirken"]}


def digest(entry):
    raw = json.dumps([entry["id"], entry["titel"], entry["ziel"], entry["art"], list(entry["abnahme"])], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Pruefer:
    """Wie stage.auftrag: validate gibt die bereinigte Form zurück, digest den Hash."""

    def __init__(self, aendern=None, fehler=False):
        self.aendern, self.fehler = aendern, fehler

    def validate(self, raw):
        if self.fehler:
            raise ValueError("bad_ziel:system")
        out = {k: raw[k] for k in ("titel", "ziel", "art", "abnahme")}
        if self.aendern:
            out.update(self.aendern)
        return out

    def digest(self, entry):
        return digest(entry)


HASH = digest({"id": WID, **BODY})


def schreibe_auftrag(root, **aenderung):
    data = {"version": 1, "id": WID, **BODY, "hash": HASH, "status": "angenommen", "angenommen": "2026-11-24T10:00:00+0100"}
    data.update(aenderung)
    p = root / "run" / "werkstatt" / WID / "auftrag.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p


class FakeProc:
    def __init__(self, pid=4242, offen=True):
        self.pid, self.offen, self.killed = pid, offen, 0

    def poll(self):
        return None if self.offen else 0

    def kill(self):
        self.killed += 1
        self.offen = False


class Welt:
    """Fake-git (legt den Worktree-Ordner an), Fake-Popen, Fake-run für `claude stop`."""

    def __init__(self, root):
        self.root, self.git, self.popen, self.runs, self.procs = root, [], [], [], []

    def run(self, argv, **kw):
        self.runs.append((list(argv), kw))
        if argv[0] == GIT and "worktree" in argv:
            Path(argv[argv.index("-b") + 2]).mkdir(parents=True)
            self.git.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    def start(self, argv, **kw):
        self.popen.append((list(argv), kw))
        proc = FakeProc()
        self.procs.append(proc)
        return proc


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "kushim"
    (r / ".claude").mkdir(parents=True)
    shutil.copy(REPO / ".claude" / "werkstatt-settings.json", r / ".claude" / "werkstatt-settings.json")
    schreibe_auftrag(r)
    yield r.resolve()
    launch._LAEUFE.clear()


def starte(root, welt, angenommen=lambda i: HASH, pruefer=None, **kw):
    return launch.start(root, WID, angenommen, exe=EXE, popen=welt.start, run=welt.run, git=GIT,
                        pruefer=pruefer or Pruefer(), waechter=False, notaus=kw.pop("notaus", lambda r: False), **kw)


# --- Befehlszeile --------------------------------------------------------------------------------------------------

def test_befehlszeile_exakt(root):
    mcp = launch.mcp_pfad(root, WID)
    sid = "12345678-1234-1234-1234-123456789abc"
    argv = launch.claude_argv(EXE, root, WID, mcp, sid)
    sperren = launch.haupt_sperren(root)
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    assert argv == [str(EXE), "--strict-mcp-config", "--mcp-config", str(mcp),
                    "--disallowedTools", *launch.GESPERRTE_WERKZEUGE, *sperren,
                    "--tools", "Read,Edit,Write,Glob,Grep,Bash,PowerShell,Task,Skill,ToolSearch",
                    "--model", "opus", "--effort", "high", "--permission-mode", "default", "--no-chrome",
                    "--setting-sources", "project",
                    "--settings", str(root / "run" / "werkstatt" / WID / "settings.json"),
                    "--session-id", sid, "/kushim-werkstatt " + WID]
    # der Prompt folgt einer einwertigen Option, keine mehrwertige Option (`<x...>`) kann ihn schlucken
    assert argv[-3] == "--session-id" and argv[-1] == f"/kushim-werkstatt {WID}"
    assert not set(argv) & set(launch.FORBIDDEN_FLAGS)
    assert not any("skip-permissions" in a or "bypass" in a.lower() for a in argv)
    assert argv.count("--settings") == 1 and Path(argv[argv.index("--settings") + 1]).is_absolute()


def test_kein_web_und_leere_mcp_konfiguration(root):
    mcp = launch.schreibe_mcp_leer(root, WID)
    assert json.loads(mcp.read_text(encoding="utf-8")) == {"mcpServers": {}}
    argv = launch.claude_argv(EXE, root, WID, mcp, "12345678-1234-1234-1234-123456789abc")
    gesperrt = argv[argv.index("--disallowedTools") + 1:argv.index("--model")]
    assert {"WebFetch", "WebSearch"} <= set(gesperrt)
    assert "--strict-mcp-config" in argv and argv[argv.index("--mcp-config") + 1] == str(mcp)


def test_haupt_sperren_absolut_und_ohne_leerzeichen(root, tmp_path):
    sperren = launch.haupt_sperren(root)
    basis = launch.posix_absolut(root)
    assert f"Read(/{basis}/run/**)" in sperren and f"Edit(/{basis}/src/**)" in sperren
    assert f"Read(/{basis}/.claude/settings.local.json)" in sperren
    assert all(" " not in r and "," not in r for r in sperren)
    if os.name == "nt":
        assert basis.startswith("/") and ":" not in basis and "\\" not in basis
    mit_leer = tmp_path / "mit leer"
    mit_leer.mkdir()
    with pytest.raises(launch.StartFehler) as e:
        launch.haupt_sperren(mit_leer)
    assert e.value.code == "pfad"


def test_posix_form_von_windows_pfaden():
    if os.name == "nt":
        assert launch.posix_absolut(Path("C:/Users/x/kushim")) == "/c/Users/x/kushim"
        assert launch.posix_absolut(Path(r"d:\a\b")) == "/d/a/b"


def test_sichtbares_fenster_und_keine_cmd_zeichen(monkeypatch):
    monkeypatch.setattr(launch.os, "name", "nt")
    assert launch.sichtbar(["claude", "--model", "opus"]) == [launch.cmd_exe(), "/k", "title", "kushim-Werkstatt", "&",
                                                              "claude", "--model", "opus"]
    monkeypatch.setenv("SystemRoot", "C:\\Windows")
    assert launch.cmd_exe() == "C:\\Windows\\System32\\cmd.exe"                   # absolut, nie über PATH
    monkeypatch.setenv("SystemRoot", "..\\boese & x")
    assert launch.cmd_exe() == "C:\\Windows\\System32\\cmd.exe"
    for boese in ("a&b", "a|b", "a>b", "%PATH%", "a^b", 'a"b', "a!b"):
        with pytest.raises(launch.StartFehler):
            launch.sichtbar(["claude", boese])


def test_umgebung_ohne_schluessel_und_offline(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "geheim")
    monkeypatch.setenv("KUSHIM_VAULT_KEY", "geheim")
    env = launch.werkstatt_env()
    assert "ANTHROPIC_API_KEY" not in env and "KUSHIM_VAULT_KEY" not in env
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert env["npm_config_offline"] == "true" and env["npm_config_yes"] == "false" and env["PYTHONPATH"] == "src"


# --- Start ---------------------------------------------------------------------------------------------------------

def test_start_legt_worktree_an_und_oeffnet_das_fenster(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    ziel = root / ".claude" / "worktrees" / f"werkstatt-{WID}"
    assert welt.git == [[GIT, "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath=",
                         "worktree", "add", "-b", f"werkstatt/{WID}", str(ziel), "master"]]
    git_kw = welt.runs[0][1]
    assert git_kw["shell"] is False and git_kw["timeout"] and git_kw.get("creationflags", 0) == procflags.hidden().get("creationflags", 0)
    (argv, kw), = welt.popen
    assert kw["cwd"] == str(ziel)
    assert kw["creationflags"] == (launch.CREATE_NEW_CONSOLE if os.name == "nt" else 0)
    if os.name == "nt":
        assert argv[:5] == [launch.cmd_exe(), "/k", "title", "kushim-Werkstatt", "&"]
    assert argv[-1] == f"/kushim-werkstatt {WID}" and UUID.fullmatch(argv[-2])
    assert not any(BODY["ziel"] in a or BODY["titel"] in a for a in argv)       # der Auftragstext steht nie in argv
    assert "ANTHROPIC_API_KEY" not in kw["env"]
    # Auftrag als Datendatei mit festem Rahmen, nie im Commit
    kopie = json.loads((ziel / ".werkstatt" / "auftrag.json").read_text(encoding="utf-8"))
    assert kopie == {"rahmen": launch.RAHMEN, "auftrag": {"id": WID, **BODY, "hash": HASH}}
    assert (ziel / ".werkstatt" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    stand = status.lies(root, WID)
    assert stand["phase"] == "plan" and stand["branch"] == f"werkstatt/{WID}"
    assert (root / "run" / "werkstatt" / WID / "sitzung.txt").read_text(encoding="utf-8") == lauf.sitzung
    assert launch.laeuft(WID)


@pytest.mark.parametrize("aenderung, code", [
    ({"status": "offen"}, "nicht_angenommen"),
    ({"hash": "0" * 64}, "hash"),
    ({"hash": "kein-hash"}, "hash"),
    ({"id": "anderesid1"}, "auftrag_form"),
    ({"version": 2}, "auftrag_form"),
    ({"version": True}, "auftrag_form"),
    ({"ziel": "Ein anderes Ziel als das angenommene."}, "hash"),          # Datei nach der Annahme verändert
    ({"extra": "x"}, "auftrag_form"),
])
def test_kein_start_ohne_gueltigen_angenommenen_auftrag(root, aenderung, code):
    schreibe_auftrag(root, **aenderung)
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt, angenommen=lambda i: aenderung.get("hash", HASH))
    assert e.value.code == code
    assert welt.popen == [] and welt.git == [] and status.lies(root, WID) is None


@pytest.mark.parametrize("angenommen", [lambda i: None, lambda i: "f" * 64, None, lambda i: 1 / 0, lambda i: 42])
def test_kein_start_ohne_treffer_im_speicher_des_prozesses(root, angenommen):
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt, angenommen=angenommen)
    assert e.value.code == "hash" and welt.popen == [] and welt.git == []


@pytest.mark.parametrize("pruefer", [Pruefer(fehler=True), Pruefer(aendern={"ziel": "bereinigt anders"}),
                                     Pruefer(aendern={"art": "unbekannt"})])
def test_die_auftragspruefung_laeuft_beim_laden_erneut(root, pruefer):
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt, pruefer=pruefer)
    assert e.value.code == "auftrag_pruefung" and welt.popen == []


def test_ohne_stage_auftrag_kein_start(root, monkeypatch):
    monkeypatch.setattr(launch, "_pruefer", lambda: None)
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=welt.run, git=GIT, waechter=False,
                     notaus=lambda r: False)
    assert e.value.code == "pruefer_fehlt" and welt.popen == []


@pytest.mark.parametrize("wid", ["", "kurz", "AB12CD34EF", "ab12cd34ef/..", "ab12cd34ef ", "../../etc", "a" * 17, 12345678])
def test_ungueltige_id_startet_nichts(root, wid):
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, wid, lambda i: HASH, exe=EXE, popen=welt.start, run=welt.run, git=GIT, pruefer=Pruefer(),
                     waechter=False, notaus=lambda r: False)
    assert e.value.code == "bad_id" and welt.popen == []


def test_fehlende_oder_kaputte_werkstatt_settings_startet_nichts(root):
    (root / ".claude" / "werkstatt-settings.json").write_text("{}", encoding="utf-8")
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt)
    assert e.value.code == "settings" and welt.popen == []


def test_git_fehler_startet_kein_fenster(root):
    welt = Welt(root)

    def kaputt(argv, **kw):
        return subprocess.CompletedProcess(argv, 128, stdout=b"", stderr=b"fatal")
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=kaputt, git=GIT, pruefer=Pruefer(),
                     waechter=False, notaus=lambda r: False)
    assert e.value.code == "worktree" and welt.popen == []


def test_nur_ein_start_je_werkstatt(root):
    welt = Welt(root)
    starte(root, welt)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt)
    assert e.value.code == "laeuft"
    launch._LAEUFE.clear()
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt)
    assert e.value.code == "kein_neustart" and len(welt.popen) == 1


def test_starte_nach_annahme_wirft_nie(root):
    welt = Welt(root)
    assert launch.starte_nach_annahme(root, WID, lambda i: None, exe=EXE, popen=welt.start, run=welt.run, git=GIT,
                                      pruefer=Pruefer(), waechter=False, notaus=lambda r: False) == \
        {"gestartet": False, "fehler": "hash"}
    assert launch.starte_nach_annahme(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=welt.run, git=GIT,
                                      pruefer=Pruefer(), waechter=False, notaus=lambda r: False) == {"gestartet": True}


def test_angenommen_aus_store_nur_angenommene():
    class Store:
        def __init__(self, items):
            self.items = items

        def get(self, i):
            return self.items.get(i)
    f = launch.angenommen_aus_store(Store({WID: {"status": "angenommen", "hash": HASH}, "offen0001": {"status": "offen", "hash": HASH}}))
    assert f(WID) == HASH and f("offen0001") is None and f("unbekannt1") is None


# --- Notaus --------------------------------------------------------------------------------------------------------

def test_kein_start_bei_aktivem_notaus(root):
    from kushim.safety import killswitch
    killswitch.trigger(root)
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=welt.run, git=GIT, pruefer=Pruefer(),
                     waechter=False)
    assert e.value.code == "notaus" and welt.popen == [] and welt.git == []
    assert launch.starte_nach_annahme(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=welt.run, git=GIT,
                                      pruefer=Pruefer(), waechter=False) == {"gestartet": False, "fehler": "notaus"}


def test_notaus_waehrend_der_vorbereitung_startet_kein_fenster(root):
    welt = Welt(root)
    antworten = iter([False, True])
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt, notaus=lambda r: next(antworten))
    assert e.value.code == "notaus" and welt.popen == []
    assert status.lies(root, WID)["anzeige"] == "abgebrochen (Notaus)"


def test_notaus_beendet_fenster_samt_kindern_ohne_neustart(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    getoetet, schlafen = [], []
    zustand = iter([False, False, True])
    grund = launch.bewache(lauf, exe=EXE, run=welt.run, notaus=lambda r: next(zustand), sleep=schlafen.append,
                           kill=getoetet.append)
    assert grund == "notaus" and getoetet == [4242]
    assert lauf.proc.killed == 1                                   # kill_tree hat (im Fake) nicht gewirkt: Rückfall proc.kill
    stop = [a for a, kw in welt.runs if a[:2] == [str(EXE), "stop"]]
    assert stop == [[str(EXE), "stop", lauf.sitzung.split("-")[0]]]
    stand = status.lies(root, WID)
    assert stand["phase"] == "abgebrochen" and stand["grund"] == "notaus" and stand["anzeige"] == "abgebrochen (Notaus)"
    assert not launch.laeuft(WID)
    with pytest.raises(launch.StartFehler) as e:                  # kein Neustart, auch nicht nach aufgehobenem Notaus
        starte(root, welt)
    assert e.value.code == "kein_neustart" and len(welt.popen) == 1
    with pytest.raises(status.StatusFehler):                       # die Werkstatt kann den Stand nicht zurücksetzen
        status.setze(root, WID, "bauen", notaus=False)


def test_kill_tree_genuegt_dann_kein_proc_kill(root):
    welt = Welt(root)
    lauf = starte(root, welt)

    def kill(pid):
        lauf.proc.offen = False
    launch.bewache(lauf, exe=EXE, run=welt.run, notaus=lambda r: True, sleep=lambda s: None, kill=kill)
    assert lauf.proc.killed == 0


def test_abbrechen_im_selben_prozess_und_ueber_die_marke(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    assert launch.abbrechen(root, WID, exe=EXE, run=welt.run, kill=lambda pid: None)
    assert lauf.beendet.is_set() and status.lies(root, WID)["grund"] == "nutzer"
    # anderer Prozess (CLI): Marke + claude stop; der Wächter des startenden Prozesses beendet das Fenster
    launch._LAEUFE.clear()
    assert launch.abbrechen(root, WID, exe=EXE, run=welt.run)
    assert launch.abbruch_pfad(root, WID).exists()
    lauf2 = launch.Lauf(WID, FakeProc(), lauf.sitzung, root, lauf.worktree)
    assert launch.bewache(lauf2, exe=EXE, run=welt.run, notaus=lambda r: False, sleep=lambda s: None,
                          kill=lambda pid: None) == "nutzer"
    assert not launch.abbrechen(root, "unbekannt01", exe=EXE, run=welt.run)


def test_geschlossenes_fenster_wird_angezeigt_gemergt_bleibt(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    status.setze(root, WID, "gemergt", 10, 0, notaus=False)
    lauf.proc.offen = False
    assert launch.bewache(lauf, exe=EXE, run=welt.run, notaus=lambda r: False, sleep=lambda s: None) == "fenster"
    assert status.lies(root, WID)["phase"] == "gemergt"


def test_geschlossenes_fenster_vor_dem_ende_heisst_abgebrochen(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    lauf.proc.offen = False
    launch.bewache(lauf, exe=EXE, run=welt.run, notaus=lambda r: False, sleep=lambda s: None)
    assert status.lies(root, WID)["anzeige"] == "abgebrochen (Fenster geschlossen)"


# --- Keine Konsolenfenster für Hilfsprozesse (wie test_no_popup_windows) --------------------------------------------

def test_hilfsprozesse_ohne_fenster(root, monkeypatch):
    monkeypatch.setattr(procflags.os, "name", "nt")
    seen = []

    def spion(argv, **kw):
        seen.append((argv[1] if argv[0] == str(EXE) else "git", kw.get("creationflags")))
        if "worktree" in argv:
            Path(argv[argv.index("-b") + 2]).mkdir(parents=True)
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
    launch.lege_worktree_an(root, WID, run=spion, git=GIT)
    launch._claude_stop(EXE, "12345678-1234-1234-1234-123456789abc", spion)
    assert seen == [("git", 0x08000000), ("stop", 0x08000000)]


def test_jeder_run_aufruf_der_werkstatt_versteckt_sein_fenster():
    """Die Werkstatt ruft subprocess über einen Parameter `run` auf (für Fakes); den sieht test_no_popup_windows nicht.
    Darum hier: jeder Aufruf `run(...)` in werkstatt/ trägt `**hidden()`; das einzige sichtbare Fenster ist `popen(...)`."""
    import ast
    ordner = REPO / "src" / "kushim" / "werkstatt"
    ohne, fenster = [], []
    for f in ordner.glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("run", "popen"):
                versteckt = any(k.arg is None and isinstance(k.value, ast.Call) and getattr(k.value.func, "id", "") == "hidden"
                                for k in n.keywords)
                if n.func.id == "run" and not versteckt:
                    ohne.append(f"{f.name}:{n.lineno}")
                if n.func.id == "popen":
                    fenster.append(f.name)
    assert not ohne, ohne
    assert fenster == ["launch.py"]


# --- Schutz der Werkstatt-Dateien (Auflage 3) ---------------------------------------------------------------------

@pytest.mark.parametrize("pfad", [
    ".claude/werkstatt-settings.json", ".claude/skills/kushim-werkstatt/SKILL.md", "src/kushim/werkstatt/launch.py",
    "src/kushim/werkstatt/status.py", "src/kushim/werkstatt/rueckgaengig.py", "src/kushim/werkstatt/lauf_api.py",
    "tests/test_werkstatt_launch.py", "tests/test_werkstatt_status.py", "tests/test_werkstatt_settings.py",
    "tests/test_werkstatt_cli.py",
])
# api/werkstatt_api.py und stage/auftrag.py schützt das Paket „Entwicklungsauftrag“ (routine/werkstatt-auftrag) in schutz.py.
def test_werkstatt_dateien_sind_geschuetzt(pfad):
    assert schutz.ist_geschuetzt(schutz._normiere(pfad)[0])


def test_notaus_aus_einem_anderen_prozess_stoppt_die_sitzung(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    launch._LAEUFE.clear()                                         # wie `kushim kill` in einem anderen Prozess
    assert launch.notaus_alle(root, exe=EXE, run=welt.run) == 1
    assert [a for a, kw in welt.runs if a[:2] == [str(EXE), "stop"]] == [[str(EXE), "stop", lauf.sitzung.split("-")[0]]]
    assert status.lies(root, WID)["anzeige"] == "abgebrochen (Notaus)"
    assert launch.notaus_alle(root, exe=EXE, run=welt.run) == 0     # beendete werden nicht noch einmal angefasst


def test_notaus_im_selben_prozess_beendet_das_fenster(root):
    welt = Welt(root)
    lauf = starte(root, welt)
    getoetet = []
    assert launch.notaus_alle(root, exe=EXE, run=welt.run, kill=getoetet.append) == 1
    assert getoetet == [lauf.proc.pid] and lauf.beendet.is_set()


def test_cli_kill_ruft_den_werkstatt_notaus(monkeypatch, tmp_path):
    from kushim import cli
    from kushim.safety import killswitch
    gesehen = []
    monkeypatch.setattr(launch, "notaus_alle", lambda r: gesehen.append(r) or 0)
    monkeypatch.setattr(killswitch, "trigger", lambda r: gesehen.append("trigger"))
    assert cli.main(["kill"]) == 0
    assert gesehen[0] == "trigger" and len(gesehen) == 2


# --- Notaus-Lücke: Fenster aus pid.json beenden, wenn der startende Prozess weg ist (2026-11-25) ------------------------

START_ZEIT = 134_000_000_000_000_000


class Prozesse:
    """Fake für `prozess_info`: pid -> (Name, Startzeit) oder None; zählt die Abfragen. `kill` beendet den Fake-Prozess."""

    def __init__(self, **tabelle):
        self.tabelle = {4242: ("cmd.exe", START_ZEIT), **{int(k[1:]): v for k, v in tabelle.items()}}
        self.fragen, self.getoetet = [], []

    def __call__(self, pid):
        self.fragen.append(pid)
        return self.tabelle.get(pid)

    def kill(self, pid):
        self.getoetet.append(pid)
        self.tabelle.pop(pid, None)


def test_start_legt_pid_json_mit_name_und_startzeit_an(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    daten = json.loads(launch.pid_pfad(root, WID).read_text(encoding="utf-8"))
    assert daten == {"version": 1, "pid": 4242, "name": "cmd.exe", "start": START_ZEIT}
    assert launch.lies_pid(root, WID) == daten


@pytest.mark.parametrize("info", [lambda pid: None, lambda pid: ("python.exe", START_ZEIT), lambda pid: ("cmd.exe", 0),
                                  lambda pid: 1 / 0])
def test_keine_pid_json_ohne_passenden_fensterprozess(root, info):
    welt = Welt(root)
    lauf = starte(root, welt, info=info)                                # der Start selbst gelingt trotzdem
    assert lauf.proc is welt.procs[0] and not launch.pid_pfad(root, WID).exists()


def test_mit_ersatz_popen_ohne_info_keine_pid_json(root):
    welt = Welt(root)
    starte(root, welt)                                                  # Fake-Popen: nie echte Prozesse abfragen
    assert not launch.pid_pfad(root, WID).exists()


def test_notaus_aus_anderem_prozess_beendet_das_fenster_aus_pid_json(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    launch._LAEUFE.clear()                                              # der startende Prozess (samt Wächter) ist weg
    info = Prozesse()
    assert launch.notaus_alle(root, exe=EXE, run=welt.run, kill=info.kill, info=info) == 1
    assert info.getoetet == [4242] and info.fragen == [4242, 4242]      # vorher geprüft, danach: wirklich weg
    assert not launch.pid_pfad(root, WID).exists()
    assert status.lies(root, WID)["anzeige"] == "abgebrochen (Notaus)"
    assert launch.notaus_alle(root, exe=EXE, run=welt.run, kill=info.kill, info=info) == 0
    assert info.getoetet == [4242]                                      # nie zweimal


@pytest.mark.parametrize("jetzt", [
    ("cmd.exe", START_ZEIT + 1),                                        # PID wiederverwendet: anderer Start
    ("notepad.exe", START_ZEIT),                                        # anderer Prozess mit derselben PID
    None,                                                               # Prozess schon beendet
])
def test_notaus_beendet_keine_fremden_prozesse(root, jetzt):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    launch._LAEUFE.clear()
    getoetet = []
    launch.notaus_alle(root, exe=EXE, run=welt.run, kill=getoetet.append, info=lambda pid: jetzt)
    assert getoetet == [] and not launch.pid_pfad(root, WID).exists()
    assert status.lies(root, WID)["anzeige"] == "abgebrochen (Notaus)"      # die Sitzung stoppt trotzdem


@pytest.mark.parametrize("daten", [
    {"version": 1, "pid": 4242, "name": "explorer.exe", "start": START_ZEIT},
    {"version": 1, "pid": 4242, "name": "cmd.exe", "start": START_ZEIT, "extra": 1},
    {"version": 1, "pid": True, "name": "cmd.exe", "start": START_ZEIT},
    {"version": 1, "pid": 0, "name": "cmd.exe", "start": START_ZEIT},
    {"version": 1, "pid": 4242, "name": "cmd.exe", "start": "1"},
    {"version": 2, "pid": 4242, "name": "cmd.exe", "start": START_ZEIT},
    {"version": 1.0, "pid": 4242, "name": "cmd.exe", "start": START_ZEIT},
    {"version": True, "pid": 4242, "name": "cmd.exe", "start": START_ZEIT},
    {"version": 1, "pid": 4242.0, "name": "cmd.exe", "start": START_ZEIT},
    {"version": 1, "pid": 4242, "name": "cmd.exe", "start": -1},
    "kaputt",
])
def test_manipulierte_pid_json_beendet_nichts(root, daten):
    welt = Welt(root)
    starte(root, welt)
    launch._LAEUFE.clear()
    launch.pid_pfad(root, WID).write_text(json.dumps(daten), encoding="utf-8")
    getoetet, info = [], Prozesse(p4242=("explorer.exe", START_ZEIT))
    launch.notaus_alle(root, exe=EXE, run=welt.run, kill=getoetet.append, info=info)
    assert getoetet == [] and info.fragen == []


def test_offenes_fenster_nach_dem_merge_schliesst_der_notaus_auch(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    status.setze(root, WID, "gemergt", 10, 0, notaus=False)
    launch._LAEUFE.clear()
    info = Prozesse()
    assert launch.notaus_alle(root, exe=EXE, run=welt.run, kill=info.kill, info=info) == 1
    assert info.getoetet == [4242] and status.lies(root, WID)["phase"] == "gemergt"   # Stand bleibt „gemergt“
    # claude stop unabhängig von der Phase (eine Werkstatt könnte ihre Phase fälschen)
    assert len([a for a, kw in welt.runs if a[:2] == [str(EXE), "stop"]]) == 1


def test_abbrechen_aus_anderem_prozess_beendet_das_fenster_aus_pid_json(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    launch._LAEUFE.clear()
    getoetet = []
    assert launch.abbrechen(root, WID, exe=EXE, run=welt.run, kill=getoetet.append, info=Prozesse())
    assert getoetet == [4242] and status.lies(root, WID)["grund"] == "nutzer"


def test_notaus_alle_wirft_nie(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    launch._LAEUFE.clear()

    def kaputt(pid):
        raise OSError("weg")
    assert launch.notaus_alle(root, exe=EXE, run=welt.run, kill=kaputt, info=kaputt) == 1


@pytest.mark.skipif(os.name != "nt", reason="nur Windows")
def test_prozess_info_liest_nur_und_kennt_den_eigenen_prozess():
    name, start = launch.prozess_info(os.getpid())
    assert name.endswith(".exe") and start > 0
    assert launch.prozess_info(os.getpid()) == (name, start)               # gleiche Startzeit bei jeder Abfrage
    for falsch in (0, -1, True, 2 ** 40, "4242"):
        assert launch.prozess_info(falsch) is None


# --- Nachprüfung 2026-11-27: Einstellungen pro Start, feste Befehle, Aufräumen, Notaus --------------------------------

def test_einstellungen_pro_start_absolut_schreibgeschuetzt_und_ohne_platzhalter(root):
    welt = Welt(root)
    starte(root, welt)
    pfad = root / "run" / "werkstatt" / WID / "settings.json"
    (argv, kw), = welt.popen
    assert argv[argv.index("--settings") + 1] == str(pfad)
    text = pfad.read_text(encoding="utf-8")
    daten = json.loads(text)
    assert "{{" not in text and "../../.." not in json.dumps([daten["permissions"]["allow"], daten["hooks"]])
    basis = str(root).replace("\\", "/")
    # Sperren mit dem relativen Hauptordner gelten zusätzlich mit dem absoluten Pfad
    assert "Bash(git -C ../../.. push *)" in daten["permissions"]["deny"]
    assert f"Bash(git -C {basis} push *)" in daten["permissions"]["deny"]
    py, befehl = f"{basis}/.venv/Scripts/python.exe" if os.name == "nt" else f"{basis}/.venv/bin/python", \
        f"{basis}/src/kushim/werkstatt/befehl.py"
    allow = daten["permissions"]["allow"]
    assert f"Bash({py} -I {befehl} status {WID} plan)" in allow
    assert f"Bash({py} -I {befehl} schutz master werkstatt/{WID})" in allow
    assert f"Bash(git -C {basis} status)" in allow
    ohne_basis = [r.replace(basis, "") for r in allow]                     # tmp_path selbst enthält „pytest“
    assert not any("*" in r for r in allow) and not any("pytest" in r or "npm" in r for r in ohne_basis)
    assert daten["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == f"{py} -I {basis}/src/kushim/werkstatt/hook.py {WID}"
    assert daten["permissions"]["disableBypassPermissionsMode"] == "disable"
    deny = daten["permissions"]["deny"]
    wt = launch.posix_absolut(root / ".claude" / "worktrees" / f"werkstatt-{WID}")
    assert f"Edit(/{wt}/src/kushim/safety/**)" in deny and f"Read(/{wt}/run/**)" in deny
    assert "Edit(/src/kushim/safety/**)" in deny and "mcp__*" in deny
    if os.name == "nt":
        with pytest.raises(PermissionError):
            pfad.write_text("{}", encoding="utf-8")                        # schreibgeschützt
    # die Vorlage bleibt unverändert
    assert json.loads((root / ".claude" / "werkstatt-settings.json").read_text(encoding="utf-8")) == \
        json.loads((REPO / ".claude" / "werkstatt-settings.json").read_text(encoding="utf-8"))


def test_feste_befehle_stehen_im_worktree(root):
    welt = Welt(root)
    starte(root, welt)
    ziel = root / ".claude" / "worktrees" / f"werkstatt-{WID}" / ".werkstatt" / "befehle.json"
    daten = json.loads(ziel.read_text(encoding="utf-8"))
    basis = str(root).replace("\\", "/")
    assert daten == launch.befehle(root, WID)
    assert daten["stand"]["plan"].endswith(f"/src/kushim/werkstatt/befehl.py status {WID} plan")
    assert daten["merge"].startswith(f"git -C {basis} merge --no-ff <SHA der Spitze> -m ")
    assert "../" not in json.dumps(daten)
    from kushim.werkstatt import hook
    wt = str(root / ".claude" / "worktrees" / f"werkstatt-{WID}")
    sha = "a" * 40
    for befehl in (*daten["stand"].values(), daten["stand_fehler"], daten["stand_gemergt"], daten["schutz"],
                   daten["tests_python"], daten["haupt_status"], daten["haupt_branch"], daten["spitze"],
                   daten["merge_commit"], daten["stand_mit_tests"].replace("<N>", "3"),
                   daten["tests_python_auswahl"].replace("<datei>", "test_lorenz"),
                   *[b.replace("<relative Pfade>", "src/kushim/stage/x.py").replace("<Nachricht>", "Lorenz")
                     .replace("<Pfad>", "src/kushim/stage/x.py") for b in daten["git_im_worktree"]]):
        assert hook.pruefe(befehl, wt, root, WID, "Bash") == ("frei", ""), befehl    # der Hook lässt sie durch
    assert hook.pruefe(daten["merge"].replace("<SHA der Spitze>", sha).replace("<kurzer Titel>", "Lorenz"), wt, root, WID,
                       "Bash") == ("merge", sha)
    assert hook.pruefe(daten["revert"].replace("<SHA des Merge-Commits>", sha), wt, root, WID, "Bash") == ("revert", sha)
    assert hook.pruefe("cd ui", wt, root, WID, "Bash") == ("frei", "")
    for befehl in daten["tests_ui"][1:3]:
        assert hook.pruefe(befehl, wt + "/ui", root, WID, "Bash") == ("frei", "")


@pytest.mark.parametrize("aendern", [
    lambda d: d["permissions"]["allow"].append("Bash(git add *)"),
    lambda d: d["permissions"].pop("disableBypassPermissionsMode"),
    lambda d: d.pop("hooks"),
    lambda d: d["hooks"]["PreToolUse"][0].update(matcher="Edit"),
    lambda d: d["permissions"]["deny"].remove("mcp__*"),
])
def test_vorlage_ohne_hook_oder_mit_wildcards_startet_nichts(root, aendern):
    pfad = root / ".claude" / "werkstatt-settings.json"
    daten = json.loads(pfad.read_text(encoding="utf-8"))
    aendern(daten)
    pfad.write_text(json.dumps(daten), encoding="utf-8")
    welt = Welt(root)
    with pytest.raises(launch.StartFehler) as e:
        starte(root, welt)
    assert e.value.code == "settings" and welt.popen == [] and welt.git == []


def test_notaus_waehrend_der_vorbereitung_raeumt_worktree_und_branch_auf(root):
    welt = Welt(root)
    aufrufe = []

    def run(argv, **kw):
        if "remove" in argv or "-D" in argv:
            aufrufe.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        return welt.run(argv, **kw)
    antworten = iter([False, True])
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=run, git=GIT, pruefer=Pruefer(),
                     waechter=False, notaus=lambda r: next(antworten))
    assert e.value.code == "notaus" and welt.popen == []
    ziel = root / ".claude" / "worktrees" / f"werkstatt-{WID}"
    basis = [GIT, "-C", str(root), "-c", "core.fsmonitor=false", "-c", "core.hooksPath="]
    assert aufrufe == [[*basis, "worktree", "remove", "--force", str(ziel)], [*basis, "branch", "-D", f"werkstatt/{WID}"]]


def test_pid_json_bleibt_solange_der_prozess_noch_laeuft(root):
    welt = Welt(root)
    starte(root, welt, info=Prozesse())
    launch._LAEUFE.clear()
    zaeh = Prozesse()                                                     # kill wirkt nicht: der Prozess läuft weiter
    assert launch.beende_fenster_aus_datei(root, WID, info=zaeh, kill=lambda pid: None)
    assert launch.pid_pfad(root, WID).exists()
    assert launch.beende_fenster_aus_datei(root, WID, info=zaeh, kill=zaeh.kill)     # jetzt weg: Datei entfernt
    assert not launch.pid_pfad(root, WID).exists()


def test_werkstatt_umgebung_ohne_git_variablen(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "C:/anderswo/.git")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    env = launch.werkstatt_env()
    assert not any(k.upper().startswith("GIT_") and k != "GIT_TERMINAL_PROMPT" for k in env)
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_kein_chrome_in_der_befehlszeile(root):
    argv = launch.claude_argv(EXE, root, WID, launch.mcp_pfad(root, WID), "12345678-1234-1234-1234-123456789abc")
    assert "--no-chrome" in argv and "--chrome" not in argv


def test_notaus_im_hintergrund_wirft_nie_und_ruft_notaus_alle(tmp_path):
    gesehen = []
    launch.notaus_im_hintergrund(tmp_path, alle=lambda r: gesehen.append(r) or 1).join(5)
    assert gesehen == [Path(tmp_path)]

    def kaputt(r):
        raise RuntimeError("x")
    launch.notaus_im_hintergrund(tmp_path, alle=kaputt).join(5)                      # kein Fehler nach außen


def test_api_notaus_beendet_auch_die_werkstatt(monkeypatch, tmp_path):
    from kushim.api import setup_api
    gesehen = []
    monkeypatch.setattr(launch, "notaus_im_hintergrund", lambda r: gesehen.append(r))
    setup_api.werkstatt_notaus(tmp_path)
    assert gesehen == [tmp_path]
    src = Path(setup_api.__file__).read_text(encoding="utf-8")
    kill = src[src.index("    def kill("):src.index("    def resume(")]
    assert kill.index("killswitch.trigger(root)") < kill.index("werkstatt_notaus(root)")


def test_killswitch_im_sprachprozess_beendet_auch_die_werkstatt(monkeypatch, tmp_path):
    from kushim import cli
    from kushim.safety import killswitch
    gesehen = []
    monkeypatch.setattr(launch, "notaus_im_hintergrund", lambda r: gesehen.append(r))
    ks = killswitch.KillSwitch(tmp_path, [cli._werkstatt_notaus_aktion(tmp_path)])
    ks.fire()
    assert gesehen == [tmp_path]
    ks2 = killswitch.KillSwitch(tmp_path, [cli._werkstatt_notaus_aktion(tmp_path)])
    assert ks2.poll() and gesehen == [tmp_path, tmp_path]                   # auch über poll (Marke von außen)
    src = Path(cli.__file__).read_text(encoding="utf-8")
    assert "kill.actions.append(_werkstatt_notaus_aktion(root))" in src


# --- Nachprüfung 2 (2026-11-27): Werkzeugliste, Pflicht-Sperren, Hook-Selbsttest, Umgebung ------------------------------

def test_feste_werkzeugliste_und_pflicht_sperren(root):
    argv = launch.claude_argv(EXE, root, WID, launch.mcp_pfad(root, WID), "12345678-1234-1234-1234-123456789abc")
    assert argv[argv.index("--tools") + 1] == "Read,Edit,Write,Glob,Grep,Bash,PowerShell,Task,Skill,ToolSearch"
    gesperrt = argv[argv.index("--disallowedTools") + 1:argv.index("--tools")]
    for w in ("Monitor", "RemoteTrigger", "PushNotification", "CronCreate", "CronDelete", "CronList", "ScheduleWakeup",
              "SendMessage", "ListAgents", "EnterWorktree", "ExitWorktree", "NotebookEdit", "PowerShell(pwsh:*)",
              "PowerShell(powershell:*)", "PowerShell(cmd:*)"):
        assert w in gesperrt, w
    basis = launch.posix_absolut(root)
    assert f"Edit(/{basis}/run/werkstatt/**)" in gesperrt and f"Write(/{basis}/run/werkstatt/**)" in gesperrt
    assert all(" " not in r for r in gesperrt)                              # nichts, was die Liste zerlegt


@pytest.mark.parametrize("aendern", [
    lambda a: [x for x in a if x != "--disallowedTools"],
    lambda a: [x for x in a if x != "Monitor"],
    lambda a: [x for x in a if not x.startswith("Read(//")],
    lambda a: [x for x in a if x not in ("--tools", launch.WERKZEUGE)],
    lambda a: [("Read,Bash" if x == launch.WERKZEUGE else x) for x in a],
    lambda a: [x for x in a if x != "--no-chrome"],
    lambda a: [x for x in a if x != "--strict-mcp-config"],
    lambda a: [*a[:-1], "--dangerously-skip-permissions", a[-1]],
    lambda a: [*a[:-1], "--allowedTools", "Bash", a[-1]],
])
def test_ohne_pflicht_sperren_kein_start(root, aendern):
    argv = launch.claude_argv(EXE, root, WID, launch.mcp_pfad(root, WID), "12345678-1234-1234-1234-123456789abc")
    launch.pruefe_argv(argv, root, WID)
    with pytest.raises(launch.StartFehler) as e:
        launch.pruefe_argv(aendern(argv), root, WID)
    assert e.value.code == "argv"


def test_relative_sperren_auch_absolut_und_lauf_ordner_gesperrt(root):
    welt = Welt(root)
    starte(root, welt)
    deny = json.loads((root / "run" / "werkstatt" / WID / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    wt = launch.posix_absolut(root / ".claude" / "worktrees" / f"werkstatt-{WID}")
    basis = launch.posix_absolut(root)
    assert "Edit(.werkstatt/**)" in deny and f"Edit(/{wt}/.werkstatt/**)" in deny
    assert f"Edit(/{wt}/src/kushim/werkstatt/**)" in deny and f"Read(/{wt}/run/**)" in deny
    assert f"Edit(/{basis}/run/werkstatt/**)" in deny and f"Write(/{basis}/run/werkstatt/**)" in deny
    for w in ("Monitor", "SendMessage", "NotebookEdit", "PowerShell(pwsh *)", "PowerShell(cmd *)", "mcp__*"):
        assert w in deny, w


class HookRun:
    """Fake für den Selbsttest: Rückgabe je Probe (harmlos, Umleitung, WebFetch)."""

    def __init__(self, codes=(0, 2, 2)):
        self.codes, self.aufrufe = list(codes), []

    def __call__(self, argv, **kw):
        self.aufrufe.append((list(argv), kw))
        return subprocess.CompletedProcess(argv, self.codes[len(self.aufrufe) - 1], stdout=b"", stderr=b"")


def _haupt_dateien(root):
    f = launch.feste_pfade(root)
    for k in ("PY", "HOOK"):
        Path(f[k]).parent.mkdir(parents=True, exist_ok=True)
        Path(f[k]).write_text("", encoding="utf-8")
    return f


def test_hook_selbsttest_prueft_dateien_und_beide_richtungen(root, tmp_path):
    wt = root / ".claude" / "worktrees" / f"werkstatt-{WID}"
    wt.mkdir(parents=True)
    with pytest.raises(launch.StartFehler) as e:
        launch.hook_selbsttest(root, WID, wt, run=HookRun())                 # PY und HOOK fehlen
    assert e.value.code == "hook"
    f = _haupt_dateien(root)
    lauf = HookRun()
    launch.hook_selbsttest(root, WID, wt, run=lauf)
    assert [a[0] for a in lauf.aufrufe] == [[f["PY"], "-I", f["HOOK"], WID]] * 3
    eingaben = [json.loads(kw["input"]) for _, kw in lauf.aufrufe]
    assert eingaben[0]["tool_input"]["command"] == "git status" and eingaben[1]["tool_input"]["command"] == "git status > x.txt"
    assert eingaben[2]["tool_name"] == "WebFetch"
    assert all(kw["shell"] is False and kw["timeout"] for _, kw in lauf.aufrufe)
    for codes in ((2, 2, 2), (0, 0, 2), (0, 2, 0), (1, 2, 2)):
        with pytest.raises(launch.StartFehler):
            launch.hook_selbsttest(root, WID, wt, run=HookRun(codes))


def test_ohne_funktionierenden_hook_kein_fenster_und_aufgeraeumt(root):
    welt = Welt(root)
    aufrufe = []

    def run(argv, **kw):
        if "remove" in argv or "-D" in argv:
            aufrufe.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")
        return welt.run(argv, **kw)

    def kaputt(r, w, wt):
        raise launch.StartFehler("hook")
    with pytest.raises(launch.StartFehler) as e:
        launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt.start, run=run, git=GIT, pruefer=Pruefer(),
                     waechter=False, notaus=lambda r: False, hook_test=kaputt)
    assert e.value.code == "hook" and welt.popen == [] and len(aufrufe) == 2
    gesehen = []
    welt2 = Welt(root)
    launch._LAEUFE.clear()
    (root / "run" / "werkstatt" / WID / "status.json").unlink(missing_ok=True)
    shutil.rmtree(root / ".claude" / "worktrees", ignore_errors=True)
    launch.start(root, WID, lambda i: HASH, exe=EXE, popen=welt2.start, run=welt2.run, git=GIT, pruefer=Pruefer(),
                 waechter=False, notaus=lambda r: False, hook_test=lambda r, w, wt: gesehen.append(wt))
    assert gesehen == [root / ".claude" / "worktrees" / f"werkstatt-{WID}"] and len(welt2.popen) == 1


def test_echter_start_macht_den_selbsttest_immer(monkeypatch):
    """Mit dem echten Popen ist der Selbsttest nicht abschaltbar (nur Quelltext; es wird nichts gestartet)."""
    src = Path(launch.__file__).read_text(encoding="utf-8")
    assert "if hook_test is None and popen is subprocess.Popen:" in src


def test_werkstatt_umgebung_ohne_claude_und_anthropic_variablen(monkeypatch):
    for k, v in {"CLAUDECODE": "1", "CLAUDE_CODE_SIMPLE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_SESSION_ID": "x",
                 "CLAUDE_CODE_SESSION_ACCESS_TOKEN": "x", "ANTHROPIC_BASE_URL": "http://x", "ANTHROPIC_API_KEY": "x",
                 "CLAUDE_CODE_OAUTH_TOKEN": "anmeldung"}.items():
        monkeypatch.setenv(k, v)
    env = launch.werkstatt_env()
    namen = {k.upper() for k in env}
    for weg in ("CLAUDECODE", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_SESSION_ID",
                "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"):
        assert weg not in namen, weg
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "anmeldung"                    # die Anmeldung bleibt (wie channel/launch.py)
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert {k for k in namen if k.startswith(("CLAUDE", "ANTHROPIC"))} == {
        "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF"}


# --- Nachprüfung 3 (2026-11-27): .claude in jeder Tiefe, Benutzer-Konfiguration, strengere Befehlszeile ------------------

def _glob_regex(muster):
    """Grobe gitignore-Deutung von `**` und `*` (nur für diese Probe)."""
    import re as _re
    teile = _re.split(r"(\*\*/|\*\*|\*)", muster)
    ersatz = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    return _re.compile("".join(ersatz.get(t, _re.escape(t)) for t in teile))


def test_claude_ordner_in_jeder_tiefe_nur_innerhalb_des_worktrees(root):
    welt = Welt(root)
    starte(root, welt)
    deny = json.loads((root / "run" / "werkstatt" / WID / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    wt = launch.posix_absolut(root / ".claude" / "worktrees" / f"werkstatt-{WID}")
    for w in ("Edit", "Write"):
        assert f"{w}(/{wt}/**/.claude/**)" in deny
    assert "Edit(**/.claude/**)" not in deny                                  # keine Regel mit unklarer Wurzel
    regel = _glob_regex(f"/{wt}/**/.claude/**")
    for gesperrt in (f"/{wt}/.claude/settings.json", f"/{wt}/src/.claude/x.md", f"/{wt}/ui/a/.claude/b/c.json"):
        assert regel.fullmatch(gesperrt), gesperrt
    for frei in (f"/{wt}/src/kushim/stage/x.py", f"/{wt}/ui/src/components/X.tsx", f"/{wt}/tests/test_x.py"):
        assert not regel.fullmatch(frei), frei                                # die Arbeit im Worktree bleibt möglich


def test_benutzer_konfiguration_gesperrt(root, monkeypatch, tmp_path):
    heim = tmp_path / "heim"
    heim.mkdir()
    monkeypatch.setattr(launch.Path, "home", classmethod(lambda cls: heim))
    welt = Welt(root)
    starte(root, welt)
    deny = json.loads((root / "run" / "werkstatt" / WID / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    basis = launch.posix_absolut(heim)
    for p in (".gitconfig", ".config/git/**", ".bashrc", ".bash_profile", ".profile", "Documents/WindowsPowerShell/**",
              "Documents/PowerShell/**", ".npmrc", ".claude/**"):
        for w in ("Edit", "Write"):
            assert f"{w}(~/{p})" in deny and f"{w}(/{basis}/{p})" in deny, (w, p)
    for p in (".npmrc", ".claude/**", ".gitconfig"):
        assert f"Read(~/{p})" in deny and f"Read(/{basis}/{p})" in deny


@pytest.mark.parametrize("aendern", [
    lambda a, r: [("plan" if x == "default" else x) for x in a],
    lambda a, r: [("project,user" if x == "project" else x) for x in a],
    lambda a, r: [(str(r / ".claude" / "werkstatt-settings.json") if x.endswith("settings.json") else x) for x in a],
    lambda a, r: [(str(r / "mcp.json") if x.endswith("mcp-leer.json") else x) for x in a],
    lambda a, r: [*a[:-1], "--allowedTools=Bash", a[-1]],
    lambda a, r: [*a[:-1], "--allowed-tools", "Bash", a[-1]],
    lambda a, r: [*a[:-1], "--settings=x.json", a[-1]],
    lambda a, r: [*a[:-1], "--permission-mode", "default", a[-1]],                # doppelt
])
def test_befehlszeile_mit_festem_modus_einstellungen_und_quellen(root, aendern):
    argv = launch.claude_argv(EXE, root, WID, launch.mcp_pfad(root, WID), "12345678-1234-1234-1234-123456789abc")
    with pytest.raises(launch.StartFehler) as e:
        launch.pruefe_argv(aendern(argv, root), root, WID)
    assert e.value.code == "argv"


def test_ui_tests_nur_ueber_powershell_vermerkt(root):
    daten = launch.befehle(root, WID)
    assert "PowerShell" in daten["tests_ui_werkzeug"] and daten["tests_ui"] == ["cd ui", "npm test", "npm run build", "cd .."]
    skill = (REPO / ".claude" / "skills" / "kushim-werkstatt" / "SKILL.md").read_text(encoding="utf-8")
    assert "nur im PowerShell-Werkzeug" in skill
