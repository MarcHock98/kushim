"""Sperre der Werkzeuge des Kanals nutzer für Unter-Agenten (PreToolUse-Hook der kushim-Claude-Sitzung).

Eingetragen nur in die pro Start erzeugte `run/kushim-hooks.json` (`launch.write_hook_settings`, `--settings`) mit dem matcher
`mcp__nutzer__.*`, in Exec-Form ohne Shell:
    {"type": "command", "command": "<kushims python.exe>", "args": ["-I", "<absoluter Pfad zu dieser Datei>"], "timeout": 5}
Hintergrund: `--allowedTools` gibt `mcp__nutzer__sprich|zeige|entwickle` ohne Rückfrage frei, auch für Unter-Agenten. Die lesen
fremden Text (Dateien, Mails, Webseiten); eingeschleuster Text darf so nie direkt zum Nutzer sprechen oder etwas zeigen.

Laut Claude Code (im installierten Paket nachgesehen) enthält die Hook-Eingabe das Feld `agent_id` nur, wenn der Hook aus einem
Unter-Agenten heraus feuert; im Hauptfaden fehlt es (`agent_type` allein sagt das nicht).

Verhalten:
- Eingabe ist ein JSON-Objekt und `agent_id` fehlt (oder ist None bzw. leer): still, Exit 0 (Claude Code entscheidet wie sonst).
- In jedem anderen Fall (`agent_id` vorhanden, kein JSON, kein Objekt, Eingabe zu lang, Ausnahme, Zeitüberschreitung): der feste
  Satz SPERRSATZ auf stderr und Exit 2 (Claude Code blockiert den Aufruf und gibt den Satz dem Agenten).
- Schreibt NIE etwas auf stdout (stdout gleich am Anfang nach devnull) und kann deshalb nie etwas erlauben.

Regeln: nur Standardbibliothek, importiert kein `kushim`-Paket (Start mit `-I`). Hartes Zeitlimit ZEITLIMIT_S, danach Exit 2.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from typing import Any

MAX_EINGABE = 4 * 1024 * 1024
ZEITLIMIT_S = 2.0
SPERRSATZ = "Unter-Agenten dürfen die Werkzeuge des Kanals nutzer nicht benutzen. Gib dein Ergebnis als Text zurück."
ERLAUBT, GESPERRT = 0, 2


def entscheide(eingabe: bytes) -> int:
    """0 nur für ein JSON-Objekt ohne (oder mit leerem) `agent_id`, sonst 2. Wirft nie."""
    try:
        if not isinstance(eingabe, (bytes, bytearray)) or len(eingabe) > MAX_EINGABE:
            return GESPERRT
        data: Any = json.loads(bytes(eingabe).decode("utf-8"))
        if not isinstance(data, dict):
            return GESPERRT
        agent_id = data.get("agent_id")
        if agent_id is None or agent_id == "":
            return ERLAUBT
        return GESPERRT
    except Exception:                               # noqa: BLE001 (im Zweifel sperren)
        return GESPERRT


def _sperren() -> None:
    try:
        os.write(2, (SPERRSATZ + "\n").encode("utf-8"))     # immer UTF-8, unabhängig von der Konsolen-Codepage
    except Exception:                               # noqa: BLE001
        pass
    os._exit(GESPERRT)


def main() -> int:
    try:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")    # nie Text auf stdout: nichts kann je etwas erlauben
    except Exception:                               # noqa: BLE001
        os._exit(GESPERRT)
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)            # auch die Datei-Ebene von stdout
    except Exception:                               # noqa: BLE001
        os._exit(GESPERRT)
    try:
        uhr = threading.Timer(ZEITLIMIT_S, _sperren)
        uhr.daemon = True
        uhr.start()
    except Exception:                               # noqa: BLE001
        _sperren()
    try:
        code = entscheide(sys.stdin.buffer.read(MAX_EINGABE + 1))
    except Exception:                               # noqa: BLE001
        code = GESPERRT
    if code == ERLAUBT:
        os._exit(ERLAUBT)
    _sperren()
    return GESPERRT


if __name__ == "__main__":
    try:
        main()
    finally:
        os._exit(GESPERRT)                          # jeder unerwartete Weg endet gesperrt
