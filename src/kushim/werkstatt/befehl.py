"""Die zwei festen Befehle der Werkstatt, immer mit dem Code des HAUPTordners (absoluter Pfad, `python -I`):

    <root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N] [--fehlgeschlagen N]
    <root>/.venv/Scripts/python.exe -I <root>/src/kushim/werkstatt/befehl.py schutz <base> <head>

`status` ist `kushim.werkstatt.status.main` (schreibt nur `run/werkstatt/<id>/status.json` im Hauptordner), `schutz` ist
`kushim.werkstatt.schutz.main --repo <root>` (nur lesend). `-I` lädt weder PYTHONPATH noch den aktuellen Ordner: der Code
des Worktrees kommt hier nie zum Zug. Die genauen Befehle für einen Start stehen in `.werkstatt/befehle.json` im Worktree.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):                       # als Skript: Paket aus dem Hauptordner laden
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

HILFE = ("Aufruf: python -I <root>/src/kushim/werkstatt/befehl.py status <id> <phase> [--bestanden N] [--fehlgeschlagen N]\n"
         "       python -I <root>/src/kushim/werkstatt/befehl.py schutz <base> <head>")


def haupt_wurzel() -> Path:
    return Path(__file__).resolve().parents[3]


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("status", "schutz"):
        print(HILFE)
        return 2
    if argv[0] == "status":
        from kushim.werkstatt import status
        return status.main(argv[1:])
    from kushim.werkstatt import schutz
    if any(a.startswith("-") for a in argv[1:]):
        print(HILFE)
        return 2
    return schutz.main(["--repo", str(haupt_wurzel()), *argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
