"""Agenten-Übersicht im Sprachprozess: liest `run/agents.jsonl` (geschrieben von `channel/agent_hook.py`) und hält die letzten
Unter-Agenten der kushim-Claude-Sitzung im Arbeitsspeicher, für die API `agents.get` (nur lesen).

Die Datei gilt als FREMD (Claude könnte im kushim-Ordner schreiben): jede Zeile wird streng geprüft (genau die bekannten
Felder, Typen, Längen, Zeichen); kaputte oder zu lange Zeilen werden übersprungen. Gelesen werden nur neue Bytes ab der
letzten Stelle, höchstens MAX_READ je Abruf; wird die Datei kürzer (beim Start geleert), beginnt das Lesen von vorn.

Einträge (höchstens MAX_ENTRIES, ältere fallen weg), je Änderung eine neue, steigende `rev` wie in `voice/transcript.py`:
    {"id": str, "rev": int, "aufgabe": str, "typ": str, "modell": str, "status": "laeuft"|"fertig"|"fehler"|"abgebrochen",
     "start_ts": float, "ende_ts": float|None}
- `id` ist eine eigene laufende Nummer dieses Prozesses als Dezimalzahl-Text ("1", "2", ...; Muster `^[1-9][0-9]{0,8}$`), nie
  die Kennung aus der Datei. Die UI führt nach `id` zusammen und setzt sie nie roh in HTML-Attribute.
- `start` legt einen Eintrag mit Status `laeuft` an (eine schon bekannte Kennung wird ignoriert); `ende` setzt `fertig`
  (ok true) bzw. `fehler` (ok false) und `ende_ts`. Ein `ende` ohne `start` oder für einen beendeten Eintrag wird ignoriert.
- `abort_all()` (Notaus, Abbruch der Runde, Ende der Claude-Sitzung) setzt alle laufenden Einträge auf `abgebrochen`; ein
  späteres `ende` ändert sie nicht mehr.
- `aufgabe`, die wie eine Systemansage aussieht (`safety.imitation.imitates_system` oder das Muster `_claims_system` aus
  `stage/schema.py`), wird durch "Aufgabe" ersetzt; leere Aufgaben ebenfalls. Kein Prompt, keine Antwort: die stehen nie in der Datei.
- `on_event(name, fields)` (z. B. talk.log) bekommt nur Ereignisnamen und Zahlen: `agent_start`, `agent_ende` (ok),
  `agent_abbruch` (n). Nie Text.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from ..safety import imitation
from ..stage import schema as stage_schema

FILE = Path("run") / "agents.jsonl"
MAX_ENTRIES = 50
MAX_LINE = 1024
MAX_READ = 64 * 1024
MAX_AUFGABE = 80
MAX_TYP = 40
FIELDS = frozenset({"ts", "ereignis", "id", "aufgabe", "typ", "modell", "ok"})
MODELLE = frozenset({"", "sonnet", "opus", "haiku", "fable", "inherit"})
STATUS = ("laeuft", "fertig", "fehler", "abgebrochen")
ERSATZ = "Aufgabe"
FUTURE_SLACK = 300.0
_HOOK_ID = re.compile(r"[0-9a-f]{16}")
_TYP = re.compile(r"[A-Za-z0-9 ._:-]*")


def _printable_line(text: str) -> bool:
    return all(c.isprintable() for c in text)


def parse_line(raw: bytes, now: float | None = None) -> dict[str, Any] | None:
    """Eine geprüfte Zeile oder None. Nie eine Ausnahme."""
    try:
        if len(raw) > MAX_LINE:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(data, dict) or set(data) != FIELDS:
        return None
    ts, ereignis, hid, aufgabe, typ, modell, ok = (data[k] for k in ("ts", "ereignis", "id", "aufgabe", "typ", "modell", "ok"))
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts) or ts <= 0:
        return None
    if now is not None and ts > now + FUTURE_SLACK:
        return None
    if ereignis not in ("start", "ende") or not isinstance(hid, str) or not _HOOK_ID.fullmatch(hid):
        return None
    if not isinstance(aufgabe, str) or len(aufgabe) > MAX_AUFGABE or not _printable_line(aufgabe):
        return None
    if not isinstance(typ, str) or len(typ) > MAX_TYP or not _TYP.fullmatch(typ):
        return None
    if not isinstance(modell, str) or modell not in MODELLE:
        return None
    if ereignis == "start" and ok is not None:
        return None
    if ereignis == "ende" and not isinstance(ok, bool):
        return None
    return {"ts": float(ts), "ereignis": ereignis, "id": hid, "aufgabe": aufgabe.strip(), "typ": typ.strip(),
            "modell": modell, "ok": ok}


def safe_aufgabe(text: str) -> str:
    """Anzeigetext der Aufgabe; was wie eine Systemansage aussieht (oder leer ist), wird zu ERSATZ."""
    if not text:
        return ERSATZ
    try:
        if imitation.imitates_system(text) or stage_schema._claims_system(text):
            return ERSATZ
    except Exception:                               # noqa: BLE001 (im Zweifel ersetzen)
        return ERSATZ
    return text


class AgentBoard:
    def __init__(self, root: Path, clock: Callable[[], float] = time.time,
                 on_event: Callable[[str, dict[str, Any]], None] | None = None):
        self.path = root / FILE
        self._clock = clock
        self._on_event = on_event
        self._lock = threading.Lock()
        self._items: "OrderedDict[str, dict[str, Any]]" = OrderedDict()    # Kennung aus der Datei -> Eintrag
        self._next = 1
        self._rev = 0
        self._offset = 0
        self._tail = b""
        self.skipped = 0                            # übersprungene Zeilen (für Tests und Fehlersuche)

    # --- Lesen ----------------------------------------------------------------------------------------------------
    def poll(self) -> int:
        """Liest neue Zeilen; gibt die Zahl der übernommenen Ereignisse zurück. Nie eine Ausnahme."""
        events: list[tuple[str, dict[str, Any]]] = []
        n = 0
        with self._lock:
            try:
                size = self.path.stat().st_size
            except OSError:
                return 0
            if size < self._offset:                 # geleert oder ersetzt: von vorn
                self._offset, self._tail = 0, b""
            if size == self._offset:
                return 0
            try:
                with open(self.path, "rb") as f:
                    f.seek(self._offset)
                    chunk = f.read(MAX_READ)
            except OSError:
                return 0
            self._offset += len(chunk)
            data = self._tail + chunk
            lines = data.split(b"\n")
            self._tail = lines.pop()
            if len(self._tail) > MAX_LINE:          # Zeile ohne Ende, zu lang: verwerfen
                self._tail = b""
                self.skipped += 1
            now = self._clock()
            for raw in lines:
                if not raw.strip():
                    continue
                rec = parse_line(raw.rstrip(b"\r"), now)
                if rec is None:
                    self.skipped += 1
                    continue
                ev = self._apply(rec)
                if ev is not None:
                    events.append(ev)
                    n += 1
        self._emit(events)
        return n

    def _bump(self, item: dict[str, Any]) -> None:
        self._rev += 1
        item["rev"] = self._rev

    def _apply(self, rec: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
        hid = rec["id"]
        item = self._items.get(hid)
        if rec["ereignis"] == "start":
            if item is not None:
                return None
            typ = rec["typ"]
            if typ and imitation.imitates_system(typ):
                typ = ""
            item = {"id": str(self._next), "rev": 0, "aufgabe": safe_aufgabe(rec["aufgabe"]), "typ": typ,
                    "modell": rec["modell"], "status": "laeuft", "start_ts": rec["ts"], "ende_ts": None}
            self._next += 1
            self._bump(item)
            self._items[hid] = item
            while len(self._items) > MAX_ENTRIES:
                self._items.popitem(last=False)
            return ("agent_start", {})
        if item is None or item["status"] != "laeuft":
            return None
        item["status"] = "fertig" if rec["ok"] else "fehler"
        item["ende_ts"] = max(rec["ts"], item["start_ts"])
        self._bump(item)
        return ("agent_ende", {"ok": bool(rec["ok"])})

    def _emit(self, events: list[tuple[str, dict[str, Any]]]) -> None:
        if self._on_event is None:
            return
        for name, fields in events:
            try:
                self._on_event(name, fields)
            except Exception:                       # noqa: BLE001 (Protokoll darf den Betrieb nie stören)
                pass

    # --- Abbruch --------------------------------------------------------------------------------------------------
    def abort_all(self) -> int:
        """Alle laufenden Einträge auf `abgebrochen` (Notaus, Abbruch der Runde, Ende der Sitzung). Zahl der geänderten."""
        n = 0
        with self._lock:
            now = self._clock()
            for item in self._items.values():
                if item["status"] == "laeuft":
                    item["status"], item["ende_ts"] = "abgebrochen", max(float(now), item["start_ts"])
                    self._bump(item)
                    n += 1
        if n:
            self._emit([("agent_abbruch", {"n": n})])
        return n

    def running(self) -> int:
        with self._lock:
            return sum(1 for i in self._items.values() if i["status"] == "laeuft")

    # --- Abfrage --------------------------------------------------------------------------------------------------
    def since(self, last_rev: int = 0) -> list[dict[str, Any]]:
        """Alle Einträge, die sich nach `last_rev` geändert haben, in der Reihenfolge ihres Starts."""
        with self._lock:
            return [dict(i) for i in self._items.values() if i["rev"] > last_rev]

    def last(self) -> int:
        with self._lock:
            return self._rev

    # --- Hintergrund ----------------------------------------------------------------------------------------------
    def watch(self, stop: threading.Event, session_alive: Callable[[], bool] | None = None, interval: float = 1.0) -> None:
        """Liest regelmäßig (für talk.log auch ohne offene Oberfläche). Endet die Claude-Sitzung (`session_alive()` False),
        werden laufende Einträge abgebrochen."""
        while not stop.wait(interval):
            self.poll()
            try:
                alive = True if session_alive is None else bool(session_alive())
            except Exception:                       # noqa: BLE001
                alive = True
            if not alive:
                self.abort_all()
