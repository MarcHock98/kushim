"""API-Typen für den einstellbaren Rufnamen (transportunabhängig, hängen am `ApiCore`).

- `name.get` -> {name, default, hint}: wirksamer Name (`[assistent] name` in config.toml, sonst „kushim“), ob es der Standard
  ist, und das erste eingeschaltete Wake Word (`rufname.hint`). Nur lesen.
- `name.check` {name} -> {name, add, remove, keep, warn}: prüft den Namen (`rufname.check`) und zeigt, wie sich die Wake Words
  ändern würden (`rufname.derive` + `rufname.diff`). `warn` enthält "short" bei 3 oder 4 Buchstaben (das bloße Wort ist
  dann aus). Nur lesen, schreibt nichts.
- `name.set` {name, confirm: true} -> {name, hint, words, restart_needed: true, backup}: schreibt unter
  `wakeconfig.SAVE_LOCK` und `CONFIG_LOCK` zuerst die Sicherung der `wakewords.toml` (wie `voice_api._backup`), dann die
  neuen Wake Words, dann `[assistent] name`. Scheitert config.toml, wird `wakewords.toml` aus der Sicherung wiederhergestellt
  (gab es noch keine eigene Datei, wird die neue wieder entfernt) und `not_saved` gemeldet.
- `name.reset` {confirm: true}: wie `name.set` mit „kushim“ (der Eintrag wird leer, die Standard-Wörter kommen zurück).

Schreibende Typen nur mit `confirm: true`, nie bei aktivem Notaus ("kill"). Audit `setup_name` ohne den Wert. Es gibt keinen
Weg über Sprache oder Kanal: nur diese API mit Token. Der neue Name gilt ab dem nächsten Start (`restart_needed: true`).
Fehlercodes: confirm_required, kill, blocked, bad_chars, too_short, too_long, one_word, too_many_words, broken_file, not_saved.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .. import rufname
from ..config import CONFIG_LOCK, NotSaved, effective_name
from ..safety import killswitch
from .protocol import ApiCore, ApiError
from .voice_api import BACKUP, _backup


def register_name(core: ApiCore, root: Path, load_config: Callable[[], Any],
                  audit: Callable[[str, str], None] | None = None) -> None:
    """Hängt `name.get`, `name.check`, `name.set` und `name.reset` an den Kern. `load_config()` liefert frisch die `Config`."""
    from ..voice import wakeconfig

    def config():
        try:
            return load_config()
        except Exception:                             # noqa: BLE001 (kaputte config.toml: nichts verändern)
            raise ApiError("broken_file")

    def wake_load():
        try:
            return wakeconfig.load(root)
        except ValueError:
            raise ApiError("broken_file")

    def checked(raw: Any) -> str:
        try:
            return rufname.check(raw)
        except rufname.RufnameFehler as e:
            raise ApiError(e.code)

    def derived(name: str, current, old: str):
        try:
            return rufname.derive(name, current, old, root=root)
        except rufname.RufnameFehler as e:
            raise ApiError(e.code)
        except ValueError:                            # vorhandene Einträge passen nicht mehr (z. B. Modelldatei fehlt)
            raise ApiError("broken_file")

    def guard(payload: dict[str, Any]) -> None:
        if payload.get("confirm") is not True:
            raise ApiError("confirm_required")
        if killswitch.is_triggered(root):
            raise ApiError("kill")

    def _audit(event: str) -> None:
        if audit is None:
            return
        try:
            audit(event, "api")                       # nie der Name selbst
        except Exception:                             # noqa: BLE001 (ein Audit-Fehler macht das Speichern nicht rückgängig)
            pass

    def get(_: dict[str, Any]) -> dict[str, Any]:
        cfg = config()
        try:
            hint = rufname.hint(wakeconfig.load(root))
        except ValueError:
            hint = ""
        name = effective_name(cfg)
        return {"name": name, "default": name.lower() == rufname.DEFAULT, "hint": hint}

    def check(payload: dict[str, Any]) -> dict[str, Any]:
        name = checked(payload.get("name"))
        old = effective_name(config())
        current = wake_load()
        d = rufname.diff(current, derived(name, current, old))
        warn = ["short"] if len(name) <= rufname.SHORT_LEN else []
        return {"name": name, **d, "warn": warn}

    def restore(had_file: bool) -> None:
        """wakewords.toml wie vor dem Schreiben: aus der Sicherung, oder ohne eigene Datei davor wieder entfernen."""
        target = wakeconfig.path(root)
        try:
            if had_file:
                data = (root / BACKUP).read_bytes()
                tmp = target.with_name(target.name + ".restore.tmp")
                tmp.write_bytes(data)
                tmp.replace(target)
            else:
                target.unlink(missing_ok=True)
        except OSError:
            pass

    def write(name: str) -> dict[str, Any]:
        stored = "" if name.lower() == rufname.DEFAULT else name
        with wakeconfig.SAVE_LOCK, CONFIG_LOCK:
            cfg = config()
            old = effective_name(cfg)
            current = wake_load()
            new = derived(name, current, old)
            try:
                backup = _backup(root)
            except OSError:
                raise ApiError("not_saved")
            try:
                wakeconfig.save(root, new)
            except ValueError:
                restore(backup)
                raise ApiError("broken_file")
            except OSError:
                restore(backup)
                raise ApiError("not_saved")
            try:
                cfg.set_assistent_name(stored)
            except (NotSaved, OSError, ValueError):
                restore(backup)                       # beides oder nichts: Wake Words zurück wie vorher
                raise ApiError("not_saved")
        _audit("setup_name")
        return {"name": stored or rufname.DEFAULT, "hint": rufname.hint(new),
                "words": [{"phrase": w.name, "enabled": w.enabled} for w in new.words],
                "restart_needed": True, "backup": backup}

    def set_(payload: dict[str, Any]) -> dict[str, Any]:
        name = checked(payload.get("name"))
        guard(payload)
        return write(name)

    def reset(payload: dict[str, Any]) -> dict[str, Any]:
        guard(payload)
        return write(rufname.DEFAULT)

    for msg_type, fn in (("name.get", get), ("name.check", check), ("name.set", set_), ("name.reset", reset)):
        core.register(msg_type, fn)
