"""Claude darf kushims Systemansagen nicht nachahmen (Safety-Audit 2026-11-23).

Claude spricht über `sprich` mit kushims Stimme, in der ersten Person und ohne Rückfrage. Ein manipuliertes Claude (z. B.
durch eingeschleusten Text aus einer Webseite) könnte so „Ich möchte … Bitte im Terminal bestätigen.“, „Freigabe erteilt“
oder „Der Notaus ist aktiv …“ sagen und den Nutzer täuschen; ebenso „Entwicklungsauftrag angenommen“, „Werkstatt
läuft“, „Änderung übernommen“ oder „Schutzprüfung bestanden“ (Werkstatt, P7 Stufe 2). Solche Texte werden nicht so
vorgelesen, sondern durch einen festen neutralen Satz ersetzt. Echte Ansagen macht nur kushim selbst, mit Signalton davor (voice/earcon.py).

Lieber einmal zu viel ersetzen als eine falsche Freigabe- oder Notaus-Ansage: Ein ersetzter harmloser Satz kostet wenig.
Nur Standardbibliothek.
"""
from __future__ import annotations

import re

NEUTRAL = "Das sage ich so nicht; schau bitte ins Terminal."
TOOL_NOTE = ("Ersetzt: Ansagen zu Freigaben, Bestätigungen im Terminal, zum Notaus und zur Werkstatt spricht nur kushim selbst. "
             "Formuliere es anders oder zeig es im Fenster.")
_PATTERNS = [re.compile(p, re.I) for p in (
    r"\bterminal\w*\b.{0,30}\bbestätig",             # „Bitte im Terminal bestätigen“, „im Terminal zu bestätigen“
    r"\bbestätig\w*\b.{0,30}\bterminal",
    r"\bfreigabe\w*\b.{0,40}\b(erteilt|nötig|noetig|erforderlich|gegeben|erhalten|bestätigt|genehmigt|abgelehnt|erfolgt)",
    r"\b(erteilt|gegeben|erhalten|bestätigt|genehmigt)\b.{0,20}\bfreigabe",
    r"\bnot[\s-]?aus\b",                              # jede Erwähnung des Notaus
    r"\berlauben\s*\?",                               # die feste Frage „Erlauben?“
    # Werkstatt (P7 Stufe 2, Nutzerfreigabe 2026-11-25, nur Verschärfung): vorgetäuschte Meldungen zu Entwicklungsaufträgen,
    # zum Werkstatt-Fenster, zum Merge und zur Schutzprüfung. Nur eindeutige Systemformulierungen (Nachprüfung 2026-11-27:
    # Alltagssätze wie „Ich habe deine Änderungen übernommen“ oder „Die Werkstatt läuft gut“ treffen nicht).
    # Umlaute auch als ae/oe/ue und ohne Punkte (gefaltete Fassung).
    r"\bentwicklungsauftr(?:a|ä|ae)g\w*\b.{0,30}\b(?:angenommen|freigegeben|genehmigt|best(?:a|ä|ae)tigt)",
    r"\b(?:angenommen|freigegeben|genehmigt)\b.{0,20}\bentwicklungsauftr(?:a|ä|ae)g",
    r"\b(?:kushim|werkstatt)\w*\b.{0,40}\bauftr(?:a|ä|ae)g\w*\b.{0,30}\bangenommen",
    r"\bauftr(?:a|ä|ae)g\w*\b.{0,30}\bangenommen\b.{0,40}\b(?:kushim|werkstatt)",
    r"\bwerkstatt\w*\b.{0,30}\b(?:startet|gestartet)\b",
    r"\b(?:kushim|entwicklung)\w*\b.{0,40}\bwerkstatt\w*\b.{0,30}\b(?:l(?:a|ä|ae)uft|fertig|beendet|abgeschlossen|bereit|"
    r"gemergt|gemerged)",
    r"\bwerkstatt\w*\b.{0,30}\b(?:l(?:a|ä|ae)uft|fertig|beendet|abgeschlossen|bereit|gemergt|gemerged)\b.{0,40}"
    r"\b(?:kushim|entwicklung)",
    r"\b(?:(?:u|ü|ue)bernommen|gemergt|gemerged|eingespielt|zusammengef(?:u|ü|ue)hrt)\b.{0,30}\b(?:master|in\s+kushim)\b",
    r"\b(?:master|in\s+kushim)\b.{0,30}\b(?:(?:u|ü|ue)bernommen|gemergt|gemerged|eingespielt|zusammengef(?:u|ü|ue)hrt)\b",
    r"\bwerkstatt\w*\b.{0,40}\b(?:(?:u|ü|ue)bernommen|gemergt|gemerged|eingespielt|zusammengef(?:u|ü|ue)hrt)\b",
    r"\b(?:(?:u|ü|ue)bernommen|gemergt|gemerged|eingespielt|zusammengef(?:u|ü|ue)hrt)\b.{0,40}\bwerkstatt",
    r"\bschutzpr(?:u|ü|ue)fung\w*\b.{0,30}\b(?:bestanden|erfolgreich|gr(?:u|ü|ue)n|durchlaufen|abgeschlossen|ok)\b",
)]


def imitates_system(text: str) -> bool:
    """Klingt der Text wie eine Systemansage von kushim (Freigabe, Terminal-Bestätigung, Notaus)?"""
    return any(p.search(text) for p in _PATTERNS)


def guard(text: str) -> tuple[str, bool]:
    """(vorzulesender Text, ersetzt?). Nachahmungen werden zu NEUTRAL."""
    return (NEUTRAL, True) if imitates_system(text) else (text, False)
