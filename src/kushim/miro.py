"""Schalter für Miro aus config.toml ([miro] aktiv). Nur Standardbibliothek, keine Verbindung: dieses Modul wertet nur
den gelesenen Abschnitt aus. Die Verbindung zu Miro baut allein Claude Code auf (siehe channel/launch.py, MIRO_*).
Von der Werkstatt geschützt (werkstatt/schutz.py, GESCHUETZTE_DATEIEN)."""
from __future__ import annotations

MIRO_INVALID = "Miro-Schalter ungültig (nur true oder false), Miro bleibt aus"


def miro_aktiv(section: object) -> tuple[bool, str]:
    """[miro] aktiv aus der Datei: (an, Hinweis). Nur ein echter Wahrheitswert gilt. Abschnitt oder Eintrag fehlt:
    (False, ""); `false`: (False, ""); `true`: (True, ""); alles andere (Text "true", Zahl 1, Abschnitt keine Tabelle):
    (False, MIRO_INVALID)."""
    if section is None:
        return False, ""
    if not isinstance(section, dict):
        return False, MIRO_INVALID
    raw = section.get("aktiv", False)
    if raw is True:
        return True, ""
    if raw is False:
        return False, ""
    return False, MIRO_INVALID
