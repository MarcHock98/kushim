"""Claude Code mit dem kushim-Channel starten, zeigen und beenden (Roadmap v2 B5).

Gestartet wird `claude --session-id <uuid> --name kushim --strict-mcp-config --mcp-config run/kushim-mcp.json
--dangerously-load-development-channels server:nutzer` im freigegebenen Arbeitsordner, unter Windows in einem eigenen
`cmd`-Fenster ("kushim-Claude"), das offen bleibt. `--strict-mcp-config` lädt nur den Sprachkanal-Server `nutzer` (keine anderen MCP-Server
oder Konnektoren). Claude zeigt beim Start einen Bestätigungsdialog für den Entwicklungs-Channel; den bestätigt der Nutzer.
Claude Code führt Sitzungen über einen Hintergrund-Dienst aus: Ohne Fenster liefe die Sitzung unsichtbar weiter. Darum merkt
sich kushim die Sitzungs-ID (`run/claude-session.txt`), beendet die Sitzung, wenn das Fenster geschlossen wird oder kushim endet
(`claude stop <id>`), und holt sie auf Wunsch zurück (`claude attach <id>`).
Umgebung: `clean_env()` (keine fremden Schlüssel) plus `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` (keine Telemetrie) und
`CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF=1` (Channel-Schalter aus dem lokalen Zwischenspeicher, siehe `claude_env`).
Modell und Aufwand: `--model sonnet --effort high` (config.toml [claude] model/effort, fester Satz, leer = Standard).
Agenten-Übersicht: `--settings run/kushim-hooks.json`, bei jedem Start neu erzeugt (`write_hook_settings`). Die Datei enthält NUR
Hooks (keine Freigaben, keine anderen Einstellungen): `PreToolUse`, `PostToolUse` und `PostToolUseFailure` mit dem matcher
`Agent|Task` rufen `channel/agent_hook.py` mit kushims Python und `-I` auf (Exec-Form, keine Shell, absolute Pfade). Das Skript
hängt je Start und Ende eines Unter-Agenten eine Zeile an `run/agents.jsonl` an; `launch` leert die Datei bei jedem Start.
Sperre für Unter-Agenten: ein zweiter `PreToolUse`-Eintrag mit dem matcher `mcp__nutzer__.*` ruft `channel/kanal_hook.py` auf
(gleiche Exec-Form). Er endet mit 2 (gesperrt), sobald die Eingabe ein `agent_id` trägt (Aufruf aus einem Unter-Agenten) oder
nicht lesbar ist; nur im Hauptfaden endet er still mit 0. Vor dem Start prüft `kanal_hook_selbsttest` das am echten Prozess;
schlägt das fehl, startet die Sitzung nicht (`HookFehler`). Ebenso nicht, wenn eine Einstellungsdatei (`einstellungs_dateien`)
`disableAllHooks` oder `allowManagedHooksOnly` auf true setzt (`pruefe_hook_einstellungen`); `claude_env` lässt
`CLAUDE_CODE_SIMPLE` weg. Der Kanal-Hook hat eine eigene Zeitgrenze (KANAL_HOOK_TIMEOUT_S, 30 s).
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
from typing import Any, Callable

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


def mcp_config(python: str = sys.executable, name: str = rufname.DEFAULT) -> dict[str, Any]:
    """Genau ein Server: der Sprachkanal unter SERVER_NAME (kein alter Name daneben). Mit eigenem (geprüftem) Rufnamen
    kommt `--rufname <Name>` dazu; mit `kushim` oder einem ungültigen Namen genau der Eintrag ohne Rufnamen."""
    n = _checked_name(name)
    args = ["-m", "kushim.channel"] + ([] if n == rufname.DEFAULT else ["--rufname", n])
    return {"mcpServers": {SERVER_NAME: {"command": python, "args": args}}}


def write_mcp_config(root: Path, python: str = sys.executable, name: str = rufname.DEFAULT) -> Path:
    """Schreibt `run/kushim-mcp.json` bei jedem Start komplett neu (atomar). Was vorher darin stand, etwa der alte
    Servername "kushim" von vor 2026-11-28, wird nie gelesen oder übernommen, sondern ersetzt."""
    path = root / CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(mcp_config(python, _checked_name(name)), indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


class HookFehler(RuntimeError):
    """Der Selbsttest der Kanal-Sperre ist fehlgeschlagen: die kushim-Sitzung startet nicht."""


def _hook_entry(python: str, script: Path, timeout: int = AGENT_HOOK_TIMEOUT_S) -> dict[str, Any]:
    return {"type": "command", "command": str(Path(python).absolute()).replace("\\", "/"),
            "args": ["-I", str(Path(script).resolve()).replace("\\", "/")], "timeout": timeout}


def hook_settings(python: str = sys.executable, script: Path = AGENT_HOOK, kanal: Path = KANAL_HOOK) -> dict[str, Any]:
    """Nur Hooks: absoluter Pfad zu Python und zum Skript, `-I`, keine Shell (Exec-Form mit `args`). Keine `permissions`, kein
    `allow`: die Datei kann nichts freigeben. Der Agenten-Hook gibt nie Text aus und endet immer mit 0; der Kanal-Hook
    (`PreToolUse`, matcher KANAL_MATCHER) gibt nie stdout aus und endet mit 0 (Hauptfaden) oder 2 (gesperrt)."""
    hooks: dict[str, Any] = {event: [{"matcher": AGENT_MATCHER, "hooks": [_hook_entry(python, script)]}]
                             for event in AGENT_HOOK_EVENTS}
    hooks["PreToolUse"].append({"matcher": KANAL_MATCHER, "hooks": [_hook_entry(python, kanal, KANAL_HOOK_TIMEOUT_S)]})
    return {"hooks": hooks}


# Schlüssel, mit denen Claude Code die Hooks aus `--settings` nicht ausführen würde (dann wäre die Kanal-Sperre offen).
HOOK_AUS_SCHLUESSEL = ("disableAllHooks", "allowManagedHooksOnly")
# Verwaltete Einstellungen unter Windows: welcher der beiden Pfade gilt, ist nicht belegt; beide werden versucht.
MANAGED_SETTINGS = (Path("C:/Program Files/ClaudeCode/managed-settings.json"),
                    Path("C:/ProgramData/ClaudeCode/managed-settings.json"))


def einstellungs_dateien(folder: Path, home: Path | None = None, env: dict[str, str] | None = None,
                         managed: tuple[Path, ...] = MANAGED_SETTINGS) -> list[Path]:
    """Die Einstellungsdateien, die Claude Code für eine Sitzung im Ordner `folder` lesen kann: Nutzer (`~/.claude`, dazu
    `CLAUDE_CONFIG_DIR`, falls gesetzt), Projekt (`.claude/settings.json`, `.claude/settings.local.json`) und verwaltet."""
    home = Path.home() if home is None else Path(home)
    src = os.environ if env is None else env
    dateien = [home / ".claude" / "settings.json"]
    cfg = (src.get("CLAUDE_CONFIG_DIR") or "").strip()
    if cfg:
        dateien.append(Path(cfg) / "settings.json")
    dateien += [Path(folder) / ".claude" / "settings.json", Path(folder) / ".claude" / "settings.local.json", *managed]
    return dateien


def hooks_abgeschaltet(dateien: list[Path]) -> tuple[Path, str] | None:
    """Rein und nur lesend: (Datei, Schlüssel) der ersten Datei, in der oben `disableAllHooks` oder `allowManagedHooksOnly`
    auf `true` steht, sonst None. Fehlende, unlesbare oder kaputte Dateien gelten als "nichts gesetzt"; ein gleichnamiger
    Schlüssel tiefer in der Datei zählt nicht. Vom Inhalt wird nichts zurückgegeben oder ausgegeben."""
    for pfad in dateien:
        try:
            data = json.loads(Path(pfad).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        for schluessel in HOOK_AUS_SCHLUESSEL:
            if data.get(schluessel) is True:
                return Path(pfad), schluessel
    return None


def pruefe_hook_einstellungen(dateien: list[Path]) -> None:
    """HookFehler, wenn eine Einstellungsdatei Claude Code anweist, die Hooks nicht auszuführen (Sitzung startet nicht)."""
    fund = hooks_abgeschaltet(dateien)
    if fund is not None:
        pfad, schluessel = fund
        raise HookFehler(f"in {pfad} steht \"{schluessel}\": true, damit würde Claude Code die Kanal-Sperre nicht ausführen. "
                         f"Entferne den Eintrag oder setze ihn auf false")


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


def write_hook_settings(root: Path, python: str = sys.executable) -> Path:
    """Schreibt `run/kushim-hooks.json` bei jedem Start komplett neu (atomar); nichts aus einer alten Datei wird übernommen."""
    path = root / HOOK_SETTINGS
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(hook_settings(python), indent=2), encoding="utf-8")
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
                settings: Path | None = None) -> list[str]:
    """`--allowedTools` gibt genau die drei kushim-Werkzeuge frei (Stimme, Anzeige und Vorschlag, ohne andere Wirkung). Ohne diese
    Freigabe wartet jedes `sprich` auf eine Rückfrage im Claude-Fenster, und der Nutzer hört nichts. Alles andere fragt weiter.
    `model`/`effort` (geprüft, leer = Standard) wählen Modell und Aufwand der kushim-Sitzung. `settings`: die erzeugte
    Hook-Datei (`--settings`, nur Hooks der Agenten-Übersicht); ohne sie fehlt das Flag."""
    model, effort = check_options(model, effort)
    options = (["--model", model] if model else []) + (["--effort", effort] if effort else [])
    extra = ["--settings", str(settings)] if settings is not None else []
    return [str(exe), "--session-id", session_id, "--name", SESSION_NAME, "--strict-mcp-config", "--mcp-config", str(config),
            *extra, *options, "--allowedTools", ",".join(ALLOWED_TOOLS),
            "--dangerously-load-development-channels", f"server:{SERVER_NAME}"]


def visible(argv: list[str]) -> list[str]:
    """Windows: in einem `cmd`-Fenster, das offen bleibt (auch wenn Claude sich in den Hintergrund-Dienst abkoppelt)."""
    if os.name != "nt":
        return argv
    return ["cmd.exe", "/k", "title", WINDOW_TITLE, "&", *argv]


def claude_env(base: dict[str, str] | None = None) -> dict[str, str]:
    # Ohne CLAUDE_CODE_SIMPLE: im einfachen Modus führte Claude Code die Hooks aus `--settings` nicht aus, die Kanal-Sperre
    # wäre offen. Nur hier (kushim-Sitzung: Start, attach, stop); `clean_env` für andere Aufrufer bleibt unverändert.
    env = {k: v for k, v in clean_env(base).items() if k.upper() != "CLAUDE_CODE_SIMPLE"}
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    # Ohne Telemetrie lädt Claude Code keine Funktionsschalter, und der Schalter für Channels gilt als aus ("channels feature
    # is not currently available", alle kushim-Sitzungen bis 2026-11-23). Diese Variable lässt Claude Code die lokal
    # zwischengespeicherten Schalter lesen, ohne Telemetrie einzuschalten (Option b, Entscheidung des Nutzers 2026-11-23;
    # Option a wäre, DISABLE_NONESSENTIAL_TRAFFIC wegzulassen, siehe README).
    env["CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF"] = "1"
    return env


def launch(exe: Path, folder: Path, root: Path, popen: Callable[..., Any] = subprocess.Popen,
           model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT,
           hook_test: Callable[[], None] | None = None, name: str = rufname.DEFAULT) -> Any:
    """Startet Claude Code mit dem Channel im Ordner `folder` in einem eigenen Fenster (bewusst sichtbar: das ist die Oberfläche).
    Gibt den Fensterprozess zurück; seine Sitzungs-ID steht danach in `run/claude-session.txt`.
    `hook_test`: Selbsttest der Kanal-Sperre; mit dem echten Popen immer `kanal_hook_selbsttest` und danach
    `pruefe_hook_einstellungen` für die Einstellungsdateien von `folder` (beides nicht abschaltbar), Tests mit einem
    Ersatz-Popen setzen ihn selbst. Wirft HookFehler, bevor irgendetwas gestartet wird."""
    argv_check = check_options(model, effort)                 # vor jeder Datei-Änderung: ungültige Werte starten nichts
    if hook_test is None and popen is subprocess.Popen:
        def hook_test() -> None:
            kanal_hook_selbsttest()
            pruefe_hook_einstellungen(einstellungs_dateien(folder))
    if hook_test is not None:
        hook_test()                                           # fail-closed: ohne funktionierende Sperre kein Start
    config = write_mcp_config(root, name=_checked_name(name))   # Rufname nur als geprüftes Argument des Kanal-Servers
    settings = write_hook_settings(root)                      # nur Hooks für die Agenten-Übersicht, bei jedem Start neu
    clear_agents(root)                                        # Agenten der vorigen Sitzung nicht als diese zeigen
    (root / "run" / "channel.json").unlink(missing_ok=True)   # alte Angabe weg: der Channel dieser Sitzung trägt sich als erster ein
    (root / USAGE_FILE).unlink(missing_ok=True)               # Verbrauch der vorigen Sitzung nicht als diesen zeigen (E2b)
    sid = str(uuid.uuid4())
    (root / SESSION_FILE).write_text(sid, encoding="utf-8")
    flags = CREATE_NEW_CONSOLE if os.name == "nt" else 0
    return popen(visible(claude_argv(exe, config, sid, *argv_check, settings=settings)), cwd=str(folder), env=claude_env(),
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

