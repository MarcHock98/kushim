"""API-Typ `agents.get`: Unter-Agenten der kushim-Claude-Sitzung für die Agenten-Übersicht (nur lesen, nur im Speicher).

Läuft mit `kushim talk --ui`. Anfrage {"since": N} (N = Änderungsnummer `rev`, ganze Zahl >= 0). Antwort:
    {"ok": true, "lauf": "<16 Hex>", "agents": [{"id": str, "rev": int, "aufgabe": str, "typ": str, "modell": str,
                             "status": "laeuft"|"fertig"|"fehler"|"abgebrochen", "start_ts": float, "ende_ts": float|null}],
     "last": int, "laufend": [str, ...]}
`agents` sind die Einträge mit `rev > since`. `last` ist immer die höchste `rev` des Boards jetzt (0, wenn leer), unabhängig
von `since`: Ist `since` größer als `last` oder wechselt `lauf` (neu je Sprachprozess), hat der Sprachdienst neu begonnen.
`laufend` sind die ids aller Einträge mit Status `laeuft` (höchstens 50). Ein Agent kommt erneut, wenn sich sein Status ändert; die UI führt
nach `id` zusammen. `id` ist eine laufende Nummer des Sprachprozesses als Text ("1", "2", ...; `^[1-9][0-9]{0,8}$`), nicht
die Kennung von Claude Code. Alle Texte sind Anzeigetext, nie HTML oder Anweisung. Bei Notaus werden laufende Agenten als
`abgebrochen` gemeldet (Quelle `voice/agents.py`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..safety import killswitch
from ..voice.agents import AgentBoard
from .protocol import ApiCore, ApiError


def register_agents(core: ApiCore, board: AgentBoard, root: Path | None = None) -> None:
    def get(payload: dict[str, Any]) -> dict[str, Any]:
        since = payload.get("since", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ApiError("bad_request")
        board.poll()
        if root is not None and killswitch.is_triggered(root):
            board.abort_all()
        return board.snapshot(since)

    core.register("agents.get", get)
