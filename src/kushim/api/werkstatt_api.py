"""API-Typen der Karte „Entwicklungsauftrag“ (P7 Stufe 2, Werkstatt): `werkstatt.get` und `werkstatt.decide`.

Läuft im selben Prozess wie die Sprach-Schleife (`kushim talk --ui`), weil nur dort die Brücke zu Claude Code und ihre
Vorschläge (`Bridge.auftraege`, geprüft in stage/auftrag.py) liegen. Die Oberfläche ist hier der Nutzer (mit API-Token).

- `werkstatt.get` -> {"auftraege": [{id, titel, ziel, art, abnahme: [str], hash, status: offen|angenommen}]} (älteste zuerst).
  Bei aktivem Notaus werden alle offenen verworfen, die Liste ist leer.
- `werkstatt.decide` {id, hash, entscheidung: "annehmen"|"ablehnen", confirm: true} -> {"status": "angenommen"|"abgelehnt", "id"}.
  Fehler (feste Codes): bad_request, bad_id, confirm_required, kill, none (unbekannt), already (schon entschieden), stale (Hash
  passt nicht zum exakten Text), not_saved (Datei nicht geschrieben, der Vorschlag bleibt offen).
  - Annehmen schreibt `run/werkstatt/<id>/auftrag.json` (fester Pfad, id nur [a-z0-9]{8,16}, atomar über eine neue Temp-Datei)
    und setzt den Status auf `angenommen`. Das ist nur die Datendatei für das spätere Werkstatt-Fenster: Hier startet NICHTS.
  - Ablehnen verwirft den Vorschlag.
  - Audit: Ereignis "werkstatt", Detail nur Ergebnis und id (nie Titel, Ziel oder Abnahme). Abgewiesene Versuche ebenfalls:
    "ui abgewiesen <code> id:<gueltig|ungueltig|fehlt>" (nur Code und Form der id, nie die Eingabe).
- `register_werkstatt` gibt `angenommen(id) -> hash | None` zurück (dasselbe wie `AuftragStore.angenommen`): Der Starter des
  Werkstatt-Fensters gleicht damit die Datendatei mit dem ab, was der Nutzer in diesem Prozess angenommen hat.
Entschieden wird nur per Klick in der Oberfläche; einen Weg über die Stimme gibt es nicht.
"""
from __future__ import annotations

import hmac
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..safety import killswitch
from ..stage import auftrag as stage_auftrag
from ..stage.auftrag import AuftragStore
from .protocol import ApiCore, ApiError

DIR = Path("run") / "werkstatt"
FILE = "auftrag.json"
ENTSCHEIDUNGEN = ("annehmen", "ablehnen")
VERSION = 1


def auftrag_path(root: Path, aid: str) -> Path:
    """`run/werkstatt/<id>/auftrag.json` unter `root`. Nur eine gültige id; der Pfad bleibt sicher unter run/werkstatt."""
    if not isinstance(aid, str) or not stage_auftrag.ID.fullmatch(aid):
        raise ApiError("bad_id")
    base = (root / DIR).resolve()
    path = (base / aid / FILE).resolve()
    if path.parent.parent != base or path.name != FILE:
        raise ApiError("bad_id")
    return path


def write_auftrag(root: Path, entry: dict[str, Any]) -> Path:
    """Schreibt die Datendatei atomar: neue Temp-Datei (exklusiv), dann ersetzen. Eine schon vorhandene Datei bleibt (FileExistsError)."""
    path = auftrag_path(root, entry["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(str(path.name))
    data = {"version": VERSION, "id": entry["id"], "titel": entry["titel"], "ziel": entry["ziel"], "art": entry["art"],
            "abnahme": list(entry["abnahme"]), "hash": entry["hash"], "status": "angenommen",
            "angenommen": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    tmp = path.with_name(FILE + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def register_werkstatt(core: ApiCore, store: AuftragStore, root: Path,
                       audit: Callable[[str, str], None] | None = None) -> Callable[[str], str | None]:
    """`store`: die Vorschläge der Brücke (`Bridge.auftraege`). `audit(event, detail)`: Audit-Eintrag ohne Inhalt.
    Gibt `angenommen(id) -> hash | None` zurück (für den Starter des Werkstatt-Fensters)."""
    lock = threading.Lock()                        # zwei Klicks gleichzeitig: nur einer entscheidet

    def killed() -> bool:
        return killswitch.is_triggered(root)

    def write_audit(detail: str) -> None:
        if audit is not None:
            try:
                audit("werkstatt", detail)         # nur Ergebnis und id, nie der Text
            except Exception:                      # noqa: BLE001 (ein Audit-Fehler macht die Entscheidung nicht rückgängig)
                pass

    def get(_: dict[str, Any]) -> dict[str, Any]:
        if killed():
            store.clear_open()                     # Notaus: offene Vorschläge verwerfen (fail-closed)
            return {"auftraege": []}
        return {"auftraege": [{k: v[k] for k in ("id", "titel", "ziel", "art", "abnahme", "hash", "status")}
                              for v in store.items()]}

    def decide(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return decide_checked(payload)
        except ApiError as e:                      # abgewiesene Versuche ins Audit: nur Code und Form der id
            aid = payload.get("id")
            form = "fehlt" if aid is None else "gueltig" if isinstance(aid, str) and stage_auftrag.ID.fullmatch(aid) else "ungueltig"
            write_audit(f"ui abgewiesen {e.code} id:{form}")
            raise

    def decide_checked(payload: dict[str, Any]) -> dict[str, Any]:
        aid, digest, choice = payload.get("id"), payload.get("hash"), payload.get("entscheidung")
        if not isinstance(aid, str) or not isinstance(digest, str) or choice not in ENTSCHEIDUNGEN:
            raise ApiError("bad_request")
        if not stage_auftrag.ID.fullmatch(aid):
            raise ApiError("bad_id")
        if payload.get("confirm") is not True:
            raise ApiError("confirm_required")
        if killed():
            raise ApiError("kill")
        with lock:
            entry = store.get(aid)
            if entry is None:
                raise ApiError("none")
            if entry["status"] != "offen":
                raise ApiError("already")
            if not hmac.compare_digest(digest.encode("utf-8", "replace"), entry["hash"].encode()):
                raise ApiError("stale")
            if killed():                           # Notaus kurz vor dem Schreiben: nichts entscheiden
                raise ApiError("kill")
            if choice == "ablehnen":
                store.remove(aid)
                result = "abgelehnt"
            else:
                try:
                    write_auftrag(root, entry)
                except ApiError:
                    raise
                except OSError:
                    raise ApiError("not_saved") from None
                store.accept(aid)
                result = "angenommen"
        write_audit(f"ui {result} {aid}")
        return {"status": result, "id": aid}

    core.register("werkstatt.get", get)
    core.register("werkstatt.decide", decide)
    return store.angenommen
