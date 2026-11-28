"""Hook der kushim-Claude-Sitzung für die Agenten-Übersicht: eine Zeile je Start und Ende eines Unter-Agenten.

Eingetragen nur in die pro Start erzeugte `run/kushim-hooks.json` (`launch.write_hook_settings`, `--settings`), also nur für die
Sitzung, die `kushim start` öffnet. Claude Code startet das Skript in Exec-Form ohne Shell:
    {"type": "command", "command": "<kushims python.exe>", "args": ["-I", "<absoluter Pfad zu dieser Datei>"], "timeout": 5}
für `PreToolUse`, `PostToolUse` und `PostToolUseFailure` mit dem matcher `Agent|Task` (Werkzeugname in Claude Code 2.1.329:
`Agent`, früher `Task`). Eingabe auf stdin, laut 2.1.329: `hook_event_name`, `tool_name`, `tool_input` (`description`,
`prompt`, `subagent_type`, `model`, ...), `tool_use_id`; bei `PostToolUse` zusätzlich `tool_response` (beim Agenten mit
`status`, z. B. "completed" oder "async_launched"), bei `PostToolUseFailure` `error` und `is_interrupt`.

Ausgabe: genau eine JSON-Zeile, angehängt an `<kushim>/run/agents.jsonl` (der Ordner wird nicht angelegt):
    {"ts": float, "ereignis": "start"|"ende", "id": 16 Hex-Zeichen, "aufgabe": str, "typ": str, "modell": str, "ok": bool|null}
- `id` ist ein Kurz-Hash (SHA-256, 16 Hex-Zeichen) der `tool_use_id`, nie die rohe Kennung.
- `aufgabe` ist nur die `description`: Steuer- und Formatzeichen raus, eine Zeile, höchstens 80 Zeichen. Den Prompt des Agenten
  und seine Antwort speichert das Skript NIE.
- `typ` (subagent_type) nur `[A-Za-z0-9 ._:-]`, höchstens 40 Zeichen; `modell` nur aus MODELLE, sonst "".
- `ok`: bei "start" null; bei "ende" true, wenn `PostToolUse` und der Status fehlt oder "completed" ist; sonst false
  (Fehler, Unterbrechung, ein trotz Regel im Hintergrund gestarteter Agent "async_launched").

Regeln: nur Standardbibliothek, importiert kein `kushim`-Paket (Start mit `-I`). Schreibt NIE etwas auf stdout oder stderr und
endet IMMER mit 0: der Hook erteilt keine Freigabe, blockiert nichts und gibt Claude keinen Text. Hartes Zeitlimit
(ZEITLIMIT_S, danach `os._exit(0)`), Sperre beim Anhängen höchstens SPERRE_S (auch wenn ein anderer Hook die Sperrdatei gerade
löscht und Windows das Anlegen kurz mit PermissionError ablehnt, wird bis dahin weiter versucht). Die Datei wird begrenzt: ab
MAX_ZEILEN Zeilen bzw. MAX_BYTES Bytes werden keine neuen "start"-Zeilen mehr angehängt, "ende"-Zeilen aber weiter bis zur
harten Grenze (doppelt so hoch), damit kein schon angezeigter Agent für immer "läuft". Beim Start von kushim wird sie geleert
(`launch.launch`).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]          # <kushim>/src/kushim/channel/agent_hook.py -> <kushim>
DATEI = Path("run") / "agents.jsonl"
WERKZEUGE = frozenset({"Agent", "Task"})
EREIGNISSE = {"PreToolUse": "start", "PostToolUse": "ende", "PostToolUseFailure": "ende"}
MODELLE = frozenset({"sonnet", "opus", "haiku", "fable", "inherit"})
MAX_EINGABE = 4 * 1024 * 1024
MAX_AUFGABE = 80
MAX_TYP = 40
MAX_ZEILEN = 200
MAX_BYTES = 64 * 1024
HART = 2                                            # harte Grenze für "ende"-Zeilen: HART * MAX_ZEILEN bzw. HART * MAX_BYTES
ZEITLIMIT_S = 2.0
SPERRE_S = 0.5
SPERRE_ALT_S = 5.0                                  # eine Sperre, die so alt ist, gilt als liegengeblieben
_TYP_ZEICHEN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ._:-")


def bereinige(text: Any, limit: int = MAX_AUFGABE) -> str:
    """Eine Zeile Anzeigetext: Steuer-, Format-, Trenn-, Privat- und nicht belegte Zeichen raus, Leerraum zu einem Leerzeichen."""
    if not isinstance(text, str):
        return ""
    text = text[: limit * 8]
    teile = []
    for c in text:
        kat = unicodedata.category(c)
        if c.isspace() or kat in ("Zl", "Zp"):
            teile.append(" ")
        elif kat[0] == "C":                         # Cc, Cf (z. B. Richtungszeichen), Cs, Co, Cn
            continue
        else:
            teile.append(c)
    return " ".join("".join(teile).split())[:limit].strip()


def kurz_id(tool_use_id: Any) -> str:
    if not isinstance(tool_use_id, str) or not tool_use_id or len(tool_use_id) > 200:
        return ""
    return hashlib.sha256(tool_use_id.encode("utf-8", "replace")).hexdigest()[:16]


def _typ(value: Any) -> str:
    text = bereinige(value, MAX_TYP)
    return text if all(c in _TYP_ZEICHEN for c in text) else ""


def _ok(data: dict[str, Any]) -> bool:
    if data.get("hook_event_name") != "PostToolUse":
        return False
    antwort = data.get("tool_response")
    status = antwort.get("status") if isinstance(antwort, dict) else None
    return status is None or status == "completed"


def zeile(data: Any, now: float | None = None) -> dict[str, Any] | None:
    """Die anzuhängende Zeile oder None (fremdes Werkzeug, anderes Ereignis, keine Kennung)."""
    if not isinstance(data, dict) or data.get("tool_name") not in WERKZEUGE:
        return None
    ereignis = EREIGNISSE.get(data.get("hook_event_name"))  # type: ignore[arg-type]
    rid = kurz_id(data.get("tool_use_id"))
    if ereignis is None or not rid:
        return None
    eingabe = data.get("tool_input")
    eingabe = eingabe if isinstance(eingabe, dict) else {}
    modell = eingabe.get("model")
    ts = time.time() if now is None else now
    return {"ts": round(ts, 3) if math.isfinite(ts) else 0.0, "ereignis": ereignis, "id": rid,
            "aufgabe": bereinige(eingabe.get("description")), "typ": _typ(eingabe.get("subagent_type")),
            "modell": modell if isinstance(modell, str) and modell in MODELLE else "",
            "ok": None if ereignis == "start" else _ok(data)}


def _sperre(pfad: Path, bis: float) -> bool:
    while True:
        try:
            os.close(os.open(pfad, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - pfad.stat().st_mtime > SPERRE_ALT_S:
                    pfad.unlink()
                    continue
            except OSError:
                pass
        except PermissionError:
            pass                                    # Windows: die Sperrdatei wird gerade gelöscht; gleich noch einmal
        except OSError:
            return False
        if time.monotonic() >= bis:
            return False
        time.sleep(0.01)


def haenge_an(root: Path, eintrag: dict[str, Any]) -> bool:
    """Hängt die Zeile an, wenn `run/` da ist und die Grenzen nicht erreicht sind. True, wenn geschrieben."""
    ziel = root / DATEI
    if not ziel.parent.is_dir():
        return False
    raw = (json.dumps(eintrag, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    sperre = ziel.with_name(ziel.name + ".lock")
    if not _sperre(sperre, time.monotonic() + SPERRE_S):
        return False
    try:
        try:
            with open(ziel, "rb") as f:
                alt = f.read(HART * MAX_BYTES + 1)
        except FileNotFoundError:
            alt = b""
        faktor = HART if eintrag.get("ereignis") == "ende" else 1     # "ende" darf über die weiche Grenze hinaus
        if len(alt) + len(raw) > MAX_BYTES * faktor or alt.count(b"\n") >= MAX_ZEILEN * faktor:
            return False
        with open(ziel, "ab") as f:
            f.write(raw)
        return True
    finally:
        try:
            sperre.unlink()
        except OSError:
            pass


def lauf(eingabe: bytes, root: Path = ROOT, now: float | None = None) -> bool:
    """Kern ohne Prozess-Drumherum (für Tests). Wirft nie."""
    try:
        if len(eingabe) > MAX_EINGABE:
            return False
        eintrag = zeile(json.loads(eingabe.decode("utf-8", "replace")), now)
        return eintrag is not None and haenge_an(root, eintrag)
    except Exception:                               # noqa: BLE001 (der Hook darf Claude Code nie stören)
        return False


def main() -> int:
    try:
        stumm = open(os.devnull, "w", encoding="utf-8")
        sys.stdout = sys.stderr = stumm              # nie Text an Claude Code, auch nicht bei einem Fehler
    except Exception:                               # noqa: BLE001
        pass
    try:
        uhr = threading.Timer(ZEITLIMIT_S, os._exit, (0,))
        uhr.daemon = True
        uhr.start()
    except Exception:                               # noqa: BLE001
        pass
    try:
        lauf(sys.stdin.buffer.read(MAX_EINGABE + 1))
    except Exception:                               # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    try:
        main()
    finally:
        os._exit(0)                                 # immer 0, auch nach einem Fehler beim Aufräumen
