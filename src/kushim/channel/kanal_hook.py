"""Sperre der Werkzeuge des Kanals nutzer für Unter-Agenten (PreToolUse-Hook der kushim-Claude-Sitzung).

Eingetragen nur in die pro Start erzeugte `run/kushim-hooks.json` (`launch.write_hook_settings`, `--settings`) mit dem matcher
`mcp__nutzer__.*`, in Exec-Form ohne Shell:
    {"type": "command", "command": "<kushims python.exe>", "args": ["-I", "<absoluter Pfad zu dieser Datei>"], "timeout": 30}
Die Zeitgrenze von Claude Code (KANAL_HOOK_TIMEOUT_S in launch.py, 30 s) ist bewusst viel größer als ZEITLIMIT_S (2 s): Bricht
Claude Code den Hook selbst ab (etwa weil Python wegen eines Virenscanners langsam startet), läuft der Aufruf nach bisherigem
Wissen weiter. Das Skript soll also immer zuerst selbst mit 2 enden.
Hintergrund: `--allowedTools` gibt `mcp__nutzer__sprich|zeige|entwickle` ohne Rückfrage frei, auch für Unter-Agenten. Die lesen
fremden Text (Dateien, Mails, Webseiten); eingeschleuster Text darf so nie direkt zum Nutzer sprechen oder etwas zeigen.

Laut Claude Code (im installierten Paket nachgesehen) enthält die Hook-Eingabe das Feld `agent_id` nur, wenn der Hook aus einem
Unter-Agenten heraus feuert; im Hauptfaden fehlt es (`agent_type` allein sagt das nicht).

Verhalten:
- Eingabe ist ein JSON-Objekt ohne doppelte Schlüssel (auf keiner Ebene) und `agent_id` fehlt (oder ist None bzw. leer): still,
  Exit 0 (Claude Code entscheidet wie sonst).
- `agent_id` gesetzt (Aufruf aus einem Unter-Agenten): der feste Satz SPERRSATZ auf stderr und Exit 2 (Claude Code blockiert den
  Aufruf und gibt den Satz dem Agenten).
- Eingabe nicht prüfbar (kein JSON, kein Objekt, doppelte Schlüssel wie `{"agent_id":"a","agent_id":""}`, zu lang, Ausnahme,
  Zeitüberschreitung): der feste Satz EINGABESATZ auf stderr und Exit 2.
- Schreibt NIE etwas auf stdout (stdout gleich am Anfang nach devnull) und kann deshalb nie etwas erlauben.

Restrisiko: Claude Code blockiert NUR bei Exit 2. Jeder andere Ausgang lässt den Aufruf durch, etwa wenn kushims Python fehlt
oder nicht startet, Python vor diesem Skript abstürzt oder Claude Code selbst den Hook nach seiner Zeitgrenze abbricht. Dagegen
prüft `launch.kanal_hook_selbsttest` den echten Prozess vor jedem Start; zur Laufzeit lässt sich das nicht ausschließen.
Zusätzlich trägt der Hook-Eintrag selbst (nicht der Matcher) `"onFailure": "block"`: Versionen von Claude Code, die das Feld kennen, blockieren dann
auch, wenn der Hook nicht startet, mit einem anderen Code endet oder in die Zeitgrenze läuft (ältere ignorieren es).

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
EINGABESATZ = "Der Kanal-Hook konnte die Eingabe nicht prüfen und hat den Aufruf gesperrt."
ERLAUBT, GESPERRT = 0, 2
_UNTER_AGENT, _NICHT_PRUEFBAR = "unter_agent", "nicht_pruefbar"
_ENDE = threading.Lock()                            # nur ein Weg (Hauptfaden oder Zeitlimit) schreibt den Satz


class _DoppelterSchluessel(ValueError):
    pass


def _ohne_doppelte(paare: list[tuple[str, Any]]) -> dict[str, Any]:
    """`object_pairs_hook`: ein Schlüssel zweimal im selben Objekt (auf jeder Ebene) macht die Eingabe ungültig."""
    data: dict[str, Any] = {}
    for k, v in paare:
        if k in data:
            raise _DoppelterSchluessel(k)
        data[k] = v
    return data


def bewerte(eingabe: bytes) -> tuple[int, str]:
    """(Exit-Code, Grund): (0, "") nur für ein JSON-Objekt ohne doppelte Schlüssel und ohne (oder mit leerem) `agent_id`;
    (2, _UNTER_AGENT) bei gesetztem `agent_id`; sonst (2, _NICHT_PRUEFBAR). Wirft nie."""
    try:
        if not isinstance(eingabe, (bytes, bytearray)) or len(eingabe) > MAX_EINGABE:
            return GESPERRT, _NICHT_PRUEFBAR
        data: Any = json.loads(bytes(eingabe).decode("utf-8"), object_pairs_hook=_ohne_doppelte)
        if not isinstance(data, dict):
            return GESPERRT, _NICHT_PRUEFBAR
        agent_id = data.get("agent_id")
        if agent_id is None or agent_id == "":
            return ERLAUBT, ""
        return GESPERRT, _UNTER_AGENT
    except Exception:                               # noqa: BLE001 (im Zweifel sperren)
        return GESPERRT, _NICHT_PRUEFBAR


def entscheide(eingabe: bytes) -> int:
    """0 nur für ein JSON-Objekt ohne doppelte Schlüssel und ohne (oder mit leerem) `agent_id`, sonst 2. Wirft nie."""
    return bewerte(eingabe)[0]


def _sperren(satz: str = EINGABESATZ) -> None:
    _ENDE.acquire()                                 # der andere Weg beendet den Prozess gerade selbst
    try:
        os.write(2, (satz + "\n").encode("utf-8"))  # immer UTF-8, unabhängig von der Konsolen-Codepage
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
        code, grund = bewerte(sys.stdin.buffer.read(MAX_EINGABE + 1))
    except Exception:                               # noqa: BLE001
        code, grund = GESPERRT, _NICHT_PRUEFBAR
    if code == ERLAUBT:
        _ENDE.acquire()                             # kein Satz des Zeitlimits mehr zwischen Entscheidung und Ende
        os._exit(ERLAUBT)
    _sperren(SPERRSATZ if grund == _UNTER_AGENT else EINGABESATZ)
    return GESPERRT


if __name__ == "__main__":
    try:
        main()
    finally:
        os._exit(GESPERRT)                          # jeder unerwartete Weg endet gesperrt
