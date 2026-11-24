"""API-Typen für eine laufende Werkstatt (P7 Stufe 2): `werkstatt.status` und `werkstatt.abbrechen`.

- `werkstatt.status {id}` -> {"vorhanden": false} oder {"vorhanden": true, "laeuft": bool, "phase", "grund", "anzeige",
  "branch", "gestartet", "aktualisiert", "alter_s", "tests": {"bestanden", "fehlgeschlagen"}}. Nur Anzeige (status.json,
  geprüft in werkstatt/status.py). Auch bei Notaus lesbar.
- `werkstatt.abbrechen {id, confirm: true}` -> {"abgebrochen": bool}. Immer erlaubt, auch bei Notaus (Anhalten ist sicher).
Fehler (feste Codes): bad_request, bad_id, confirm_required.

Liegt unter `werkstatt/` (geschützter Pfad): ein Werkstatt-Zweig kann das Abbrechen nicht verändern.

Gestartet wird hier nichts. Der Start hängt an `werkstatt.decide annehmen` (api/werkstatt_api.py aus dem Paket
„Entwicklungsauftrag“): dort nach dem Schreiben der Auftragsdatei und `store.accept(aid)`
    launch.starte_nach_annahme(root, aid, launch.angenommen_aus_store(store))
aufrufen und das Ergebnis ({"gestartet": bool, "fehler": code}) mit zurückgeben.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..api.protocol import ApiCore, ApiError
from . import launch, status


def register_werkstatt_lauf(core: ApiCore, root: Path, abbrechen: Callable[[Path, str], bool] | None = None) -> None:
    abbrechen = abbrechen or (lambda r, wid: launch.abbrechen(r, wid))

    def wid_aus(payload: dict[str, Any]) -> str:
        wid = payload.get("id")
        if not isinstance(wid, str):
            raise ApiError("bad_request")
        try:
            return status.pruefe_id(wid)
        except status.StatusFehler:
            raise ApiError("bad_id") from None

    def get(payload: dict[str, Any]) -> dict[str, Any]:
        wid = wid_aus(payload)
        stand = status.lies(root, wid)
        if stand is None:
            return {"vorhanden": False, "laeuft": launch.laeuft(wid)}
        return {"vorhanden": True, "laeuft": launch.laeuft(wid),
                **{k: stand[k] for k in ("phase", "grund", "anzeige", "branch", "gestartet", "aktualisiert", "alter_s")},
                "tests": dict(stand["tests"])}

    def stop(payload: dict[str, Any]) -> dict[str, Any]:
        wid = wid_aus(payload)
        if payload.get("confirm") is not True:
            raise ApiError("confirm_required")
        return {"abgebrochen": bool(abbrechen(root, wid))}

    core.register("werkstatt.status", get)
    core.register("werkstatt.abbrechen", stop)
