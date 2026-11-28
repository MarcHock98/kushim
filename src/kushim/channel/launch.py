"""Claude Code mit dem kushim-Channel starten, zeigen und beenden (Roadmap v2 B5).

Gestartet wird `claude --session-id <uuid> --name kushim --strict-mcp-config --mcp-config run/kushim-mcp.json
--dangerously-load-development-channels server:nutzer` im freigegebenen Arbeitsordner, unter Windows in einem eigenen
`cmd`-Fenster ("kushim-Claude"), das offen bleibt. `--strict-mcp-config` lädt nur den Sprachkanal-Server `nutzer` (keine anderen MCP-Server
oder Konnektoren; nur mit config.toml [miro] aktiv = true zusätzlich Miros offizieller Server `miro`, siehe MIRO_*). Claude zeigt beim Start einen Bestätigungsdialog für den Entwicklungs-Channel; den bestätigt der Nutzer.
Claude Code führt Sitzungen über einen Hintergrund-Dienst aus: Ohne Fenster liefe die Sitzung unsichtbar weiter. Darum merkt
sich kushim die Sitzungs-ID (`run/claude-session.txt`), beendet die Sitzung, wenn das Fenster geschlossen wird oder kushim endet
(`claude stop <id>`), und holt sie auf Wunsch zurück (`claude attach <id>`).
Umgebung: `clean_env()` (keine fremden Schlüssel) plus `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (keine Telemetrie) und
`CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF=1` (Channel-Schalter aus dem lokalen Zwischenspeicher, siehe `claude_env`).
Modell und Aufwand: `--model sonnet --effort high` (config.toml [claude] model/effort, fester Satz, leer = Standard).
Agenten-Übersicht: `--settings run/kushim-hooks.json`, bei jedem Start neu erzeugt (`write_hook_settings`). Die Datei gibt NIE
etwas frei: sie enthält genau `hooks`, `permissions` (nur `deny`) und `disableClaudeAiConnectors: true` (keine Konnektoren des
claude.ai-Kontos). Die deny-Regeln (`Edit(pfad)`, gilt in Claude Code für alle Bearbeitungswerkzeuge) verbieten das Bearbeiten von `<root>/run/**` und
`<arbeitsordner>/.claude/settings*.json` (die eigene Sperre), wahlweise auch `<root>/src/kushim/channel/**` (`deny_regeln`).
Hooks: `PreToolUse`, `PostToolUse` und `PostToolUseFailure` mit dem matcher
`Agent|Task` rufen `channel/agent_hook.py` mit kushims Python und `-I` auf (Exec-Form, keine Shell, absolute Pfade). Das Skript
hängt je Start und Ende eines Unter-Agenten eine Zeile an `run/agents.jsonl` an; `launch` leert die Datei bei jedem Start.
Sperre für Unter-Agenten: ein zweiter `PreToolUse`-Eintrag mit dem matcher `mcp__nutzer__.*` ruft `channel/kanal_hook.py` auf
(gleiche Exec-Form); der Hook-Eintrag selbst trägt `"onFailure": "block"` (startet der Hook nicht, endet er anders oder läuft
er in die Zeitgrenze, blockiert Claude Code den Aufruf). Das Feld wirkt nur AM HOOK, nicht am Matcher-Eintrag: am 2026-11-28
an Claude Code 2.1.329 nachgewiesen (am Matcher lief der Aufruf trotz Fehler durch). Ältere Versionen ignorieren das Feld. Er endet mit 2 (gesperrt), sobald die Eingabe ein
`agent_id` trägt (Aufruf aus einem Unter-Agenten) oder nicht lesbar ist; nur im Hauptfaden endet er still mit 0. Vor dem Start
prüft `kanal_hook_selbsttest` das am echten Prozess; schlägt das fehl, startet die Sitzung nicht (`HookFehler`). Ebenso nicht,
wenn eine Quelle (`einstellungs_quellen`: Nutzer, Projekt, verwaltete Dateien, `managed-settings.d`, Registry) `disableAllHooks`
auf true setzt, oder eine verwaltete Quelle `allowManagedHooksOnly` (`pruefe_hook_einstellungen`); mit Miro auch nicht, wenn
eine Quelle in `permissions.allow` ein Miro-Werkzeug außerhalb von MIRO_READ_TOOLS freigibt (`pruefe_miro_erlaubnisse`), und
die Einstellungsdatei sperrt dann zusätzlich MIRO_DENY_TOOLS in `permissions.deny`; `claude_env` lässt die
Variablen ENV_OHNE weg (`CLAUDE_CODE_SIMPLE` und weitere, die Hooks abschalten). Der Kanal-Hook hat eine eigene Zeitgrenze
(KANAL_HOOK_TIMEOUT_S, 30 s).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple

from .. import rufname
from ..claude_cli.base import clean_env
from ..procflags import hidden

# Name des Sprachkanal-Servers (Entscheidung des Nutzers 2026-11-28): Claude Code beschriftet Nachrichten aus dem Channel mit
# diesem Namen, im Claude-Fenster steht der gesprochene Satz also als "nutzer: ...". Das Produkt und Claudes Rolle heißen
# weiter kushim. Bis 2026-11-28 hieß der Server "kushim"; `write_mcp_config` schreibt die Konfiguration bei jedem Start
# vollständig neu, eine alte Datei mit dem alten Schlüssel bleibt also nie stehen (nie beide Namen zugleich).
SERVER_NAME = "nutzer"
SESSION_NAME = "kushim"
WINDOW_TITLE = "kushim-Claude"
CONFIG = Path("run") / "kushim-mcp.json"
SESSION_FILE = Path("run") / "claude-session.txt"
RESTART_FILE = Path("run") / "restart.flag"       # Neustart-Marke: `kushim restart` legt sie ab, `kushim start` löscht sie
RESTARTED_ENV = "KUSHIM_NACH_NEUSTART"          # gesetzt nur im durch Neustart erzeugten `kushim start` (Wert "1")
USAGE_FILE = Path("run") / "usage.json"      # schreibt scripts/statusline.py nur für diese Sitzung (session_id = SESSION_FILE)
HOOK_SETTINGS = Path("run") / "kushim-hooks.json"   # `--settings` der kushim-Sitzung: nur die Hooks der Agenten-Übersicht
AGENTS_FILE = Path("run") / "agents.jsonl"          # schreibt channel/agent_hook.py; liest voice/agents.py
AGENT_HOOK = Path(__file__).resolve().with_name("agent_hook.py")
KANAL_HOOK = Path(__file__).resolve().with_name("kanal_hook.py")   # sperrt mcp__nutzer__* für Unter-Agenten
# Werkzeugname des Agenten-Werkzeugs in Claude Code 2.1.329 ist `Agent` (früher `Task`; beide Namen werden erkannt).
AGENT_MATCHER = "Agent|Task"
AGENT_HOOK_EVENTS = ("PreToolUse", "PostToolUse", "PostToolUseFailure")
AGENT_HOOK_TIMEOUT_S = 5                       # Claude Code bricht den Hook spätestens hier ab; das Skript endet nach 2 s selbst
# Eigene, größere Zeitgrenze für den Kanal-Hook: bricht Claude Code ihn selbst ab (z. B. Python startet wegen eines
# Virenscanners langsam), läuft der Aufruf weiter, die Sperre wäre offen. Das Skript endet weiter nach 2 s selbst mit 2.
KANAL_HOOK_TIMEOUT_S = 30
KANAL_MATCHER = "mcp__nutzer__.*"              # alle Werkzeuge des Sprachkanals (SERVER_NAME)
KANAL_HOOK_TEST_TIMEOUT_S = 20
CREATE_NEW_CONSOLE = 0x00000010               # Windows: Claude bekommt ein eigenes, sichtbares Terminalfenster
# Vorab erlaubt (Claude Code 2.1.329: `--allowedTools`, Namen `mcp__<server>__<werkzeug>`): nur Vorlesen und Anzeigen über
# kushim, dazu `entwickle` (legt nur einen Vorschlag ab; angenommen wird per Klick im Fenster, Freigabe des Nutzers P7 Stufe 2,
# 2026-11-24). Kein Platzhalter, kein Bash, kein Schreiben; jedes andere Werkzeug fragt wie gewohnt im Terminal nach.
ALLOWED_TOOLS = (f"mcp__{SERVER_NAME}__sprich", f"mcp__{SERVER_NAME}__zeige", f"mcp__{SERVER_NAME}__entwickle")
# Miro über Miros offiziellen MCP-Server (Freigabe des Nutzers 2026-11-28; nur mit config.toml [miro] aktiv = true).
# Die Verbindung baut Claude Code auf (Streamable HTTP, OAuth 2.1); die Anmeldung macht der Nutzer selbst im Fenster
# kushim-Claude mit /mcp, die Tokens verwaltet Claude Code. kushims eigener Code liest oder speichert sie nie und öffnet
# keine Verbindung. Die Adresse steht nur hier, nie in einer Konfigurationsdatei.
MIRO_SERVER = "miro"
MIRO_MCP_URL = "https://mcp.miro.com/"
# Lesen ohne Rückfrage (`--allowedTools`). Volle Namen, kein Platzhalter, nie das blanke `mcp__miro` (das gäbe alles frei).
# Nicht hier, also mit Rückfrage (Sicherheitsprüfung 2026-11-29): canvas_load_format_skill und
# canvas_get_canvas_composer_skill (liefern Anleitungstext vom Server), content_item_list_roles (Personen und Mailadressen),
# board_show (Wirkung unklar).
MIRO_READ_TOOLS = (
    "mcp__miro__canvas_read_as_svg", "mcp__miro__canvas_search", "mcp__miro__content_search",
    "mcp__miro__board_search_boards", "mcp__miro__board_get_space", "mcp__miro__space_list",
    "mcp__miro__space_list_boards", "mcp__miro__space_list_children", "mcp__miro__blog_post_list",
    "mcp__miro__table_get_latest_update_history", "mcp__miro__comment_list_comments", "mcp__miro__image_get_data",
    "mcp__miro__user_who_am_i", "mcp__miro__get_brand_context",
)
# Gesperrt (`--disallowedTools`, blanke Namen: das Werkzeug fehlt ganz im Angebot, auch für Unter-Agenten; nie, auch nicht
# mit Freigabe): Teilen, Rechte, Verschieben in ein anderes Team, Import von Adressen, Rundsendung, Rückmeldung an Miro, Upload-Adressen.
# Dazu (Sicherheitsprüfung 2026-11-29): image_create (Miros Server ruft dafür fremde Adressen ab), image_get_url (gibt
# Download-Adressen heraus), blog_post_create und blog_post_update (Veröffentlichen).
# Zusätzlich stehen dieselben Namen in `permissions.deny` der Einstellungsdatei der Sitzung (`hook_settings`, zweite Sicherung).
MIRO_DENY_TOOLS = (
    "mcp__miro__board_share", "mcp__miro__space_share", "mcp__miro__board_role_update", "mcp__miro__space_role_update",
    "mcp__miro__board_move_to_team", "mcp__miro__import-claude-design-from-url", "mcp__miro__import-claude-board-from-url",
    "mcp__miro__create_boardcast", "mcp__miro__record_ui_feedback", "mcp__miro__image_get_upload_url",
    "mcp__miro__canvas_get_html_upload_url",
    "mcp__miro__image_create", "mcp__miro__image_get_url", "mcp__miro__blog_post_create", "mcp__miro__blog_post_update",
)
# Rücknehmbare Änderungen, für eine spätere Freigabe per Stimme vorgesehen. Heute fragen sie wie alles Übrige über die
# normale Freigabe von Claude Code (weder erlaubt noch gesperrt). Was weder erlaubt noch gesperrt ist, fragt immer,
# auch jedes Werkzeug, das Miro später neu einführt.
MIRO_VOICE_TOOLS = (
    "mcp__miro__canvas_create_from_svg", "mcp__miro__comment_create", "mcp__miro__comment_reply",
    "mcp__miro__comment_resolve", "mcp__miro__section_create",
)
# `--model` (Aliasse laut 2.1.329: fable, opus, sonnet; haiku im eingebauten Katalog) und `--effort` (low ... max).
# Fester Satz, damit aus config.toml nie ein beliebiges Argument in die Befehlszeile gelangt.
MODELS = ("sonnet", "opus", "haiku", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_MODEL, DEFAULT_EFFORT = "sonnet", "high"           # Entscheidung des Nutzers 2026-11-23
# Hinweise, die `kushim start` (Hintergrund-Thread) für die Stimme ablegt; die Sprach-Schleife sagt sie im Leerlauf einmal.
NOTICES: "deque[str]" = deque(maxlen=5)
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _checked_name(name: Any) -> str:
    """Rufname nach erneuter Prüfung mit `rufname.check`; ungültig oder Fehler beim Prüfen: `kushim`."""
    try:
        checked = rufname.check(name)
    except Exception:
        return rufname.DEFAULT
    return rufname.DEFAULT if checked.lower() == rufname.DEFAULT else checked


def mcp_config(python: str = sys.executable, name: str = rufname.DEFAULT, miro: bool = False) -> dict[str, Any]:
    """Ohne Miro genau ein Server: der Sprachkanal unter SERVER_NAME (kein alter Name daneben). Mit eigenem (geprüftem)
    Rufnamen kommt `--rufname <Name>` dazu; mit `kushim` oder einem ungültigen Namen genau der Eintrag ohne Rufnamen.
    `miro` (nur ein echtes True): zusätzlich der Eintrag MIRO_SERVER genau als `{"type": "http", "url": MIRO_MCP_URL}`
    (ohne headers, env oder command), und der Sprachkanal bekommt `--miro` (Anweisungen mit den Miro-Regeln)."""
    n = _checked_name(name)
    on = miro is True
    args = ["-m", "kushim.channel"] + ([] if n == rufname.DEFAULT else ["--rufname", n]) + (["--miro"] if on else [])
    servers: dict[str, Any] = {SERVER_NAME: {"command": python, "args": args}}
    if on:
        servers[MIRO_SERVER] = {"type": "http", "url": MIRO_MCP_URL}
    return {"mcpServers": servers}


def write_mcp_config(root: Path, python: str = sys.executable, name: str = rufname.DEFAULT, miro: bool = False) -> Path:
    """Schreibt `run/kushim-mcp.json` bei jedem Start komplett neu (atomar). Was vorher darin stand, etwa der alte
    Servername "kushim" von vor 2026-11-28 oder ein Miro-Eintrag eines früheren Starts, wird nie gelesen oder übernommen,
    sondern ersetzt."""
    path = root / CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(mcp_config(python, _checked_name(name), miro=miro is True), indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


class HookFehler(RuntimeError):
    """Der Selbsttest der Kanal-Sperre ist fehlgeschlagen: die kushim-Sitzung startet nicht."""


def _hook_entry(python: str, script: Path, timeout: int = AGENT_HOOK_TIMEOUT_S) -> dict[str, Any]:
    return {"type": "command", "command": str(Path(python).absolute()).replace("\\", "/"),
            "args": ["-I", str(Path(script).resolve()).replace("\\", "/")], "timeout": timeout}


KUSHIM_ROOT = Path(__file__).resolve().parents[3]   # Repo-Wurzel (src/kushim/channel/launch.py), Standard für `root`
# Bearbeitungswerkzeuge, denen die deny-Regeln der Sitzung die eigene Sperre verbieten (gilt auch für Unter-Agenten).
# Nur `Edit`: Claude Code 2.1.329 wertet Pfadregeln allein an `Edit(pfad)` aus ("Edit rules cover all file-editing tools") und
# meldet `Write(pfad)`, `MultiEdit(pfad)`, `NotebookEdit(pfad)` bei jedem Start als wirkungslos. Am 2026-11-28 nachgewiesen:
# mit der Edit-Regel wird auch ein Write nach run/ abgelehnt.
DENY_WERKZEUGE = ("Edit",)
_LAUFWERK = re.compile(r"^([A-Za-z]):(/.*)$")


def _deny_formen(pfad: Path, muster: str) -> list[str]:
    """Absoluter Pfad mit Vorwärtsstrichen als Pfadmuster für permissions (`//` = absolut). Mit Laufwerksbuchstaben in beiden
    Schreibweisen `//C:/…` und `//c/…` (welche Claude Code unter Windows erwartet, ist nicht belegt)."""
    basis = str(Path(pfad).resolve()).replace("\\", "/").rstrip("/")
    m = _LAUFWERK.match(basis + "/")
    if m:
        rest = m.group(2).rstrip("/")
        formen = [f"//{m.group(1).upper()}:{rest}/{muster}", f"//{m.group(1).lower()}{rest}/{muster}"]
    else:
        formen = ["//" + basis.lstrip("/") + "/" + muster]
    return list(dict.fromkeys(formen))


def deny_regeln(root: Path, folder: Path | None = None, kanal_code: bool = False) -> list[str]:
    """deny-Regeln der kushim-Sitzung: die Bearbeitungswerkzeuge (DENY_WERKZEUGE) dürfen `<root>/run/**` (Hook-Datei,
    MCP-Konfiguration, Sitzungsdaten) und `<folder>/.claude/settings*.json` (nur, wenn `folder` bekannt ist) nicht ändern.
    `kanal_code=True` sperrt zusätzlich `<root>/src/kushim/channel/**` (Standard aus; Entscheidung des Nutzers offen)."""
    muster = _deny_formen(Path(root) / "run", "**")
    if folder is not None:
        muster += _deny_formen(Path(folder) / ".claude", "settings*.json")
    if kanal_code:
        muster += _deny_formen(Path(root) / "src" / "kushim" / "channel", "**")
    muster = list(dict.fromkeys(muster))
    return [f"{werkzeug}({m})" for werkzeug in DENY_WERKZEUGE for m in muster]


def hook_settings(python: str = sys.executable, script: Path = AGENT_HOOK, kanal: Path = KANAL_HOOK,
                  root: Path = KUSHIM_ROOT, folder: Path | None = None, kanal_code: bool = False,
                  miro: bool = False) -> dict[str, Any]:
    """Genau die Schlüssel `hooks`, `permissions` (nur `deny`) und `disableClaudeAiConnectors` (true). Kein `allow`, kein
    `ask`, kein `defaultMode`: die Datei kann nichts freigeben, nur verbieten. Hooks: absoluter Pfad zu Python und zum Skript,
    `-I`, keine Shell (Exec-Form mit `args`). Der Agenten-Hook gibt nie Text aus und endet immer mit 0; der Kanal-Hook
    (`PreToolUse`, matcher KANAL_MATCHER, `onFailure: block` am Hook selbst) gibt nie stdout aus und endet mit 0 (Hauptfaden) oder 2
    (gesperrt). deny-Regeln: `deny_regeln(root, folder, kanal_code)`; mit `miro` (nur ein echtes True) dahinter zusätzlich die
    Namen aus MIRO_DENY_TOOLS als blanke Namen (zweite Sicherung neben `--disallowedTools`). Ohne Miro zeichengleich wie vorher."""
    hooks: dict[str, Any] = {event: [{"matcher": AGENT_MATCHER, "hooks": [_hook_entry(python, script)]}]
                             for event in AGENT_HOOK_EVENTS}
    hooks["PreToolUse"].append({"matcher": KANAL_MATCHER,        # onFailure gehört an den Hook (am Matcher wirkungslos)
                                "hooks": [{**_hook_entry(python, kanal, KANAL_HOOK_TIMEOUT_S), "onFailure": "block"}]})
    deny = deny_regeln(root, folder, kanal_code) + (list(MIRO_DENY_TOOLS) if miro is True else [])
    return {"hooks": hooks, "permissions": {"deny": deny}, "disableClaudeAiConnectors": True}


# Mit `disableAllHooks` (jede Quelle) oder `allowManagedHooksOnly` (nur aus verwalteten Quellen wirksam) würde Claude Code
# die Hooks aus `--settings` nicht ausführen (dann wäre die Kanal-Sperre offen).
HOOK_AUS_SCHLUESSEL = ("disableAllHooks", "allowManagedHooksOnly")
HOOK_AUS_UEBERALL = ("disableAllHooks",)
# Verwaltete Einstellungen unter Windows (belegt: Program Files; ProgramData wird zusätzlich gelesen, schadet nicht).
MANAGED_SETTINGS = (Path("C:/Program Files/ClaudeCode/managed-settings.json"),
                    Path("C:/ProgramData/ClaudeCode/managed-settings.json"))
MANAGED_SETTINGS_DIRS = (Path("C:/Program Files/ClaudeCode/managed-settings.d"),
                         Path("C:/ProgramData/ClaudeCode/managed-settings.d"))
# Registry: Wert `Settings` (Text mit JSON) unter diesen Schlüsseln, nur lesend.
REGISTRY_ORTE = (("HKLM", r"SOFTWARE\Policies\ClaudeCode"), ("HKCU", r"SOFTWARE\Policies\ClaudeCode"))
REGISTRY_WERT = "Settings"


class Quelle(NamedTuple):
    """Eine Einstellungsquelle: `name` ist der Pfad (Datei) oder der Registry-Ort (nur für die Meldung); `text` ist der
    gelesene Registry-Wert, bei Dateien None (dann wird `name` gelesen). `verwaltet`: verwaltete Quelle (Richtlinie)."""
    name: Path | str
    verwaltet: bool
    text: str | None = None


def einstellungs_dateien(folder: Path, home: Path | None = None, env: dict[str, str] | None = None) -> list[Path]:
    """Die nicht verwalteten Einstellungsdateien, die Claude Code für eine Sitzung im Ordner `folder` lesen kann: Nutzer
    (`~/.claude`, dazu `CLAUDE_CONFIG_DIR`, falls gesetzt) und Projekt (`.claude/settings.json`, `.claude/settings.local.json`).
    Die verwalteten liefert `verwaltete_dateien`."""
    home = Path.home() if home is None else Path(home)
    src = os.environ if env is None else env
    dateien = [home / ".claude" / "settings.json"]
    cfg = (src.get("CLAUDE_CONFIG_DIR") or "").strip()
    if cfg:
        dateien.append(Path(cfg) / "settings.json")
    dateien += [Path(folder) / ".claude" / "settings.json", Path(folder) / ".claude" / "settings.local.json"]
    return dateien


def verwaltete_dateien(managed: Iterable[Path] = MANAGED_SETTINGS,
                       managed_dirs: Iterable[Path] = MANAGED_SETTINGS_DIRS) -> list[Path]:
    """Verwaltete Dateien: `managed` und alle `*.json` in den Ordnern `managed_dirs` (sortiert). Fehlt ein Ordner oder ist er
    nicht lesbar, trägt er nichts bei."""
    dateien = [Path(p) for p in managed]
    for ordner in managed_dirs:
        try:
            dateien += sorted(p for p in Path(ordner).iterdir() if p.name.lower().endswith(".json"))
        except OSError:
            continue
    return dateien


def registry_lesen(hive: str, schluessel: str, wert: str) -> str | None:
    """Liest einen Registry-Wert nur lesend (`winreg`, Standardbibliothek). Text oder None: nicht Windows, Schlüssel oder Wert
    fehlt, anderer Typ als Text, jeder Fehler."""
    try:
        import winreg  # type: ignore[import-not-found]
        basis = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
        with winreg.OpenKey(basis, schluessel, 0, winreg.KEY_READ) as k:
            daten, _typ = winreg.QueryValueEx(k, wert)
    except Exception:                               # noqa: BLE001 (still: nichts gesetzt)
        return None
    return daten if isinstance(daten, str) else None


def registry_quellen(lesen: Callable[[str, str, str], Any] = registry_lesen) -> list[Quelle]:
    """Die Registry-Werte REGISTRY_ORTE/REGISTRY_WERT als verwaltete Quellen. `lesen` ist austauschbar (Tests); wirft es oder
    liefert es keinen Text, gilt der Ort als nicht gesetzt."""
    quellen = []
    for hive, schluessel in REGISTRY_ORTE:
        try:
            text = lesen(hive, schluessel, REGISTRY_WERT)
        except Exception:                           # noqa: BLE001
            text = None
        if isinstance(text, str):
            quellen.append(Quelle(f"{hive}\\{schluessel}\\{REGISTRY_WERT}", True, text))
    return quellen


def einstellungs_quellen(folder: Path, home: Path | None = None, env: dict[str, str] | None = None,
                         managed: Iterable[Path] = MANAGED_SETTINGS, managed_dirs: Iterable[Path] = MANAGED_SETTINGS_DIRS,
                         registry: Callable[[str, str, str], Any] = registry_lesen) -> list[Quelle]:
    """Alle Quellen für die Prüfung: Nutzer und Projekt (nicht verwaltet), dann verwaltete Dateien und Registry."""
    return ([Quelle(p, False) for p in einstellungs_dateien(folder, home, env)]
            + [Quelle(p, True) for p in verwaltete_dateien(managed, managed_dirs)]
            + registry_quellen(registry))


def hooks_abgeschaltet(quellen: Iterable[Quelle | Path]) -> tuple[Path | str, str] | None:
    """Rein und nur lesend: (Quelle, Schlüssel) der ersten Quelle, in der oben `disableAllHooks` (jede Quelle) oder
    `allowManagedHooksOnly` (nur verwaltete Quellen) auf `true` steht, sonst None. Ein bloßer Pfad gilt als nicht verwaltet.
    Fehlende, unlesbare oder kaputte Quellen gelten als "nichts gesetzt"; ein gleichnamiger Schlüssel tiefer zählt nicht.
    Vom Inhalt wird nichts zurückgegeben oder ausgegeben, nur Quelle und Schlüsselname."""
    for q in quellen:
        if not isinstance(q, Quelle):
            q = Quelle(Path(q), False)
        try:
            roh = Path(q.name).read_text(encoding="utf-8-sig") if q.text is None else q.text
            data = json.loads(roh[1:] if roh.startswith("\ufeff") else roh)
        except (OSError, ValueError, RecursionError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        for schluessel in (HOOK_AUS_SCHLUESSEL if q.verwaltet else HOOK_AUS_UEBERALL):
            if data.get(schluessel) is True:
                return q.name, schluessel
    return None


def pruefe_hook_einstellungen(quellen: Iterable[Quelle | Path]) -> None:
    """HookFehler, wenn eine Quelle Claude Code anweist, die Hooks nicht auszuführen (Sitzung startet nicht)."""
    fund = hooks_abgeschaltet(quellen)
    if fund is not None:
        quelle, schluessel = fund
        raise HookFehler(f"in {quelle} steht \"{schluessel}\": true, damit würde Claude Code die Kanal-Sperre nicht ausführen. "
                         f"Entferne den Eintrag oder setze ihn auf false")


class MiroErlaubnisFehler(HookFehler):
    """Eine Einstellungsquelle gibt ein Miro-Werkzeug frei, das nicht in MIRO_READ_TOOLS steht: die Sitzung startet nicht.
    Unterklasse von HookFehler, damit `cli._start_run` sie genauso behandelt (kein Start)."""


MIRO_PRAEFIX = f"mcp__{MIRO_SERVER}"
_REGEL_MAX = 80


def _regel_fuer_meldung(regel: str) -> str:
    """Regelname für die Meldung: nur druckbare Zeichen, höchstens _REGEL_MAX Zeichen (nichts weiter aus der Quelle)."""
    sauber = "".join(c if c.isprintable() else "?" for c in regel)
    return sauber if len(sauber) <= _REGEL_MAX else sauber[:_REGEL_MAX] + "…"


def miro_erlaubnis_gefunden(quellen: Iterable[Quelle | Path]) -> tuple[Path | str, str] | None:
    """Rein und nur lesend: (Quelle, Regel) des ersten Eintrags in `permissions.allow` einer Quelle, der mit `mcp__miro`
    beginnt (Groß- und Kleinschreibung egal, Leerzeichen am Rand egal; auch `mcp__miro` allein, mit Platzhalter oder Klammern)
    und nicht genau ein Name aus MIRO_READ_TOOLS ist, sonst None. Ein bloßer Pfad gilt als nicht verwaltet; geprüft wird jede
    Quelle. Fehlende, unlesbare oder kaputte Quellen gelten als "nichts gesetzt", ebenso ein `permissions` oder `allow` anderer
    Art und Einträge, die kein Text sind."""
    for q in quellen:
        if not isinstance(q, Quelle):
            q = Quelle(Path(q), False)
        try:
            roh = Path(q.name).read_text(encoding="utf-8-sig") if q.text is None else q.text
            data = json.loads(roh[1:] if roh.startswith("﻿") else roh)
        except (OSError, ValueError, RecursionError, TypeError):
            continue
        rechte = data.get("permissions") if isinstance(data, dict) else None
        erlaubt = rechte.get("allow") if isinstance(rechte, dict) else None
        if not isinstance(erlaubt, list):
            continue
        for regel in erlaubt:
            if not isinstance(regel, str):
                continue
            if regel.strip().lower().startswith(MIRO_PRAEFIX) and regel not in MIRO_READ_TOOLS:
                return q.name, regel
    return None


def pruefe_miro_erlaubnisse(quellen: Iterable[Quelle | Path]) -> None:
    """MiroErlaubnisFehler (ein HookFehler), wenn eine Quelle ein Miro-Werkzeug außerhalb von MIRO_READ_TOOLS freigibt
    (dann liefe es ohne Rückfrage, auch Ändern). Die Meldung nennt nur Quelle und Regelname."""
    fund = miro_erlaubnis_gefunden(quellen)
    if fund is not None:
        quelle, regel = fund
        raise MiroErlaubnisFehler(f"in {quelle} steht in permissions.allow \"{_regel_fuer_meldung(regel)}\", damit liefe ein "
                                  f"Miro-Werkzeug ohne Rückfrage. Entferne den Eintrag (Miro-Lesen gibt kushim selbst frei)")


def kanal_hook_selbsttest(python: str = sys.executable, script: Path = KANAL_HOOK,
                          run: Callable[..., Any] = subprocess.run) -> None:
    """Vor dem Start von Claude: den Kanal-Hook als echten Prozess zweimal aufrufen. Ohne `agent_id` muss er 0 mit leerem stdout
    ergeben, mit `agent_id` 2 mit leerem stdout. Sonst HookFehler (fail-closed: die Sitzung startet nicht)."""
    script = Path(script)
    if not (Path(python).is_file() and script.is_file()):
        raise HookFehler(f"Kanal-Sperre fehlt ({script.name} oder Python nicht gefunden)")
    basis = {"session_id": "selbsttest", "hook_event_name": "PreToolUse", "tool_name": f"mcp__{SERVER_NAME}__sprich",
             "tool_input": {"text": "Selbsttest"}, "tool_use_id": "selbsttest"}
    proben = ((basis, 0), (dict(basis, agent_id="selbsttest-agent", agent_type="general-purpose"), 2))
    for eingabe, erwartet in proben:
        try:
            r = run([str(Path(python).absolute()), "-I", str(script.resolve())], input=json.dumps(eingabe).encode("utf-8"),
                    capture_output=True, timeout=KANAL_HOOK_TEST_TIMEOUT_S, check=False, shell=False, **hidden())
        except (OSError, subprocess.SubprocessError) as e:
            raise HookFehler(f"Kanal-Sperre ließ sich nicht starten ({type(e).__name__})") from None
        code, out = getattr(r, "returncode", None), getattr(r, "stdout", None)
        if code != erwartet or out not in (b"", ""):
            fall = "Hauptfaden" if erwartet == 0 else "Unter-Agent"
            raise HookFehler(f"Kanal-Sperre arbeitet nicht wie erwartet (Probe {fall}: Exit {code}, erwartet {erwartet})")


def write_hook_settings(root: Path, python: str = sys.executable, folder: Path | None = None,
                        kanal_code: bool = False, miro: bool = False) -> Path:
    """Schreibt `run/kushim-hooks.json` bei jedem Start komplett neu (atomar); nichts aus einer alten Datei wird übernommen.
    `folder`: Arbeitsordner der Sitzung (für die deny-Regel auf `.claude/settings*.json`). `miro`: siehe `hook_settings`."""
    path = root / HOOK_SETTINGS
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    data = hook_settings(python, root=root, folder=folder, kanal_code=kanal_code, miro=miro is True)
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def clear_agents(root: Path) -> None:
    """Leert `run/agents.jsonl` (beim Start von kushim): Einträge einer früheren Sitzung gelten nie für diese."""
    path = root / AGENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(b"")
    os.replace(tmp, path)


def read_session(root: Path) -> str | None:
    """Sitzungs-ID der zuletzt gestarteten kushim-Sitzung (nur eine echte UUID, sonst None)."""
    try:
        sid = (root / SESSION_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return sid if _UUID.match(sid) else None


def job_id(session_id: str) -> str:
    """Kurze Job-ID, unter der `claude stop`/`attach` eine Hintergrund-Sitzung kennen (erste 8 Zeichen der Sitzungs-ID;
    so in `claude agents --json` von Claude Code 2.1.311 zu sehen). Die volle ID findet `claude stop` nicht."""
    return session_id.split("-")[0]


def check_options(model: str, effort: str) -> tuple[str, str]:
    """Modell und Aufwand aus config.toml [claude] prüfen (fester Satz; leer = Standard von Claude Code). ValueError sonst."""
    model, effort = (model or "").strip().lower(), (effort or "").strip().lower()
    if model and model not in MODELS:
        raise ValueError(f"model {model!r} nicht erlaubt (erlaubt: {', '.join(MODELS)} oder leer)")
    if effort and effort not in EFFORTS:
        raise ValueError(f"effort {effort!r} nicht erlaubt (erlaubt: {', '.join(EFFORTS)} oder leer)")
    return model, effort


def claude_argv(exe: Path, config: Path, session_id: str, model: str = "", effort: str = "",
                settings: Path | None = None, miro: bool = False) -> list[str]:
    """`--allowedTools` gibt genau die drei kushim-Werkzeuge frei (Stimme, Anzeige und Vorschlag, ohne andere Wirkung). Ohne diese
    Freigabe wartet jedes `sprich` auf eine Rückfrage im Claude-Fenster, und der Nutzer hört nichts. Alles andere fragt weiter.
    `model`/`effort` (geprüft, leer = Standard) wählen Modell und Aufwand der kushim-Sitzung. `settings`: die erzeugte
    Hook-Datei (`--settings`, nur Hooks der Agenten-Übersicht); ohne sie fehlt das Flag.
    `miro` (nur ein echtes True): an `--allowedTools` hängen hinter den drei kushim-Werkzeugen die Miro-Lesewerkzeuge
    (MIRO_READ_TOOLS), und `--disallowedTools` sperrt MIRO_DENY_TOOLS (gleiche Form: ein Wert, durch Kommas getrennt).
    Ohne Miro ist die Liste genau wie vorher (kein `--disallowedTools`)."""
    model, effort = check_options(model, effort)
    on = miro is True
    options = (["--model", model] if model else []) + (["--effort", effort] if effort else [])
    extra = ["--settings", str(settings)] if settings is not None else []
    allowed = ALLOWED_TOOLS + (MIRO_READ_TOOLS if on else ())
    denied = ["--disallowedTools", ",".join(MIRO_DENY_TOOLS)] if on else []
    return [str(exe), "--session-id", session_id, "--name", SESSION_NAME, "--strict-mcp-config", "--mcp-config", str(config),
            *extra, *options, "--allowedTools", ",".join(allowed), *denied,
            "--dangerously-load-development-channels", f"server:{SERVER_NAME}"]


def visible(argv: list[str]) -> list[str]:
    """Windows: in einem `cmd`-Fenster, das offen bleibt (auch wenn Claude sich in den Hintergrund-Dienst abkoppelt)."""
    if os.name != "nt":
        return argv
    return ["cmd.exe", "/k", "title", WINDOW_TITLE, "&", *argv]


# Variablen, mit denen Claude Code Hooks aus eigenen Dateien abschalten oder die Sitzung einschränken kann (dann wäre die
# Kanal-Sperre offen). Gezielt diese, nicht pauschal alle CLAUDE_CODE_*.
ENV_OHNE = frozenset({"CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SAFE_MODE", "CLAUDE_CODE_PERSONAL_HOOKS_OFF",
                      "CLAUDE_CODE_RESTRICT_PERSONAL_CONFIG", "CLAUDE_CODE_RESTRICTED", "CLAUDE_CODE_DISABLE_HOOK_FORWARDING"})


def claude_env(base: dict[str, str] | None = None) -> dict[str, str]:
    # Ohne ENV_OHNE (Groß- und Kleinschreibung egal): etwa im einfachen Modus führte Claude Code die Hooks aus `--settings`
    # nicht aus. Nur hier (kushim-Sitzung: Start, attach, stop); `clean_env` für andere Aufrufer bleibt unverändert.
    env = {k: v for k, v in clean_env(base).items() if k.upper() not in ENV_OHNE}
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    # Ohne Telemetrie lädt Claude Code keine Funktionsschalter, und der Schalter für Channels gilt als aus ("channels feature
    # is not currently available", alle kushim-Sitzungen bis 2026-11-23). Diese Variable lässt Claude Code die lokal
    # zwischengespeicherten Schalter lesen, ohne Telemetrie einzuschalten (Option b, Entscheidung des Nutzers 2026-11-23;
    # Option a wäre, DISABLE_NONESSENTIAL_TRAFFIC wegzulassen, siehe README).
    env["CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF"] = "1"
    return env


def launch(exe: Path, folder: Path, root: Path, popen: Callable[..., Any] = subprocess.Popen,
           model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
           hook_test: Callable[[], None] | None = None, name: str = rufname.DEFAULT, miro: bool = False) -> Any:
    """Startet Claude Code mit dem Channel im Ordner `folder` in einem eigenen Fenster (bewusst sichtbar: das ist die Oberfläche).
    Gibt den Fensterprozess zurück; seine Sitzungs-ID steht danach in `run/claude-session.txt`.
    `hook_test`: Selbsttest der Kanal-Sperre; mit dem echten Popen immer `kanal_hook_selbsttest` und danach
    `pruefe_hook_einstellungen` für die Einstellungsdateien von `folder` (beides nicht abschaltbar), Tests mit einem
    Ersatz-Popen setzen ihn selbst. Wirft HookFehler, bevor irgendetwas gestartet wird.
    `miro` (nur ein echtes True, aus config.toml [miro] aktiv): Miro-Eintrag in der MCP-Datei, Miro-Regeln im Startbefehl,
    Miro-Sperrliste auch in der Einstellungsdatei, und vor dem Start `pruefe_miro_erlaubnisse` über dieselben Quellen."""
    miro = miro is True
    argv_check = check_options(model, effort)                 # vor jeder Datei-Änderung: ungültige Werte starten nichts
    if hook_test is None and popen is subprocess.Popen:
        def hook_test() -> None:
            kanal_hook_selbsttest()
            quellen = einstellungs_quellen(folder)
            pruefe_hook_einstellungen(quellen)
            if miro:
                pruefe_miro_erlaubnisse(quellen)              # keine fremde Freigabe für Miro-Werkzeuge außer Lesen
    if hook_test is not None:
        hook_test()                                           # fail-closed: ohne funktionierende Sperre kein Start
    config = write_mcp_config(root, name=_checked_name(name), miro=miro)   # Rufname nur als geprüftes Argument des Kanal-Servers
    settings = write_hook_settings(root, folder=folder, miro=miro)   # Hooks, deny-Regeln, ohne Konnektoren; bei jedem Start neu
    clear_agents(root)                                        # Agenten der vorigen Sitzung nicht als diese zeigen
    (root / "run" / "channel.json").unlink(missing_ok=True)   # alte Angabe weg: der Channel dieser Sitzung trägt sich als erster ein
    (root / USAGE_FILE).unlink(missing_ok=True)               # Verbrauch der vorigen Sitzung nicht als diesen zeigen (E2b)
    sid = str(uuid.uuid4())
    (root / SESSION_FILE).write_text(sid, encoding="utf-8")
    flags = CREATE_NEW_CONSOLE if os.name == "nt" else 0
    return popen(visible(claude_argv(exe, config, sid, *argv_check, settings=settings, miro=miro)), cwd=str(folder), env=claude_env(),
                 creationflags=flags)


def show(exe: Path, root: Path, popen: Callable[..., Any] = subprocess.Popen) -> Any:
    """Holt die laufende kushim-Sitzung von Claude Code in ein sichtbares Fenster zurück. None, wenn keine bekannt ist."""
    sid = read_session(root)
    if sid is None:
        return None
    flags = CREATE_NEW_CONSOLE if os.name == "nt" else 0
    return popen(visible([str(exe), "attach", job_id(sid)]), env=claude_env(), creationflags=flags)


def stop(exe: Path, root: Path, run: Callable[..., Any] = subprocess.run) -> bool:
    """Beendet die kushim-Sitzung von Claude Code (`claude stop <id>`; der Verlauf bleibt erhalten). True, wenn eine bekannt war."""
    sid = read_session(root)
    if sid is None:
        return False
    try:
        run([str(exe), "stop", job_id(sid)], capture_output=True, text=True, timeout=20, check=False, env=claude_env(), **hidden())
    except (OSError, subprocess.SubprocessError):
        pass
    (root / SESSION_FILE).unlink(missing_ok=True)
    return True

def request_restart(root: Path) -> Path:
    """Bittet das laufende `kushim start` um einen Neustart (nur auf ausdrücklichen Befehl des Nutzers, siehe Skill
    kushim-restart). Die Marke enthält nichts, nur ihr Vorhandensein zählt; `kushim start` löscht sie und startet neu."""
    path = root / RESTART_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("restart", encoding="utf-8")
    return path


def restart_requested(root: Path) -> bool:
    """Liegt eine Neustart-Marke vor? Wenn ja, wird sie dabei gelöscht (einmalig)."""
    path = root / RESTART_FILE
    if not path.is_file():
        return False
    path.unlink(missing_ok=True)
    return True


def restart_argv(folder_name: str, mic: str | None = None, out: str | None = None, no_ui: bool = False,
                 python: str = sys.executable, vollbild: bool = False) -> list[str]:
    """Befehlszeile für das neue `kushim start` (gleicher Ordner, gleiche Geräte, mit oder ohne Oberfläche und Vollbild).
    Nur feste Teile und die schon geprüften Werte."""
    return [python, "-c", "import sys; from kushim.cli import main; sys.exit(main())", "start", folder_name,
            *(["--mic", mic] if mic else []), *(["--out", out] if out else []), *(["--no-ui"] if no_ui else []),
            *(["--vollbild"] if vollbild else [])]


def restart_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Umgebung für das neue `kushim start`: die eigene, vollständig (kushim braucht z. B. KUSHIM_CONFIG und KUSHIM_VAULT_KEY;
    `clean_env` ist nur für Claude gedacht und filtert sie heraus). Ohne die Claude-Kennzeichen, sonst lehnt `kushim start`
    den Start ab. Die Umgebung für Claude baut `kushim start` später selbst, gefiltert über `claude_env()`.
    RESTARTED_ENV markiert den Prozess als Neustart: bricht er früh ab, bleibt sein Fenster bis zu einem Tastendruck offen."""
    env = dict(os.environ if base is None else base)
    for name in ("CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION"):
        env.pop(name, None)
    env[RESTARTED_ENV] = "1"
    return env


def restart(argv: list[str], popen: Callable[..., Any] = subprocess.Popen) -> Any:
    """Startet `kushim start` neu in einem eigenen Fenster. Erst aufrufen, wenn das alte vollständig beendet ist (Mikrofon, Port).
    `argv` ist eine Liste (keine Shell, kein Befehls-String)."""
    flags = CREATE_NEW_CONSOLE if os.name == "nt" else 0
    return popen(list(argv), env=restart_env(), creationflags=flags)

