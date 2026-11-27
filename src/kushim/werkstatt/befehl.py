"""Die zwei festen Befehle der Werkstatt, immer mit dem Code des HAUPTordners (absoluter Pfad, `python -I`):

    <root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N] [--fehlgeschlagen N]
    <root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/befehl.py schutz <base> <head>

`status` ist `status.main` (schreibt nur `run/werkstatt/<id>/status.json` im Hauptordner), `schutz` ist
`schutz.main --repo <root>` (nur lesend). Per Pfad gestartet lädt diese Datei nur die Standardbibliothek und ihre
Nachbardateien in src/kushim/werkstatt/ (geschützt), nie `kushim/__init__.py` oder andere Teile von kushim; `-I` lädt
weder PYTHONPATH noch den aktuellen Ordner. Die genauen Befehle stehen in `.werkstatt/befehle.json` im Worktree.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

if __package__ in (None, ""):                       # als Skript per Pfad: nur die Nachbardateien (werkstatt/)
    sys.path.insert(0, str(Path(__file__).resolve().parent))

HILFE = ("Aufruf: python -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N] [--fehlgeschlagen N]\n"
         "       python -I <root>/src/kushim/werkstatt/befehl.py schutz <base> <head>")
NACHBARN = ("status", "schutz")


def _geschwister(name: str):
    if name not in NACHBARN:
        raise ImportError(name)
    return importlib.import_module(f"{__package__}.{name}" if __package__ else name)


def haupt_wurzel() -> Path:
    return Path(__file__).resolve().parents[3]


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("status", "schutz"):
        print(HILFE)
        return 2
    if argv[0] == "status":
        return _geschwister("status").main(argv[1:])
    if any(a.startswith("-") for a in argv[1:]):
        print(HILFE)
        return 2
    return _geschwister("schutz").main(["--repo", str(haupt_wurzel()), *argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
