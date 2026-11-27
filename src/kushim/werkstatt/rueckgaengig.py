"""Merge einer Werkstatt rückgängig machen: `git revert -m 1 <merge>` im Hauptordner, nur nach Bestätigung im Terminal.

Gesucht wird der Merge-Commit auf master (erste Eltern-Linie), dessen zweiter Elternteil die Spitze von `werkstatt/<id>` ist.
Voraussetzungen: Hauptordner auf master, keine Änderungen an verfolgten Dateien. Alles als git-Argumentliste, verstecktes
Fenster, Zeitlimit. Ohne ausdrückliches „ja“ im Terminal passiert nichts.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..procflags import hidden
from .launch import GIT_TIMEOUT_S, MASTER, StartFehler, _git_env, branch, git_programm, pruefe_id

_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class RevertFehler(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Merge:
    sha: str
    titel: str


def _git(git: str, root: Path, args: list[str], run: Callable[..., Any]) -> tuple[int, str]:
    # ohne System-Konfiguration (GIT_CONFIG_NOSYSTEM): core.autocrlf unter Windows selbst setzen, sonst gälten alle
    # Dateien mit CRLF als geändert ("nicht_sauber")
    crlf = ["-c", "core.autocrlf=true"] if os.name == "nt" else []
    befehl = [git, "-C", str(root), "-c", "core.hooksPath=", "-c", "core.fsmonitor=false", *crlf, "-c", "core.quotepath=false",
              *args]
    try:
        r = run(befehl, capture_output=True, timeout=GIT_TIMEOUT_S, check=False, shell=False, env=_git_env(), **hidden())
    except (OSError, subprocess.SubprocessError):
        raise RevertFehler("git") from None
    out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
    return r.returncode, out


def _anzeige(text: str) -> str:
    s = "".join(c if c.isprintable() else "?" for c in text.strip())
    return s if len(s) <= 100 else s[:97] + "..."


def finde_merge(root: Path, wid: str, run: Callable[..., Any] = subprocess.run, git: str | None = None) -> Merge:
    wid = pruefe_id(wid)
    git = git or git_programm()
    if git is None:
        raise RevertFehler("git")
    code, spitze = _git(git, root, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"refs/heads/{branch(wid)}^{{commit}}"], run)
    spitze = spitze.strip()
    if code != 0 or not _SHA.fullmatch(spitze):
        raise RevertFehler("kein_branch")
    code, log = _git(git, root, ["log", "--first-parent", "--merges", "--format=%H %P", MASTER, "--"], run)
    if code != 0:
        raise RevertFehler("git")
    for zeile in log.splitlines():
        teile = zeile.split()
        if len(teile) >= 3 and _SHA.fullmatch(teile[0]) and teile[2] == spitze:
            code, titel = _git(git, root, ["log", "-1", "--format=%s", teile[0], "--"], run)
            return Merge(teile[0], _anzeige(titel) if code == 0 else "")
    raise RevertFehler("kein_merge")


def rueckgaengig(root: Path, wid: str, bestaetige: Callable[[str], bool], run: Callable[..., Any] = subprocess.run,
                 git: str | None = None, ausgabe: Callable[[str], None] = print) -> str:
    """Revert-Commit des Werkstatt-Merges, nur wenn `bestaetige(frage)` True liefert. Gibt den Revert-SHA zurück."""
    root = Path(root).resolve()
    try:
        wid = pruefe_id(wid)
    except StartFehler:
        raise RevertFehler("bad_id") from None
    git = git or git_programm()
    if git is None:
        raise RevertFehler("git")
    code, kopf = _git(git, root, ["symbolic-ref", "--quiet", "--short", "HEAD"], run)
    if code != 0 or kopf.strip() != MASTER:
        raise RevertFehler("nicht_master")
    code, offen = _git(git, root, ["status", "--porcelain", "--untracked-files=no"], run)
    if code != 0 or offen.strip():
        raise RevertFehler("nicht_sauber")
    merge = finde_merge(root, wid, run, git)
    ausgabe(f"Merge der Werkstatt {wid}: {merge.sha[:12]} {merge.titel}")
    if not bestaetige(f"Diesen Merge mit einem Revert-Commit auf master rückgängig machen? Zum Bestätigen 'ja' tippen: "):
        raise RevertFehler("nicht_bestaetigt")
    code, _ = _git(git, root, ["revert", "--no-edit", "-m", "1", merge.sha], run)
    if code != 0:
        raise RevertFehler("revert")
    code, neu = _git(git, root, ["rev-parse", "--verify", "HEAD"], run)
    return neu.strip() if code == 0 else ""
