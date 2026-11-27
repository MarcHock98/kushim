"""PreToolUse-Hook der Werkstatt: prüft JEDEN Bash- und PowerShell-Befehl im Fenster „kushim-Werkstatt“, bevor er läuft.

Eingetragen in die pro Start erzeugte `run/werkstatt/<id>/settings.json` (Vorlage `.claude/werkstatt-settings.json`):
    {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell",
                               "hooks": [{"type": "command", "command": "<root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/hook.py <id>"}]}]}}
Claude Code gibt die Anfrage als JSON auf stdin (`tool_name`, `tool_input.command`, `cwd`). Rückgabe 0: weiter wie sonst
(die Freigaberegeln und der Freigabedialog entscheiden). Rückgabe 2: der Befehl wird blockiert, stderr geht an Claude.
Läuft nur lokal, nur mit der Standardbibliothek und dem Code des HAUPTordners (absoluter Pfad, `python -I`: kein PYTHONPATH,
kein Benutzer-site, kein aktueller Ordner). Liegt unter `src/kushim/werkstatt/` (geschützt). Im Zweifel: blockieren.

Abgelehnt wird, wenn
- eine Umleitung, Pipe oder ein Unterbefehl vorkommt (`>`, `<`, `|`, `` ` ``, `$`), auch in Anführungszeichen, oder Klammern;
- eine Option nach `--output`/`--outp…`, `-o`, `--no-index`, `-F`, `--file`, `--template`, `--pathspec-from-file`,
  `--basetemp`, `--junitxml`, `--log-file`, `--cache-dir`, `-c` oder `--config` aussieht (lange Optionen auch abgekürzt
  bzw. verlängert, kurze auch in Gruppen wie `-qo`), oder eine Variablenzuweisung `NAME=…`;
- ein Pfad außerhalb des Worktrees angesprochen wird (absolut, `..`, `~`), außer genau in den festen Befehlen von kushim:
  `git -C <root> status | branch --show-current | log -1 --format=%H master | merge --no-ff werkstatt/<id> -m <Text> |
  revert --no-edit -m 1 HEAD`, `<python des Hauptordners> -m pytest …` und `<python> -I <root>/src/kushim/werkstatt/befehl.py
  status|schutz …`.
Vor jedem Befehl mit `merge` läuft die Schutzprüfung `master..werkstatt/<id>` (Code des Hauptordners); bei ABGELEHNT wird
blockiert. Bei OK merkt sich kushim die Stände in `run/werkstatt/<id>/merge.json` (für die Prüfung von „gemergt“).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

if __package__ in (None, ""):                       # als Skript (`python -I …/hook.py`): Paket aus dem Hauptordner laden
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ID = re.compile(r"[a-z0-9]{8,16}")
MAX_EINGABE = 1 << 20
MAX_BEFEHL = 8192
WERKZEUGE = ("Bash", "PowerShell")
ZEICHEN = (">", "<", "|", "`", "$")                 # Umleitung, Pipe, Unterbefehl, Variablen
LANG = ("output", "no-index", "file", "template", "pathspec-from-file", "basetemp", "junitxml", "log-file", "cache-dir",
        "config")
KURZ = frozenset("oFc")
# PowerShell-Parameter (Groß geschrieben, mehrere Buchstaben): diese Namen und Abkürzungen davon sind verboten.
PS_LANG = ("outfile", "filepath", "file", "command", "encodedcommand", "configurationname", "output")
PS_BEFEHLE = frozenset({"invoke-expression", "iex", "start-process", "saps", "start", "invoke-command", "icm",
                        "invoke-item", "ii", "new-psdrive", "set-alias", "new-alias"})
TRENNER = frozenset({";", "&", "&&"})
ZUWEISUNG = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
LAUFWERK = re.compile(r"[A-Za-z]:")
GIT = ("git", "git.exe")


class Abgelehnt(Exception):
    """Fester Grund (nie der Befehl selbst)."""


# --- Pfade ----------------------------------------------------------------------------------------------------------

def _windows_pfad(text: str) -> str:
    """`/c/Users/x` (Git Bash) -> `C:/Users/x`; sonst unverändert."""
    m = re.match(r"^/([A-Za-z])(/|$)", text)
    return f"{m.group(1).upper()}:/{text[3:]}" if m and os.name == "nt" else text


def _absolut(text: str, cwd: str) -> str:
    p = _windows_pfad(text.replace("\\", "/"))
    if p.startswith("~"):
        p = os.path.expanduser(p)
    p = p if os.path.isabs(p) or LAUFWERK.match(p) else os.path.join(cwd, p)
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _innerhalb(pfad: str, ordner: str) -> bool:
    try:
        return os.path.commonpath([pfad, ordner]) == ordner
    except ValueError:                               # anderes Laufwerk
        return False


def _ist_pfadartig(text: str) -> bool:
    return ("/" in text or "\\" in text or text.startswith("~") or text.startswith("..") or bool(LAUFWERK.match(text)))


def _gleich(text: str, ziel: Path, cwd: str) -> bool:
    return _ist_pfadartig(text) and _absolut(text, cwd) == os.path.normcase(os.path.realpath(str(ziel)))


# --- Zerlegen -------------------------------------------------------------------------------------------------------

def zerlege(befehl: str, werkzeug: str) -> list[list[str]]:
    """Einfache Befehle (getrennt an `;`, `&`, `&&`, Zeilenumbrüchen) als Wortlisten. Wirft Abgelehnt."""
    if not isinstance(befehl, str) or not befehl.strip() or len(befehl) > MAX_BEFEHL:
        raise Abgelehnt("befehl_form")
    if any(z in befehl for z in ZEICHEN):
        raise Abgelehnt("umleitung")                 # >, >>, <, |, `, $( … ), $VAR – auch in Anführungszeichen
    if any(ord(c) < 0x20 and c not in "\t\r\n" for c in befehl):
        raise Abgelehnt("steuerzeichen")
    text = befehl.replace("\r", "\n").replace("\n", " ; ")
    if werkzeug == "PowerShell":
        text = text.replace("\\", "/")               # in PowerShell ist `\` nur Pfadtrenner, kein Escape
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        woerter = list(lexer)
    except ValueError:
        raise Abgelehnt("anfuehrungszeichen") from None
    befehle, aktuell = [], []
    for w in woerter:
        if w in TRENNER:
            if aktuell:
                befehle.append(aktuell)
            aktuell = []
            continue
        if w and all(c in "();<>|&" for c in w):
            raise Abgelehnt("klammern")              # Unterschalen, unbekannte Verknüpfungen
        aktuell.append(w)
    if aktuell:
        befehle.append(aktuell)
    if not befehle:
        raise Abgelehnt("befehl_form")
    return befehle


# --- Optionen -------------------------------------------------------------------------------------------------------

def _lang_verboten(name: str, verboten: tuple[str, ...]) -> bool:
    name = name.lower()
    return bool(name) and any((len(name) >= 2 and v.startswith(name)) or name.startswith(v) for v in verboten)


def pruefe_wort(wort: str, werkzeug: str) -> None:
    """Optionen und Zuweisungen eines Wortes. Wirft Abgelehnt."""
    if ZUWEISUNG.match(wort):
        raise Abgelehnt("zuweisung")                 # NAME=wert (Umgebung, git-Konfiguration über GIT_CONFIG_*)
    if wort.startswith("--"):
        if _lang_verboten(wort[2:].split("=", 1)[0], LANG):
            raise Abgelehnt("option")
        return
    if not wort.startswith("-") or len(wort) < 2:
        return
    koerper = wort[1:]
    if werkzeug == "PowerShell" and len(koerper) >= 3 and koerper[0].isupper() and koerper.isalpha():
        if _lang_verboten(koerper, PS_LANG):
            raise Abgelehnt("option")
        return
    if not koerper[0].isalpha():
        return                                       # -20, -1 …
    gruppe = re.match(r"[A-Za-z]+", koerper).group(0)
    if any(c in KURZ for c in gruppe):
        raise Abgelehnt("option")                    # -o, -F, -c, auch in Gruppen (-qo) und mit angehängtem Wert (-ofile)


# --- Feste Befehle von kushim ------------------------------------------------------------------------------------------

def _python(root: Path) -> tuple[Path, ...]:
    ordner = root / ".venv" / "Scripts"
    return (ordner / "python.exe", ordner / "python", root / ".venv" / "bin" / "python")


def befehl_pfad(root: Path) -> Path:
    return root / "src" / "kushim" / "werkstatt" / "befehl.py"


def _haupt_git(woerter: list[str], wid: str) -> bool:
    """Feste Befehle im Hauptordner (nach `git -C <root>`)."""
    rest = woerter[3:]
    fest = (["status"], ["branch", "--show-current"], ["log", "-1", "--format=%H", "master"],
            ["revert", "--no-edit", "-m", "1", "HEAD"])
    if rest in fest:
        return True
    return (len(rest) == 5 and rest[:4] == ["merge", "--no-ff", f"werkstatt/{wid}", "-m"] and bool(rest[4].strip())
            and not rest[4].startswith("-"))


def pruefe_einfach(woerter: list[str], cwd: str, root: Path, wid: str, werkzeug: str) -> str:
    """Prüft einen einfachen Befehl. Gibt die Art zurück ("haupt_merge", "haupt", "frei"). Wirft Abgelehnt."""
    worktree = os.path.normcase(os.path.realpath(str(root / ".claude" / "worktrees" / f"werkstatt-{wid}")))
    if woerter[0].lower() in PS_BEFEHLE:
        raise Abgelehnt("befehl")
    if woerter[0].lower() in GIT and len(woerter) >= 3 and woerter[1] == "-C" and _gleich(woerter[2], root, cwd):
        if not _haupt_git(woerter, wid):
            raise Abgelehnt("hauptordner")           # im Hauptordner nur die festen Befehle
        return "haupt_merge" if woerter[3] == "merge" else "haupt"
    pruefen = list(woerter)
    if any(_gleich(woerter[0], p, cwd) for p in _python(root)):
        if woerter[1:3] == ["-m", "pytest"]:
            pruefen = woerter[3:]
        elif len(woerter) >= 4 and woerter[1] == "-I" and _gleich(woerter[2], befehl_pfad(root), cwd) \
                and woerter[3] in ("status", "schutz"):
            pruefen = woerter[4:]
        else:
            raise Abgelehnt("python")                # das Python des Hauptordners nur für pytest und die festen Befehle
    for wort in pruefen:
        pruefe_wort(wort, werkzeug)
        for teil in (wort, wort.split("=", 1)[1] if "=" in wort else ""):
            if teil and (_ist_pfadartig(teil) or teil == "..") and not _innerhalb(_absolut(teil, cwd), worktree):
                raise Abgelehnt("pfad")              # außerhalb des Worktrees
    return "frei"


def pruefe(befehl: str, cwd: str, root: Path, wid: str, werkzeug: str) -> tuple[bool, bool]:
    """(enthält merge, ist der feste Merge im Hauptordner). Wirft Abgelehnt."""
    if not ID.fullmatch(wid) or werkzeug not in WERKZEUGE:
        raise Abgelehnt("aufruf")
    root = Path(root).resolve()
    worktree = os.path.normcase(os.path.realpath(str(root / ".claude" / "worktrees" / f"werkstatt-{wid}")))
    if not isinstance(cwd, str) or not cwd or not _innerhalb(_absolut(cwd, worktree), worktree):
        raise Abgelehnt("arbeitsordner")
    cwd = _absolut(cwd, worktree)
    merge = haupt_merge = False
    for woerter in zerlege(befehl, werkzeug):
        art = pruefe_einfach(woerter, cwd, root, wid, werkzeug)
        if any(w.lower() == "merge" for w in woerter):
            merge = True
            haupt_merge = haupt_merge or art == "haupt_merge"
    return merge, haupt_merge


# --- Schutzprüfung vor dem Merge -------------------------------------------------------------------------------------

def schutz_vor_merge(root: Path, wid: str, merken: bool) -> list[str]:
    """Gründe der Schutzprüfung `master..werkstatt/<id>` (leer = OK). Bei OK und `merken`: Stände nach merge.json."""
    from kushim.werkstatt import schutz, status
    ergebnis = schutz.pruefe_commits(root, "master", f"werkstatt/{wid}")
    if not ergebnis.ok:
        return [str(g) for g in ergebnis.gruende] or ["ABGELEHNT"]
    if merken:
        programm = schutz._git_programm()
        alt = schutz._commit(programm, Path(root), "master") if programm else None
        spitze = schutz._commit(programm, Path(root), f"werkstatt/{wid}") if programm else None
        if not alt or not spitze:
            return [schutz.GIT_FEHLER]
        ziel = status.ordner(root, wid) / "merge.json"
        ziel.parent.mkdir(parents=True, exist_ok=True)
        tmp = ziel.with_name("merge.json.tmp")
        tmp.write_text(json.dumps({"version": 1, "alter_master": alt, "branch": spitze}), encoding="utf-8")
        os.replace(tmp, ziel)
    return []


# --- Einstieg -------------------------------------------------------------------------------------------------------

def haupt_wurzel() -> Path:
    return Path(__file__).resolve().parents[3]


def main(argv: list[str], eingabe: TextIO | None = None, fehler: TextIO | None = None, root: Path | None = None,
         schutz_pruefung: Callable[[Path, str, bool], list[str]] = schutz_vor_merge) -> int:
    eingabe = sys.stdin if eingabe is None else eingabe
    fehler = sys.stderr if fehler is None else fehler

    def ablehnen(grund: str) -> int:
        fehler.write(f"kushim-Werkstatt: blockiert ({grund}). Dieser Befehl ist in der Werkstatt nicht erlaubt; "
                     "nimm einen festen Befehl aus .werkstatt/befehle.json oder frag den Nutzer im Fenster.\n")
        return 2

    try:
        if len(argv) != 1 or not ID.fullmatch(argv[0]):
            return ablehnen("aufruf")
        wid = argv[0]
        root = Path(root or haupt_wurzel()).resolve()
        roh = eingabe.read(MAX_EINGABE + 1)
        if len(roh) > MAX_EINGABE:
            return ablehnen("eingabe")
        data: Any = json.loads(roh)
        if not isinstance(data, dict):
            return ablehnen("eingabe")
        werkzeug = data.get("tool_name")
        if werkzeug not in WERKZEUGE:
            return 0                                 # andere Werkzeuge prüfen die Freigaberegeln
        tool_input = data.get("tool_input")
        befehl = tool_input.get("command") if isinstance(tool_input, dict) else None
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else os.getcwd()
        try:
            merge, haupt_merge = pruefe(befehl, cwd, root, wid, werkzeug)
        except Abgelehnt as e:
            return ablehnen(str(e))
        if merge:
            gruende = schutz_pruefung(root, wid, haupt_merge)
            if gruende:
                fehler.write("kushim-Werkstatt: Schutzprüfung ABGELEHNT, kein Merge:\n" + "\n".join(gruende[:50]) + "\n")
                return 2
        return 0
    except Exception:                                # noqa: BLE001 (fail-closed: im Zweifel blockieren)
        return ablehnen("hook_fehler")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
