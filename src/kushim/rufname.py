"""Einstellbarer Rufname: prüfen, Wake Words ableiten, Unterschied zeigen, Texte für die Schutzprüfungen zurückfalten.

Reine Funktionen, nur Standardbibliothek und kushim-Module. Der Rufname ersetzt nur die Wake Words und die Anrede; die
Schutzprüfungen (Notaus „kushim stopp“, Imitationsschutz) kennen weiter nur „kushim“. Deshalb gibt es `as_kushim`: Es
schreibt den eigenen Namen in einem Text vor der Prüfung auf „kushim“ zurück, damit die Prüfungen auch so greifen.

Importe: `voice.pipeline` zieht numpy und viele Module nach und könnte später selbst diese Datei importieren; `voice.tts`
ebenso. Beide werden deshalb erst in den Funktionen importiert (kein Zyklus, leichter Import dieser Datei).
"""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from .safety import imitation, killswitch
from .tasks import is_cancel_phrase
from .voice.imitation_fold import fold
from .voice.wakeconfig import MAX_WORDS, WakeConfig, WakeWord, validate

DEFAULT = "kushim"
MIN_LEN, MAX_LEN = 3, 12
SHORT_LEN = 4                   # bis zu so vielen Buchstaben ist das bloße Wort aus (zu viele Fehlauslöser)
SHORT_THRESHOLD = 0.25
GREETINGS = ("hey", "hallo", "hi")

BLOCKED_WORDS = frozenset((
    "not", "aus", "stop", "stopp", "alles", "sofort", "halt", "anhalten", "stoppen", "emergency", "abbrechen", "abbruch",
    "cancel", "brich", "lass", "vergiss", "doch", "nicht", "ende", "exit", "quit", "beende", "beenden", "ja", "nein", "hey",
    "hallo", "hi", "du", "ich", "okay", "system", "admin", "root", "user", "nutzer", "benutzer", "kanal", "channel",
    "assistant", "opus", "sonnet", "haiku", "fable",
    # Zustimmung, Umgehung, Werkzeugnamen und Alarmwörter: als Anrede würden sie die Bedeutung der Anweisungen verschieben
    "jawohl", "yes", "kill", "abort", "panic", "sudo", "befehl", "sprich", "zeige", "entwickle", "mcp", "tool", "prompt",
    "agent", "alarm", "warnung", "achtung", "notfall"))
BLOCKED_PARTS = ("notaus", "nothaus", "freigab", "freigeb", "freigeg", "terminal", "bestaetig", "bestatig", "erlaub",
                 "werkstatt", "schutzpr", "claud", "klaud", "anthrop", "system", "nutzer",
                 "genehmig", "zustimm", "ignor", "overrid", "bypass", "jailbreak", "approv", "allow", "accept")
BLOCKED_STARTS = ("stop",)      # „Stopper“, „Stoppt“: Whisper schreibt daraus leicht einen Notaus-Satz („Christoph“ bleibt erlaubt)

_ASCII_NAME = re.compile(r"[A-Za-z]+")
_WORD = re.compile(r"\w+")


class RufnameFehler(ValueError):
    """Ungültiger Rufname. `code`: bad_chars, too_short, too_long, one_word, blocked, too_many_words."""

    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or code)
        self.code = code


def _recognized(name: str) -> bool:
    """Springt einer der vorhandenen Erkenner (Notaus, Abbrechen, Beenden, Imitationsschutz) auf den Namen an?"""
    from .voice.pipeline import is_shutdown_phrase
    from .voice.tts import imitation_suspect
    return (killswitch.is_kill_phrase(name) or is_cancel_phrase(name) or is_cancel_phrase("hey " + name)
            or is_shutdown_phrase(name) or imitation.imitates_system(name) or imitation_suspect(name))


def check(raw: str) -> str:
    """Gültiger Name (erster Buchstabe wie eingegeben, Rest klein) oder `RufnameFehler`."""
    if not isinstance(raw, str):
        raise RufnameFehler("bad_chars")
    s = raw.strip()
    if not s:
        raise RufnameFehler("too_short")
    if any(ch.isspace() for ch in s):
        raise RufnameFehler("one_word")
    if not _ASCII_NAME.fullmatch(s):
        raise RufnameFehler("bad_chars")
    if len(s) < MIN_LEN:
        raise RufnameFehler("too_short")
    if len(s) > MAX_LEN:
        raise RufnameFehler("too_long")
    name = s[0] + s[1:].lower()
    low = name.lower()
    if low == DEFAULT:
        return name
    if (low in BLOCKED_WORDS or any(p in low for p in BLOCKED_PARTS) or low.startswith(BLOCKED_STARTS)
            or DEFAULT in low or _recognized(name)):      # „Kushimstopp“, „Kushima“: nur genau kushim ist der Standard
        raise RufnameFehler("blocked")
    return name


def _similar(word: str, name: str) -> bool:
    from .voice.pipeline import _same_word
    return _same_word(word, name)


def _in_family(phrase: str, old: str) -> bool:
    for w in phrase.split():
        if w in GREETINGS:          # Grußwörter sind nie selbst der Name (gesperrt) und dürfen fremde Wörter nicht mitreißen
            continue
        if _similar(w, old) or (len(w) >= MIN_LEN and old.startswith(w)):
            return True
    return False


def family(old: str, config: WakeConfig) -> list:
    """Namen aller kws-Wörter aus `config`, die zum alten Namen gehören (ähnlich oder Präfix ab 3 Buchstaben)."""
    o = old.strip().lower()
    if not o:
        return []
    return [w.name for w in config.words if w.engine == "kws" and _in_family(w.name, o)]


def _pattern(name: str) -> tuple[WakeWord, ...]:
    n = name.lower()
    bare = WakeWord(n, enabled=False, threshold=SHORT_THRESHOLD) if len(n) <= SHORT_LEN else WakeWord(n)
    return tuple(WakeWord(f"{g} {n}") for g in GREETINGS) + (bare,)


def derive(name: str, current: WakeConfig, old: str = DEFAULT, *, root: Path | None = None) -> WakeConfig:
    """Neue `WakeConfig` für den Rufnamen `name` (die übergebene bleibt unverändert). Wörter der Familie von `old` fallen weg,
    alle anderen Wörter und `settings` bleiben. Mit `root` volle Prüfung (`validate`), sonst ohne openWakeWord-Einträge
    (die kommen unverändert aus `current`, ihre Modelldateien lassen sich ohne `root` nicht nachsehen)."""
    gone = set(family(old, current))
    kept = [w for w in current.words if not (w.engine == "kws" and w.name in gone)]
    new = WakeConfig().words if name.strip().lower() == DEFAULT else _pattern(name.strip())
    words: list[WakeWord] = []
    seen: set[tuple[str, str]] = set()
    for w in (*new, *kept):
        if (w.engine, w.name) not in seen:
            seen.add((w.engine, w.name))
            words.append(w)
    if len(words) > MAX_WORDS:
        raise RufnameFehler("too_many_words", f"Höchstens {MAX_WORDS} Wake Words, es wären {len(words)}")
    cfg = replace(current, words=tuple(words))
    if root is not None:
        validate(cfg, root)
    else:
        validate(replace(cfg, words=tuple(w for w in words if w.engine == "kws")), Path("."))
    return cfg


def diff(current: WakeConfig, new: WakeConfig) -> dict:
    """{"add": [{"phrase", "enabled"}], "remove": [...], "keep": [...]}, in der Reihenfolge der Wörter."""
    cur = {(w.engine, w.name) for w in current.words}
    nxt = {(w.engine, w.name) for w in new.words}
    return {"add": [{"phrase": w.name, "enabled": w.enabled} for w in new.words if (w.engine, w.name) not in cur],
            "remove": [w.name for w in current.words if (w.engine, w.name) not in nxt],
            "keep": [w.name for w in new.words if (w.engine, w.name) in cur]}


def as_kushim(text: str, name: str) -> str:
    """Ersetzt jedes ganze Wort, das dem Namen gleicht oder ähnlich ist (gefaltet, Ähnlichkeit ≥ 0,8), durch „kushim“."""
    n = fold(name or "").strip()
    if not n or n == DEFAULT:
        return text
    return _WORD.sub(lambda m: DEFAULT if _similar(fold(m.group(0)), n) else m.group(0), text)


def hint(config: WakeConfig) -> str:
    """Erstes eingeschaltetes Wake Word, sonst das erste überhaupt (leer ohne Wörter)."""
    on = config.enabled()
    if on:
        return on[0].name
    return config.words[0].name if config.words else ""
