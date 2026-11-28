"""Agenten-Übersicht im Sprachprozess: liest `run/agents.jsonl` (geschrieben von `channel/agent_hook.py`) und hält die letzten
Unter-Agenten der kushim-Claude-Sitzung im Arbeitsspeicher, für die API `agents.get` (nur lesen).

Die Datei gilt als FREMD (Claude könnte im kushim-Ordner schreiben): jede Zeile wird streng geprüft (genau die bekannten
Felder, Typen, Längen, Zeichen); kaputte oder zu lange Zeilen werden übersprungen. Gelesen werden nur neue Bytes ab der
letzten Stelle, höchstens MAX_READ je Abruf. Ein Neuanfang der Datei (beim Start geleert oder ersetzt) wird an ihren ersten
Bytes (HEAD_BYTES) erkannt, nicht nur an der Länge: auch wenn sie vor dem nächsten Abruf schon wieder länger ist als vorher. Dann
werden die noch laufenden Einträge `abgebrochen` und das Lesen beginnt von vorn.

Einträge (höchstens MAX_ENTRIES; zuerst fallen die ältesten beendeten weg, nur wenn alle laufen der älteste laufende), je
Änderung eine neue, steigende `rev` wie in `voice/transcript.py`. `lauf` (16 Hex-Zeichen) ist neu je AgentBoard, also je
Sprachprozess; daran erkennt die Oberfläche einen Neustart:
    {"id": str, "rev": int, "aufgabe": str, "typ": str, "modell": str, "status": "laeuft"|"fertig"|"fehler"|"abgebrochen",
     "start_ts": float, "ende_ts": float|None}
- `id` ist eine eigene laufende Nummer dieses Prozesses als Dezimalzahl-Text ("1", "2", ...; Muster `^[1-9][0-9]{0,8}$`), nie
  die Kennung aus der Datei. Die UI führt nach `id` zusammen und setzt sie nie roh in HTML-Attribute.
- `start` legt einen Eintrag mit Status `laeuft` an (eine schon bekannte Kennung wird ignoriert); `ende` setzt `fertig`
  (ok true) bzw. `fehler` (ok false) und `ende_ts`. Ein `ende` ohne `start` oder für einen beendeten Eintrag wird ignoriert.
- `abort_all()` (Notaus, Ende der Claude-Sitzung, Neuanfang der Datei) setzt alle laufenden Einträge auf `abgebrochen`; ein
  späteres `ende` ändert sie nicht mehr. Der Abbruch per Stimme beendet keinen Unter-Agenten (das kann nur Esc) und ändert
  darum nichts an der Anzeige.
- `aufgabe`, die wie eine Systemansage aussieht (`safety.imitation.imitates_system` oder das Muster `_claims_system` aus
  `stage/schema.py`) oder einen der Wortteile aus SPERRWORTE enthält (Freigabe, Erlaubnis, Bestätigung, Notaus, System,
  Regel; auch in der Fassung nur aus Buchstaben, also "F r e i g a b e" oder "Frei-gabe") oder Buchstaben aus mehr als einer
  Schrift mischt (etwa kyrillische zwischen lateinischen), wird durch "Aufgabe" ersetzt; leere Aufgaben ebenfalls. Kein
  Prompt, keine Antwort: die stehen nie in der Datei.
- `on_event(name, fields)` (z. B. talk.log) bekommt nur Ereignisnamen und Zahlen: `agent_start`, `agent_ende` (ok),
  `agent_abbruch` (n). Nie Text.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from ..safety import imitation
from ..stage import schema as stage_schema

FILE = Path("run") / "agents.jsonl"
MAX_ENTRIES = 50
MAX_LAUFEND = 50
HEAD_BYTES = 256                                    # Anfang der Datei, an dem ein Neuanfang erkannt wird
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
# Wortteile, die in einer angezeigten Aufgabe nichts zu suchen haben (könnten wie eine Freigabe oder Systemansage wirken).
SPERRWORTE = ("freigeb", "freigab", "freigeg", "erlaub", "genehmig", "bestätig", "bestaetig", "notaus", "system", "regel")


def _norm(text: str) -> str:
    """Kleinschreibung nach Unicode-Normalisierung (NFKC), Format- und Steuerzeichen raus (z. B. ein unsichtbares Trennzeichen mitten in einem Wort)."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if unicodedata.category(c)[0] != "C")


def _schriften(text: str) -> set[str]:
    """Schriften der Buchstaben (erstes Wort des Unicode-Namens, z. B. LATIN, CYRILLIC, GREEK); ohne Namen: "UNBEKANNT"."""
    return {unicodedata.name(c, "UNBEKANNT").split(" ")[0] for c in text if c.isalpha()}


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
        norm = _norm(text)
        nur_buchstaben = "".join(c for c in norm if c.isalpha())      # fängt "F r e i g a b e" und "Frei-gabe"
        if any(w in norm or w in nur_buchstaben for w in SPERRWORTE):
            return ERSATZ
        if len(_schriften(norm)) > 1:                                 # z. B. kyrillische Buchstaben zwischen lateinischen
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
        self._head = b""                            # die ersten HEAD_BYTES der Datei, wie zuletzt gelesen
        self.lauf = secrets.token_hex(8)            # neu je Board (Sprachprozess): die Oberfläche erkennt so einen Neustart
        self.skipped = 0                            # übersprungene Zeilen (für Tests und Fehlersuche)

    # --- Lesen ----------------------------------------------------------------------------------------------------
    def poll(self) -> int:
        """Liest neue Zeilen; gibt die Zahl der übernommenen Ereignisse zurück. Nie eine Ausnahme."""
        events: list[tuple[str, dict[str, Any]]] = []
        n = 0
        with self._lock:
            chunk = self._read_locked(events)
            if chunk:
                if self._offset < HEAD_BYTES:           # Anfang der Datei merken (die ersten HEAD_BYTES)
                    self._head += chunk[:HEAD_BYTES - self._offset]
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

    def _read_locked(self, events: list[tuple[str, dict[str, Any]]]) -> bytes:
        """Neue Bytes ab der letzten Stelle (höchstens MAX_READ). Erkennt einen Neuanfang der Datei: kürzer als gelesen oder ein
        anderer Anfang als gemerkt. Dann laufende Einträge abbrechen und von vorn lesen. Bei Lesefehlern b""."""
        try:
            with open(self.path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if self._offset:
                    anfang = f.read(len(self._head))
                    if size < self._offset or anfang != self._head:
                        self._offset, self._tail, self._head = 0, b"", b""
                        k = self._abort_locked()
                        if k:
                            events.append(("agent_abbruch", {"n": k}))
                if size <= self._offset:
                    return b""
                f.seek(self._offset)
                return f.read(MAX_READ)
        except OSError:
            return b""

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
            self._evict_locked()
            return ("agent_start", {})
        if item is None or item["status"] != "laeuft":
            return None
        item["status"] = "fertig" if rec["ok"] else "fehler"
        item["ende_ts"] = max(rec["ts"], item["start_ts"])
        self._bump(item)
        return ("agent_ende", {"ok": bool(rec["ok"])})

    def _evict_locked(self) -> None:
        """Über MAX_ENTRIES: zuerst die ältesten beendeten Einträge entfernen, nur wenn alle laufen den ältesten laufenden."""
        while len(self._items) > MAX_ENTRIES:
            alt = next((k for k, v in self._items.items() if v["status"] != "laeuft"), None)
            if alt is None:
                self._items.popitem(last=False)
            else:
                del self._items[alt]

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
        """Alle laufenden Einträge auf `abgebrochen` (Notaus, Ende der Sitzung). Zahl der geänderten."""
        with self._lock:
            n = self._abort_locked()
        if n:
            self._emit([("agent_abbruch", {"n": n})])
        return n

    def _abort_locked(self) -> int:
        n = 0
        now = float(self._clock())
        for item in self._items.values():
            if item["status"] == "laeuft":
                item["status"], item["ende_ts"] = "abgebrochen", max(now, item["start_ts"])
                self._bump(item)
                n += 1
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

    def laufend(self, limit: int = MAX_LAUFEND) -> list[str]:
        """Die `id` aller Einträge mit Status `laeuft` (höchstens `limit`), in der Reihenfolge ihres Starts."""
        with self._lock:
            return [i["id"] for i in self._items.values() if i["status"] == "laeuft"][:limit]

    def snapshot(self, last_rev: int = 0) -> dict[str, Any]:
        """Einträge nach `last_rev`, echter Zähler `last` und laufende ids in einem Zug (ein Lock, in sich stimmig)."""
        with self._lock:
            return {"lauf": self.lauf, "agents": [dict(i) for i in self._items.values() if i["rev"] > last_rev],
                    "last": self._rev,
                    "laufend": [i["id"] for i in self._items.values() if i["status"] == "laeuft"][:MAX_LAUFEND]}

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
