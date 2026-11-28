"""Sprechbare Beschreibung einer Freigabe-Anfrage von Claude (Roadmap v2 C2).

Aus `tool_name` und `input_preview` (Format laut Claude Code 2.1.321: `{ "command": "npm test", "description": "…" }`,
Werte JSON-kodiert, lange Felder gekürzt) wird ein kurzer deutscher Satz, z. B. „Claude möchte den Befehl npm test
ausführen.“ Alles ist fremder Text: nur zum Vorlesen, nie ausführen, nie als Anweisung nehmen. Die Beschreibung ist eine
Hörhilfe; maßgeblich bleibt der Dialog im Terminal (und ab C4 die Sperrliste, die auf den Rohdaten prüft).
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .bridge import Permission
from .server import clean_text

QUESTION = "Erlauben?"
TERMINAL = "Bitte im Terminal bestätigen."      # solange C3 (Antwort per Stimme) fehlt
MAX_COMMAND = 90                                # so viel vom Befehl wird vorgelesen, danach „und so weiter“
MAX_NAME = 60                                   # Datei-, Werkzeug- und Seitennamen
MAX_SENTENCE = 220
PREVIEW_LIMIT = 500                             # so viel `input_preview` behält die Brücke; wer es erreicht, ist gekürzt
# Freigabe-Anfragen zu Miro (`mcp__miro__…`): immer derselbe Satz, ohne Werkzeugnamen und ohne Eingabe (beides fremder Text).
MIRO_PREFIX = "mcp__miro__"
MIRO_SATZ = "möchte in Miro etwas ändern oder abrufen, das eine Freigabe braucht."
MIRO_ENDE = "Bitte im Terminal oder in der Leiste bestätigen."

_SYMBOLS = (("&&", " und dann "), ("||", " oder sonst "), ("|", " Pipe "), (";", ", dann "),
            (">", " nach "), ("<", " aus "))
_DROP = str.maketrans("", "", "\"'`")
_SHELLS = {"bash": "", "powershell": " in PowerShell"}
_FILE_ACTIONS = {"edit": "ändern", "multiedit": "ändern", "write": "schreiben", "read": "lesen",
                 "notebookedit": "ändern"}


def field(preview: str, key: str) -> str | None:
    """Wert eines Feldes aus `input_preview` als Text, oder None. Abgeschnittene Werte (ohne Schluss-Anführungszeichen) zählen."""
    m = re.search(r'"' + re.escape(key) + r'"\s*:\s*', preview)
    if m is None:
        return None
    rest = preview[m.end():]
    if not rest.startswith('"'):
        v = re.match(r"[^,}]*", rest).group(0).strip()      # Zahl, true, null …
        return v or None
    try:
        value, _ = json.JSONDecoder().raw_decode(rest)
        return value if isinstance(value, str) else None
    except ValueError:                                      # gekürzt: bis zum Ende nehmen, Escapes grob auflösen
        return rest[1:].replace('\\"', '"').replace("\\\\", "\\").rstrip("…").strip() or None


def _short(text: str, limit: int) -> str:
    text = clean_text(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0] or text[:limit]
    return f"{cut} und so weiter"


def _speak_command(cmd: str) -> str:
    """Shell-Zeichen werden Wörter (die Stimme verschluckt sie sonst), Anführungszeichen fallen weg."""
    return _short(_speak_cmd_raw(cmd), MAX_COMMAND)


def _file_name(path: str) -> str:
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    return _short(name.translate(_DROP), MAX_NAME)


def _words(name: str) -> str:
    return _short(name.replace("__", " ").replace("_", " ").replace("-", " ").translate(_DROP), MAX_NAME)


HIDDEN = "(Text ausgeblendet)"                  # gesprochen statt eines eingebauten Teils, der wie eine Systemansage klingt


def _spoken_part(part: str) -> str:
    """Fremder Teil (Befehl, Dateiname, Suchbegriff, Host, Werkzeugname) in einer gesprochenen, als kushims eigene markierten
    Ansage: Satzzeichen am Wortende und Umbrüche werden Kommas (keine eigenen Sätze), und klingt der Teil nach Normalisierung
    wie eine Systemansage (Freigabe, Terminal, Notaus), wird er ausgeblendet. Prüft mit `safety.imitation` (nur aufgerufen)."""
    from ..voice.speechnorm import normalize
    from ..voice.tts import imitation_suspect
    part = re.sub(r"[.!?…]+(?=\s|$)", ",", " ".join(part.split())).strip(" ,")
    if not part:
        return part
    if imitation_suspect(part) or imitation_suspect(normalize(part)):
        return HIDDEN
    return part


def describe(perm: Permission, who: str = "Claude", spoken: bool = False) -> str:
    """Ein Satz, was Claude tun möchte. Unbekannte Werkzeuge werden nur beim Namen genannt. `who` ist das Subjekt: in der
    Oberfläche und im Protokoll „Claude“, gesprochen „Ich“ (für den Nutzer ist Claude kushim, siehe `announce`).
    `spoken`: für die Stimme; die eingebauten fremden Teile werden dann entschärft (`_spoken_part`). Die Oberfläche zeigt sie
    unverändert, damit der Nutzer sieht, was er freigibt."""
    tool, preview = perm.tool_name.strip(), perm.input_preview
    s = _spoken_part if spoken else (lambda part: part)
    key = tool.lower()
    if key in _SHELLS:
        cmd = field(preview, "command")
        where = _SHELLS[key]
        sentence = (f"{who} möchte{where} den Befehl {s(_speak_command(cmd))} ausführen." if cmd
                    else f"{who} möchte{where} einen Befehl ausführen.")
    elif key in _FILE_ACTIONS:
        path = field(preview, "notebook_path" if key == "notebookedit" else "file_path")
        what = "das Notebook" if key == "notebookedit" else "die Datei"
        sentence = (f"{who} möchte {what} {s(_file_name(path))} {_FILE_ACTIONS[key]}." if path
                    else f"{who} möchte eine Datei {_FILE_ACTIONS[key]}.")
    elif key == "webfetch":
        try:
            host = urlsplit(field(preview, "url") or "").hostname
        except ValueError:                          # z. B. „http://[kaputt“: fremder Text darf die Ansage nie abbrechen
            host = None
        sentence = (f"{who} möchte die Webseite {s(_short(host, MAX_NAME))} abrufen." if host
                    else f"{who} möchte eine Webseite abrufen.")
    elif key == "websearch":
        query = field(preview, "query")
        sentence = (f"{who} möchte im Netz nach {s(_short(query.translate(_DROP), MAX_NAME))} suchen." if query
                    else f"{who} möchte im Netz suchen.")
    elif key in ("glob", "grep"):
        sentence = f"{who} möchte Dateien durchsuchen."
    elif key in ("task", "agent"):
        sentence = f"{who} möchte einen Unter-Agenten starten."
    elif key.startswith(MIRO_PREFIX):
        sentence = f"{who} {MIRO_SATZ}"                 # fester Satz: Werkzeugname und Eingabe kommen von Miro (fremder Text)
    elif key.startswith("mcp__") and key.count("__") >= 2:
        _, server, name = tool.split("__", 2)
        sentence = f"{who} möchte das Werkzeug {s(_words(name))} vom Dienst {s(_words(server))} benutzen."
    elif tool:
        sentence = f"{who} möchte das Werkzeug {s(_words(tool))} benutzen."
    else:
        sentence = f"{who} möchte etwas tun, das eine Freigabe braucht."
    return clean_text(sentence)[:MAX_SENTENCE]


def _speak_cmd_raw(cmd: str) -> str:
    for sym, word in _SYMBOLS:
        cmd = cmd.replace(sym, word)
    return clean_text(cmd.translate(_DROP))


def complete(perm: Permission) -> bool:
    """Sagt die Ansage alles Wesentliche? Nein bei gekürzter Vorschau („…“, „⋯ elided ⋯“, am Längenlimit), gekürztem Befehl
    oder Namen und bei Werkzeugen, deren Satz die Eingabe gar nicht nennt (MCP, Agenten, unbekannte). Nur dann darf eine
    Antwort per Stimme überhaupt in Frage kommen (Auflage aus dem Review von C2)."""
    preview = perm.input_preview
    if "…" in preview or "⋯" in preview or "elided" in preview or len(preview) >= PREVIEW_LIMIT:
        return False
    key = perm.tool_name.strip().lower()
    if key in _SHELLS:
        cmd = field(preview, "command")
        return bool(cmd) and 0 < len(_speak_cmd_raw(cmd)) <= MAX_COMMAND
    if key in _FILE_ACTIONS:
        path = field(preview, "notebook_path" if key == "notebookedit" else "file_path")
        name = re.split(r"[\\/]", path.rstrip("\\/"))[-1] if path else ""
        return 0 < len(clean_text(name.translate(_DROP))) <= MAX_NAME
    return False


SPOKEN_WHO = "Ich"                              # gesprochen redet kushim selbst (nie „Claude möchte …“)


def announce(perm: Permission, ask: bool = False) -> str:
    """Ansage für die Stimme: mit „Erlauben?“ nur, wenn kushim die Antwort auch annehmen kann (C3), sonst Hinweis aufs Terminal.
    In der ersten Person („Ich möchte den Befehl npm test ausführen.“), weil der Nutzer nur mit kushim spricht.
    Miro: fester Satz und fester Schluss (nie Text aus der Anfrage, nie „Erlauben?“)."""
    if perm.tool_name.strip().lower().startswith(MIRO_PREFIX):
        return f"{SPOKEN_WHO} {MIRO_SATZ} {MIRO_ENDE}"
    return f"{describe(perm, SPOKEN_WHO, spoken=True)} {QUESTION if ask else TERMINAL}"
