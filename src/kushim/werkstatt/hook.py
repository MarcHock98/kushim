"""PreToolUse-Hook der Werkstatt: eine strenge ERLAUBT-Liste für jeden Werkzeugaufruf im Fenster „kushim-Werkstatt“.

Eingetragen in die pro Start erzeugte `run/werkstatt/<id>/settings.json` (Vorlage `.claude/werkstatt-settings.json`):
    {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command",
        "command": "<root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/hook.py <id>"}]}]}}
Claude Code gibt die Anfrage als JSON auf stdin (`tool_name`, `tool_input.command`, `cwd`). Rückgabe 0: weiter wie sonst
(Freigaberegeln und Freigabedialog entscheiden; Tests fragen immer). Rückgabe 2: blockiert, stderr geht an Claude.
Fail-closed: alles, was nicht GENAU einer Form unten entspricht, und jeder Fehler ergibt 2. Nur Standardbibliothek und der
Code des HAUPTordners (absoluter Pfad, `python -I`). Eingabewörter werden rein lexikalisch geprüft: kein `realpath`, kein
`open`, kein Dateisystem- oder Netzzugriff mit Text aus der Eingabe. Liegt unter `src/kushim/werkstatt/` (geschützt).

Lädt nichts außerhalb von src/kushim/werkstatt/ (Nachprüfung H1): per Pfad gestartet nur die Standardbibliothek und die
Nachbardateien `schutz.py` und `status.py`, nie `kushim/__init__.py`; alle Importe laufen in `main` unter `try` (Fehler: 2).

Werkzeuge: Read, Edit, Write, Glob, Grep, ToolSearch, Task/Agent, TaskStop, TodoWrite, AskUserQuestion, ReportFindings gehen
weiter (die Sperrregeln gelten); Skill nur `kushim-werkstatt`; Bash und PowerShell nur nach der Liste unten; jedes andere: 2.

Vorprüfung jedes Befehls: nur druckbares ASCII, keines von `{ } [ ] ( ) $ ` | < > ; & * ? ~ % !`, kein `::`, unter Bash
kein `\\`, unter PowerShell kein `,`; höchstens ein Paar gleicher Anführungszeichen um ein ganzes Wort; kein Wort beginnt
mit `//`, keines trägt ein Provider-Präfix (`Env:`, `FileSystem:` …). Texte nach `-m` nur aus `[A-Za-z0-9 ._:/-]`.

Erlaubte Formen (Wörter wie mit shlex zerlegt; <ROOT>, <PY>, <BEFEHL> genau die absoluten Pfade des Hauptordners):
 1. im Worktree: `git status|diff|log|show|add|restore …` mit festen Optionen je Unterbefehl und nur rein relativen Pfaden
    außerhalb geschützter Bereiche; `git commit -m <Text>`; `git switch werkstatt/<id>`; `git branch --show-current`.
    Keine globalen git-Optionen vor dem Unterbefehl.
 2. `git -C <ROOT> status`, `git -C <ROOT> branch --show-current`.
 3. `git -C <ROOT> merge --no-ff <SHA> -m <Text>`: SHA (40 Zeichen) = aktuelle Spitze von werkstatt/<id> und die
    Schutzprüfung master..SHA ist OK, im Hauptordner ist master ausgecheckt und der Arbeitsbaum sauber (prüft der Hook
    selbst, alle git-Aufrufe zusammen höchstens MERGE_FRIST_S, merkt sich die Stände in merge.json).
 4. `git -C <ROOT> revert --no-edit -m 1 <SHA>`: SHA ist genau der Merge aus merge.json (Eltern = alter master, Branch).
 5. `<PY> -m pytest [-q] [-x] [tests/…]`.
 6. im Ordner `ui`: `npm test`, `npm run build`.
 7. `<PY> -I <BEFEHL> status <id> <phase> [--bestanden N --fehlgeschlagen N]`, `<PY> -I <BEFEHL> schutz master werkstatt/<id>`
    (nur die eigene id).
 8. `cd ui` im Worktree, `cd ..` in `ui` (der Arbeitsordner für 6).
"""
from __future__ import annotations

import importlib
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any, TextIO

if __package__ in (None, ""):                       # als Skript per Pfad (`python -I …/hook.py`): nur die Nachbardateien
    sys.path.insert(0, str(Path(__file__).resolve().parent))

NACHBARN = ("schutz", "status")
_MODULE: dict[str, Any] = {}


def _geschwister(name: str) -> Any:
    """`schutz` oder `status` aus src/kushim/werkstatt/ (im Paket oder als Nachbardatei). Nie etwas anderes."""
    if name not in NACHBARN:
        raise ImportError(name)
    if name not in _MODULE:
        _MODULE[name] = importlib.import_module(f"{__package__}.{name}" if __package__ else name)
    return _MODULE[name]


def _schutz() -> Any:
    return _geschwister("schutz")


def _status() -> Any:
    return _geschwister("status")

ID = re.compile(r"[a-z0-9]{8,16}")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_EINGABE = 1 << 20
MAX_BEFEHL = 2000
MAX_TEXT = 300
SHELLS = ("Bash", "PowerShell")
SICHER = frozenset({"Read", "Edit", "Write", "Glob", "Grep", "ToolSearch", "Task", "Agent", "TaskStop", "TodoWrite",
                    "AskUserQuestion", "ReportFindings"})
SKILL = "kushim-werkstatt"                          # der einzige Skill, den die Werkstatt aufrufen darf
TEXT = re.compile(r"[A-Za-z0-9 ._:/-]+")             # Nachrichten nach -m: feste Zeichenklasse (Nachprüfung M1)
MERGE_FRIST_S = 90.0                                # alle git-Aufrufe der Merge-Prüfung zusammen (Hook-Limit 120 s)
VERBOTEN = frozenset("{}[]()$`|<>;&*?~%!")
PROVIDER = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]+:")
REL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]*")
ZAHL = re.compile(r"[0-9]{1,7}")

# Unterbefehl -> erlaubte Optionen (alles andere: blockiert)
GIT_OPTIONEN = {
    "status": frozenset({"--short", "-s"}),
    "diff": frozenset({"--stat", "--name-only", "--name-status", "--cached"}),
    "log": frozenset({"--oneline", "--stat"}),
    "show": frozenset({"--stat", "--name-only", "--oneline"}),
    "add": frozenset(),
    "restore": frozenset({"--staged"}),
}
MIT_PFAD = frozenset({"add", "restore"})            # mindestens ein Pfad


class Abgelehnt(Exception):
    """Fester Grund (nie Text aus der Eingabe)."""


# --- lexikalische Hilfen ------------------------------------------------------------------------------------------------

def norm(pfad: str) -> str:
    """Rein lexikalisch: `\\` -> `/`, `/c/x` -> `c:/x`, doppelte `/` bleiben (und passen damit nie), ohne `/` am Ende, klein."""
    s = pfad.replace("\\", "/")
    m = re.match(r"^/([A-Za-z])(/|$)", s)
    if m:
        s = f"{m.group(1)}:/{s[3:]}"
    return s.rstrip("/").lower()


def _haupt(root: Path) -> dict[str, Any]:
    r = norm(str(root))
    return {"root": r, "py": {f"{r}/.venv/scripts/python.exe", f"{r}/.venv/scripts/python", f"{r}/.venv/bin/python"},
            "befehl": f"{r}/src/kushim/werkstatt/befehl.py", "wt": f"{r}/.claude/worktrees/werkstatt-"}


def _rel_ok(pfad: str) -> bool:
    """Rein relativ (kein `..`, kein Laufwerk, kein führendes `/` oder `-`), nicht in einem geschützten Bereich."""
    if not REL.fullmatch(pfad) or "//" in pfad or ":" in pfad:
        return False
    teile = [t for t in pfad.split("/") if t != ""]
    if not teile or any(t in (".", "..") for t in teile):
        return False
    schluessel, auffaellig = _schutz()._normiere(pfad.rstrip("/"))
    return not auffaellig and not _schutz().ist_geschuetzt(schluessel)


def _text_ok(text: str) -> bool:
    return bool(text.strip()) and len(text) <= MAX_TEXT and not text.startswith("-") and bool(TEXT.fullmatch(text))


def vorpruefung(befehl: Any, werkzeug: str) -> list[str]:
    """Zeichen- und Wortprüfung, dann die Wörter. Wirft Abgelehnt."""
    if not isinstance(befehl, str) or not befehl.strip() or len(befehl) > MAX_BEFEHL:
        raise Abgelehnt("befehl_form")
    if any(not 0x20 <= ord(c) <= 0x7E for c in befehl):
        raise Abgelehnt("zeichen")                   # Nicht-ASCII (typografische Zeichen, Vollbreite), Steuerzeichen, Umbruch
    if any(c in VERBOTEN for c in befehl) or "::" in befehl or (werkzeug == "PowerShell" and "," in befehl):
        raise Abgelehnt("zeichen")
    zeichen = [i for i, c in enumerate(befehl) if c in "\"'"]
    if zeichen:                                      # höchstens ein Paar gleicher Anführungszeichen um ein ganzes Wort
        if len(zeichen) != 2:
            raise Abgelehnt("anfuehrungszeichen")
        a, b = zeichen
        if befehl[a] != befehl[b] or b == a + 1 or a == 0 or befehl[a - 1] != " " \
                or (b + 1 < len(befehl) and befehl[b + 1] != " "):
            raise Abgelehnt("anfuehrungszeichen")
    if "\\" in befehl:
        if werkzeug != "PowerShell":
            raise Abgelehnt("zeichen")               # unter Bash wäre `\` ein Escape
        befehl = befehl.replace("\\", "/")           # unter PowerShell nur Pfadtrenner
    lexer = shlex.shlex(befehl, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        woerter = list(lexer)
    except ValueError:
        raise Abgelehnt("anfuehrungszeichen") from None
    if not woerter:
        raise Abgelehnt("befehl_form")
    return woerter


def _wort_ok(wort: str) -> None:
    """Für jedes Wort außer einem Nachrichtentext: kein `//` am Anfang, kein Provider-Präfix."""
    if wort.startswith("//") or PROVIDER.match(wort):
        raise Abgelehnt("wort")


# --- Formen ---------------------------------------------------------------------------------------------------------

def _git_worktree(w: list[str], wid: str) -> None:
    sub, rest = w[1], w[2:]
    for x in rest if sub not in ("commit",) else rest[:1]:
        _wort_ok(x)
    if sub == "commit":
        if len(rest) == 2 and rest[0] == "-m" and _text_ok(rest[1]):
            return
        raise Abgelehnt("git_commit")
    if sub == "switch":
        if rest == [f"werkstatt/{wid}"]:
            return
        raise Abgelehnt("git_switch")
    if sub == "branch":
        if rest == ["--show-current"]:
            return
        raise Abgelehnt("git_branch")
    if sub not in GIT_OPTIONEN:
        raise Abgelehnt("git_unterbefehl")
    pfade, nur_pfade, i = 0, False, 0
    while i < len(rest):
        x = rest[i]
        if not nur_pfade and x == "--":
            nur_pfade = True
        elif not nur_pfade and x in GIT_OPTIONEN[sub]:
            pass
        elif not nur_pfade and sub == "log" and x == "-n" and i + 1 < len(rest) and ZAHL.fullmatch(rest[i + 1]):
            i += 1
        elif not nur_pfade and sub == "log" and re.fullmatch(r"-[0-9]{1,5}", x):
            pass
        elif not x.startswith("-") and _rel_ok(x):
            pfade += 1
        else:
            raise Abgelehnt("git_argument")
        i += 1
    if sub in MIT_PFAD and pfade == 0:
        raise Abgelehnt("git_argument")


def pruefe(befehl: Any, cwd: Any, root: Path, wid: str, werkzeug: str) -> tuple[str, str]:
    """Gibt (art, sha) zurück: ("frei", ""), ("merge", sha) oder ("revert", sha). Wirft Abgelehnt."""
    if not ID.fullmatch(wid) or werkzeug not in SHELLS:
        raise Abgelehnt("aufruf")
    h = _haupt(root)
    wt = h["wt"] + wid
    if not isinstance(cwd, str) or not cwd or cwd.startswith(("//", "\\\\")) or any(not 0x20 <= ord(c) <= 0x7E for c in cwd):
        raise Abgelehnt("arbeitsordner")
    ort = norm(cwd)
    if ort not in (wt, wt + "/ui"):
        raise Abgelehnt("arbeitsordner")
    w = vorpruefung(befehl, werkzeug)
    kopf = w[0].lower() if not w[0].startswith("//") else ""

    if kopf in ("git", "git.exe"):
        if len(w) >= 4 and w[1] == "-C":
            _wort_ok(w[2])
            if norm(w[2]) != h["root"]:
                raise Abgelehnt("git_ordner")
            rest = w[3:]
            if rest in (["status"], ["branch", "--show-current"]):
                return "frei", ""
            if len(rest) == 5 and rest[:2] == ["merge", "--no-ff"] and SHA.fullmatch(rest[2]) and rest[3] == "-m" \
                    and _text_ok(rest[4]):
                return "merge", rest[2]
            if len(rest) == 5 and rest[:4] == ["revert", "--no-edit", "-m", "1"] and SHA.fullmatch(rest[4]):
                return "revert", rest[4]
            raise Abgelehnt("hauptordner")
        if ort != wt or len(w) < 2 or w[1].startswith("-"):
            raise Abgelehnt("git_global")            # keine globalen Optionen (-P, -c, --no-pager …)
        _git_worktree(w, wid)
        return "frei", ""

    if kopf == "npm":
        if ort == wt + "/ui" and w[1:] in (["test"], ["run", "build"]):
            return "frei", ""
        raise Abgelehnt("npm")

    if kopf == "cd":
        if (ort == wt and w[1:] == ["ui"]) or (ort == wt + "/ui" and w[1:] == [".."]):
            return "frei", ""
        raise Abgelehnt("cd")

    for x in w:
        _wort_ok(x)
    if norm(w[0]) in h["py"]:
        if ort != wt:
            raise Abgelehnt("arbeitsordner")
        if w[1:3] == ["-m", "pytest"]:
            gesehen: set[str] = set()
            for x in w[3:]:
                if x in ("-q", "-x") and x not in gesehen:
                    gesehen.add(x)
                elif (x == "tests" or x.startswith("tests/")) and _rel_ok(x):
                    pass
                else:
                    raise Abgelehnt("pytest")
            return "frei", ""
        if len(w) >= 4 and w[1] == "-I" and norm(w[2]) == h["befehl"]:
            rest = w[3:]
            if rest == ["schutz", "master", f"werkstatt/{wid}"]:
                return "frei", ""
            if len(rest) >= 3 and rest[0] == "status" and rest[1] == wid and rest[2] in _status().PHASEN:
                zahlen = rest[3:]
                if not zahlen or (len(zahlen) == 4 and zahlen[0] == "--bestanden" and ZAHL.fullmatch(zahlen[1])
                                  and zahlen[2] == "--fehlgeschlagen" and ZAHL.fullmatch(zahlen[3])):
                    return "frei", ""
            raise Abgelehnt("befehl")
        raise Abgelehnt("python")
    raise Abgelehnt("unbekannt")


# --- Prüfungen mit git (nur lesend, nur für die festen Formen 3 und 4) ------------------------------------------------------

class GitLeser:
    """Nur lesende git-Abfragen über den Leser der Schutzprüfung (Argumentliste, kein Shell). Alle Aufrufe zusammen
    höchstens `frist_s` Sekunden (jeder einzelne höchstens die Restzeit)."""

    def __init__(self, root: Path, frist_s: float = MERGE_FRIST_S, uhr: Any = time.monotonic):
        self.root, self.uhr = Path(root), uhr
        self.ende = uhr() + frist_s
        self.programm = _schutz()._git_programm()

    def rest(self) -> float:
        return self.ende - self.uhr()

    def _mit_frist(self, fn: Any, *args: Any) -> Any:
        if self.rest() <= 0:
            raise RuntimeError("frist")
        return _schutz().mit_frist(self.rest, fn, *args)

    def commit(self, ref: str) -> str | None:
        return self._mit_frist(_schutz()._commit, self.programm, self.root, ref) if self.programm else None

    def schutz(self, base: str, head: str) -> list[str]:
        e = self._mit_frist(_schutz().pruefe_commits, self.root, base, head)
        return [] if e.ok else ([str(g) for g in e.gruende] or ["ABGELEHNT"])

    def _ausgabe(self, args: list[str]) -> str | None:
        if not self.programm:
            return None
        try:
            _, out = self._mit_frist(_schutz()._git, self.programm, self.root, args)
        except RuntimeError:
            return None
        return out.decode("utf-8", "replace")

    def kopf(self) -> str | None:
        out = self._ausgabe(["symbolic-ref", "--quiet", "--short", "HEAD"])
        return None if out is None else out.strip()

    def sauber(self) -> bool:
        # Der Leser lädt die System-Konfiguration nicht (GIT_CONFIG_NOSYSTEM); unter Windows steht core.autocrlf dort.
        # Ohne sie gälten alle Dateien mit CRLF im Arbeitsbaum als geändert.
        crlf = ["-c", "core.autocrlf=true"] if os.name == "nt" else []
        out = self._ausgabe([*crlf, "status", "--porcelain", "--untracked-files=no"])
        return out is not None and out.strip() == ""


def pruefe_merge(root: Path, wid: str, sha: str, repo: Any) -> list[str]:
    """Gründe gegen den Merge (leer = OK). Bei OK: merge.json = {alter master, sha}."""
    if repo.kopf() != "master" or not repo.sauber():
        return ["MERGE_HAUPTORDNER (master nicht ausgecheckt oder Arbeitsbaum nicht sauber)"]
    spitze = repo.commit(f"refs/heads/werkstatt/{wid}")
    if spitze is None or spitze != sha:
        return ["MERGE_HASH (nicht die aktuelle Spitze von werkstatt/" + wid + ")"]
    gruende = repo.schutz("master", sha)
    if gruende:
        return gruende
    alt = repo.commit("master")
    if alt is None:
        return [_schutz().GIT_FEHLER]
    ziel = _status().ordner(root, wid) / _status().MERGE_DATEI
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(_status().MERGE_DATEI + ".tmp")
    tmp.write_text(json.dumps({"version": 1, "alter_master": alt, "branch": sha}), encoding="utf-8")
    os.replace(tmp, ziel)
    return []


def pruefe_revert(root: Path, wid: str, sha: str, repo: Any) -> list[str]:
    """Nur der Merge dieser Werkstatt: erster Elternteil = alter master, zweiter = gemerkter Branch-Stand."""
    daten = _status().lies_merge(root, wid)
    if daten is None:
        return ["REVERT_KEIN_MERGE"]
    if repo.commit(f"{sha}^1") != daten["alter_master"] or repo.commit(f"{sha}^2") != daten["branch"]:
        return ["REVERT_FREMD"]
    return []


# --- Einstieg -------------------------------------------------------------------------------------------------------

def haupt_wurzel() -> Path:
    return Path(__file__).resolve().parents[3]


def main(argv: list[str], eingabe: TextIO | None = None, fehler: TextIO | None = None, root: Path | None = None,
         repo: Any = None) -> int:
    eingabe = sys.stdin if eingabe is None else eingabe
    fehler = sys.stderr if fehler is None else fehler

    def ablehnen(grund: str) -> int:
        fehler.write(f"kushim-Werkstatt: blockiert ({grund}). Erlaubt sind nur die festen Befehle aus "
                     ".werkstatt/befehle.json; für alles andere den Nutzer im Fenster fragen.\n")
        return 2

    try:
        if len(argv) != 1 or not ID.fullmatch(argv[0]):
            return ablehnen("aufruf")
        wid = argv[0]
        root = Path(root) if root is not None else haupt_wurzel()
        roh = eingabe.read(MAX_EINGABE + 1)
        if len(roh) > MAX_EINGABE:
            return ablehnen("eingabe")
        data: Any = json.loads(roh)
        if not isinstance(data, dict):
            return ablehnen("eingabe")
        _schutz(), _status()                          # alle Importe hier, unter try: ein Fehler ergibt 2
        werkzeug = data.get("tool_name")
        if werkzeug in SICHER:
            return 0                                 # Datei-Werkzeuge: die Sperrregeln entscheiden
        if werkzeug == "Skill":
            eingabe_skill = data.get("tool_input")
            if isinstance(eingabe_skill, dict) and eingabe_skill.get("skill") == SKILL:
                return 0
            return ablehnen("skill")
        if werkzeug not in SHELLS:
            return ablehnen("werkzeug")              # unbekannte oder ausführende Werkzeuge
        tool_input = data.get("tool_input")
        befehl = tool_input.get("command") if isinstance(tool_input, dict) else None
        try:
            art, sha = pruefe(befehl, data.get("cwd"), root, wid, werkzeug)
        except Abgelehnt as e:
            return ablehnen(str(e))
        if art in ("merge", "revert"):
            leser = repo if repo is not None else GitLeser(root)
            gruende = (pruefe_merge if art == "merge" else pruefe_revert)(root, wid, sha, leser)
            if gruende:
                fehler.write(f"kushim-Werkstatt: {art} blockiert (Schutzprüfung):\n" + "\n".join(gruende[:50]) + "\n")
                return 2
        return 0
    except Exception:                                # noqa: BLE001 (fail-closed)
        return ablehnen("hook_fehler")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
