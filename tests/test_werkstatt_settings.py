"""`.claude/werkstatt-settings.json`: gültiges JSON, alle Sperrregeln aus dem Entwurf, Freigaben nur für feste Befehle.

Diese Datei ist selbst geschützt (`tests/test_werkstatt_*.py`).
"""
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATEI = REPO / ".claude" / "werkstatt-settings.json"
ENTWURF = REPO / "docs" / "werkstatt-sperrregeln.md"


def lade():
    return json.loads(DATEI.read_text(encoding="utf-8"))


def entwurf_deny():
    text = ENTWURF.read_text(encoding="utf-8")
    block = re.search(r"```json\s*\n(.*?)\n```", text, re.S).group(1)
    return json.loads(block)["permissions"]["deny"]


def test_gueltiges_json_mit_fester_form():
    data = lade()
    assert set(data) == {"enableAllProjectMcpServers", "permissions"}
    assert data["enableAllProjectMcpServers"] is False
    assert set(data["permissions"]) == {"defaultMode", "allow", "deny"}
    assert data["permissions"]["defaultMode"] == "default"
    for liste in (data["permissions"]["allow"], data["permissions"]["deny"]):
        assert all(isinstance(r, str) and r for r in liste) and len(liste) == len(set(liste))


def test_enthaelt_alle_deny_eintraege_aus_dem_entwurf():
    deny = set(lade()["permissions"]["deny"])
    fehlend = [r for r in entwurf_deny() if r not in deny]
    assert len(entwurf_deny()) >= 100 and not fehlend, fehlend


def test_jede_pfadregel_auch_relativ_zum_arbeitsordner():
    """In einer `--settings`-Datei gilt `/pfad` ab dem Ordner dieser Datei (.claude/), `pfad` ab dem Arbeitsordner (Worktree):
    darum steht jede `/`-Regel des Entwurfs zusätzlich ohne führenden Schrägstrich da."""
    deny = set(lade()["permissions"]["deny"])
    for r in entwurf_deny():
        m = re.fullmatch(r"(Read|Edit)\(/([^/].*)\)", r)
        if m:
            assert f"{m.group(1)}({m.group(2)})" in deny, r


def test_zusaetzliche_sperren():
    deny = set(lade()["permissions"]["deny"])
    for r in ("WebFetch", "WebSearch", "Bash(git push *)", "Bash(git stash)", "Bash(git stash *)", "Bash(npx *)",
              "Bash(git worktree *)", "Bash(git -C ../../.. push *)", "Bash(git -C ../../.. stash *)", "Bash(claude *)",
              "Bash(kushim *)", "Bash(gh *)", "Edit(.werkstatt/**)", "Edit(src/kushim/stage/auftrag.py)",
              "Edit(src/kushim/api/werkstatt_api.py)", "Edit(src/kushim/werkstatt/**)", "Edit(.claude/**)",
              "Read(run/**)", "PowerShell(Invoke-WebRequest *)"):
        assert r in deny, r


def test_allow_nur_feste_testbefehle_und_lesende_git_befehle():
    allow = lade()["permissions"]["allow"]
    py = "../../../.venv/Scripts/python"
    erlaubt = re.compile(
        r"(Bash|PowerShell)\((git (status|diff|log|show))( \*)?\)"
        r"|Bash\(git -C \.\./\.\./\.\. (status|log|diff)( \*)?\)|Bash\(git -C \.\./\.\./\.\. branch --show-current\)"
        r"|(Bash|PowerShell)\(git (switch -c|add|commit) \*\)"
        r"|Bash\((PYTHONPATH=src )?" + re.escape(py) + r" -m pytest( \*)?\)"
        r"|Bash\(\.venv/Scripts/python -m pytest \*\)"
        r"|PowerShell\((\.\.\\\.\.\\\.\.\\)?\.venv\\Scripts\\python(\.exe)? -m pytest( \*)?\)"
        r"|Bash\(PYTHONPATH=\.\./\.\./\.\./src " + re.escape(py) + r" -P -m kushim\.werkstatt\.(status|schutz) \*\)"
        r"|(Bash|PowerShell)\((cd ui|npm test|npm run test|npm run build)\)")
    fremd = [r for r in allow if not erlaubt.fullmatch(r)]
    assert not fremd, fremd
    # kein Merge, kein Push, keine Datei-Werkzeuge vorab erlaubt
    assert not any(w in r for r in allow for w in ("merge", "push", "revert", "Edit", "Write", "Read(", "WebFetch", "mcp__"))


def test_keine_freigabe_wird_von_einer_sperre_verdeckt_ausser_npx():
    """Sperren gehen vor Freigaben. `npx vitest run`/`npx tsc --noEmit` sind wegen `Bash(npx *)` aus dem Entwurf nicht
    freigegeben; stattdessen `npm test` (vitest run) und `npm run build` (tsc --noEmit && vite build)."""
    data = lade()["permissions"]
    allow, deny = data["allow"], data["deny"]
    assert not any("npx" in r for r in allow)
    for a in allow:
        werkzeug, befehl = re.fullmatch(r"(\w+)\((.*)\)", a).groups()
        for d in deny:
            m = re.fullmatch(r"(\w+)\((.*)\)", d)
            if not m or m.group(1) != werkzeug:
                continue
            muster = m.group(2)
            praefix = muster[:-2] if muster.endswith(" *") else muster
            assert not (befehl == muster or befehl.startswith(praefix + " ")), (a, d)


def test_die_datei_ist_geschuetzt_und_settings_json_unveraendert():
    from kushim.werkstatt import schutz
    assert schutz.ist_geschuetzt(schutz._normiere(".claude/werkstatt-settings.json")[0])
    projekt = json.loads((REPO / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert projekt == {"enableAllProjectMcpServers": False,
                       "permissions": {"deny": ["mcp__Slack", "mcp__Atlassian", "mcp__Trello", "mcp__Claude_Docs"]}}
