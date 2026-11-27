"""Werkstatt (Stufe 2): Claude Code erweitert kushim in einem sichtbaren Fenster, nur nach Freigabe.

Dieses Paket liegt selbst unter einem geschützten Pfad (`schutz.GESCHUETZTE_ORDNER`): ein Werkstatt-Zweig darf es nie ändern.
Teile: `schutz` (Schutzprüfung vor und nach dem Merge), `launch` (Fenster, Worktree, Notaus-Wächter), `status` (Anzeige),
`rueckgaengig` (Revert nur auf Bestätigung im Terminal).

Die Namen aus `schutz` werden erst beim ersten Zugriff geladen: So läuft `python -m kushim.werkstatt.schutz` ohne die Warnung,
das Modul sei schon geladen.
"""
from __future__ import annotations

from typing import Any

__all__ = ["Datei", "Ergebnis", "Grund", "pruefe", "pruefe_commits"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import schutz
        return getattr(schutz, name)
    raise AttributeError(name)
