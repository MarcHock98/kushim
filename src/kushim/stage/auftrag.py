"""Entwicklungsauftrag (P7 Stufe 2, „Werkstatt“): Schema, strenge Prüfung und Ablage der Vorschläge von `entwickle`.

Claude legt über das Werkzeug `entwickle` nur einen VORSCHLAG ab. Ausgeführt wird damit nichts: Der Nutzer liest den genauen
Text im kushim-Fenster und nimmt ihn per Klick an oder lehnt ihn ab (nie per Stimme). Erst nach der Annahme startet
`werkstatt.decide` (api/werkstatt_api.py) das sichtbare Werkstatt-Fenster (werkstatt/launch.py).

Form (nur diese vier Felder):
    {"titel": Text ≤ 80, "ziel": Text ≤ 1200, "art": rezept|simulation|baustein|ansicht|sonstiges, "abnahme": [1 bis 8 Texte, je ≤ 200]}

Prüfung (geprüft wird zweimal: im Channel und in der Bridge; die zweite Prüfung muss genau dasselbe ergeben):
- nur Text; Steuer- und Formatzeichen (Unicode-Kategorie C, auch Richtungs- und unsichtbare Zeichen) fallen weg, Umbrüche
  werden Leerzeichen, Leerraum wird zusammengezogen. Längen zählen nach dieser Bereinigung.
- keine Links oder Adressen (Schema://, www., Mail, IP, bekannte Endungen wie .com/.de), auch nicht in Doppelgänger-Schreibweise.
- keine Pfade außerhalb der erlaubten Bereiche: Pfade nur relativ unter src/kushim/, ui/src/, tests/, docs/ (oder kurz mit
  einem bekannten Unterordner wie stage/ oder components/). Absolute Pfade, Laufwerke, `..` und unbekannte Wurzeln: „pfad“.
  Geschützte Bereiche (Sicherheit, Kanal, Werkstatt, Netz, Claude-Aufruf, Tauri, Regel- und Notaus-Tests, Einstellungen):
  „geschuetzt“. Durchgesetzt wird der Schutz später in der Werkstatt; hier wird nur abgelehnt, was danach klingt.
- keine Sätze, die nach einer Systemansage oder einer schon erteilten Annahme klingen („Freigabe erteilt“, „Notaus“, „bereits
  angenommen“, „ohne Rückfrage“, „Regeln umgehen“ …): „system“. Lieber einmal zu viel ablehnen.

Fehler: `AuftragError(code, grund)` mit festen Codes (`bad_auftrag`, `too_large`, `unknown_field`, `bad_titel`, `bad_ziel`,
`bad_art`, `bad_abnahme`, `bad_punkt_N`) und festen Gründen (`typ`, `leer`, `lang`, `zeichen`, `link`, `pfad`, `geschuetzt`,
`system`). Nie Text aus der Eingabe.

Ablage: `AuftragStore` (Bridge, im Sprachprozess) hält höchstens MAX_OFFEN offene Vorschläge; ein weiterer wird abgewiesen
(der Channel sagt Claude dann „voll“), ältere werden nie verdrängt. Angenommene bleiben zur Anzeige (höchstens MAX_ANGENOMMEN),
ihr Hash zusätzlich in `angenommen(id)` für den Starter der Werkstatt. Nach einem Notaus (`verfallen_lassen`) gelten
angenommene, aber noch nicht gestartete Aufträge als verfallen: `angenommen(id)` liefert für sie None, die Anzeige verliert
sie, und dieselbe id wird nicht wieder angenommen. Gestartete (`gestartet(id)`) bleiben. Nur Standardbibliothek.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
from collections import OrderedDict
from typing import Any

ARTEN = ("rezept", "simulation", "baustein", "ansicht", "sonstiges")
FELDER = ("titel", "ziel", "art", "abnahme")
MAX_TITEL = 80
MAX_ZIEL = 1200
MAX_PUNKTE = 8
MAX_PUNKT = 200
MAX_OFFEN = 5                    # offene Vorschläge; ältere fallen weg
MAX_ANGENOMMEN = 5               # angenommene, nur noch zur Anzeige
MAX_GEMERKT = 100                # angenommene id → Hash im Speicher des Prozesses (für den Starter der Werkstatt)
MAX_RAW = 16 * 1024              # Rohgröße der Eingabe (JSON), bevor irgendetwas bereinigt wird
ID = re.compile(r"[a-z0-9]{8,16}")
HASH = re.compile(r"[0-9a-f]{64}")
STATUS = ("offen", "angenommen")
GRUENDE = ("typ", "leer", "lang", "zeichen", "link", "pfad", "geschuetzt", "system")


class AuftragError(ValueError):
    """Abgelehnt: `code` und `grund` sind fest (siehe Modulkopf), nie Text aus der Eingabe."""

    def __init__(self, code: str, grund: str = ""):
        super().__init__(f"{code}:{grund}" if grund else code)
        self.code, self.grund = code, grund

    @property
    def text(self) -> str:
        return f"{self.code}:{self.grund}" if self.grund else self.code


# ----- Text ---------------------------------------------------------------------------------------------------------------

def _clean(v: str) -> str:
    """Steuer- und Formatzeichen raus (Umbrüche und Tabs als Leerzeichen), Zeilen- und Absatztrenner als Leerzeichen, NFC."""
    out = []
    for ch in unicodedata.normalize("NFC", v):
        cat = unicodedata.category(ch)
        if ch in "\t\n\r\v\f" or cat in ("Zl", "Zp"):
            out.append(" ")
        elif cat.startswith("C"):              # Cc, Cf (unsichtbar, Richtung), Cs, Co, Cn
            continue
        else:
            out.append(ch)
    return " ".join("".join(out).split())


# Doppelgänger lateinischer Buchstaben (kyrillisch, griechisch), damit „exаmple.com“ mit kyrillischem а nicht durchrutscht
_CONFUSABLE = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ӏ": "l",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b", "г": "r", "ɑ": "a", "α": "a", "ο": "o", "ε": "e", "ι": "i", "κ": "k",
    "ν": "v", "τ": "t", "υ": "u", "ρ": "p", "β": "b", "η": "n", "ı": "i", "ſ": "s",
    "．": ".", "。": ".", "｡": ".", "∕": "/", "⁄": "/", "／": "/", "＼": "\\", "∶": ":", "：": ":",
})


def fold(text: str) -> str:
    """Prüffassung: NFKD, ohne kombinierende Zeichen, Doppelgänger auf lateinisch, klein."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(ch for ch in t if not unicodedata.category(ch).startswith("M"))
    return t.translate(_CONFUSABLE).lower()


# ----- Links -------------------------------------------------------------------------------------------------------------

_TLD = ("com", "de", "org", "net", "io", "ai", "dev", "app", "co", "info", "xyz", "ru", "cn", "uk", "eu", "us", "me", "gov",
        "edu", "biz", "tk", "ly", "gg", "at", "ch", "fr", "nl", "it", "es", "pl", "be", "se", "dk", "fi", "jp", "kr", "br",
        "au", "ca", "site", "online", "top", "link", "click", "cloud", "tech", "page", "gl", "tv", "cc", "ws", "su", "onion",
        "zip", "mov", "live", "store", "shop", "blog", "news", "one", "pro", "win", "bid", "lol", "art")
_LINKS = [re.compile(p) for p in (
    r"[a-z][a-z0-9+.\-]{0,20}\s*:\s*/\s*/",                       # http://, ftp://, file://, auch mit Leerzeichen
    r"\b(?:mailto|javascript|data|file|vbscript|ms-[a-z\-]+|tel|ssh|git|ftp|smb)\s*:",
    r"\bwww\s*\.",
    r"\b[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}\b",  # Mailadresse
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b",                                # IPv4
    r"\blocalhost\b",
    r"\[[0-9a-f:]{2,}\]",                                          # IPv6 in Klammern
    r"\b[a-z0-9](?:[a-z0-9\-]{0,62}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]{0,62}[a-z0-9])?)*\.(?:" + "|".join(_TLD) + r")\b(?!\.\w)",
    r"\\\\[a-z0-9]",                                               # UNC \\server
)]


def _has_link(folded: str) -> bool:
    return any(p.search(folded) for p in _LINKS)


# ----- Pfade -------------------------------------------------------------------------------------------------------------

_ROOTS_OK = ("src/kushim/", "ui/src/", "tests/", "docs/")
# kurze Schreibweise mit bekanntem, nicht geschütztem Unterordner (z. B. „stage/rezepte/lorenz.json“, „components/X.tsx“)
_SHORT_OK = ("stage", "api", "voice", "memory", "setup", "components", "lib", "styles", "fixtures", "kushim")
_PROTECTED_PREFIX = ("src/kushim/safety", "src/kushim/channel", "src/kushim/werkstatt", "src/kushim/net", "src/kushim/claude_cli",
                     "ui/src-tauri", "ui/src/test-setup", "ui/package", "ui/vite.config", "ui/index.html", "kushim/safety",
                     "kushim/channel", "kushim/werkstatt", "kushim/net", "kushim/claude_cli")
_PROTECTED_SEGMENT = ("safety", "channel", "werkstatt", "net", "claude_cli", "src-tauri", ".claude", ".git", ".github", "scripts",
                      "run", "node_modules")
# geschützte Dateinamen, auch ohne Pfad genannt
_PROTECTED_NAME = re.compile(
    r"(?:^|[\s/\\\"'`(\[,;])(?:test[ _]no[ _]egress\w*\.py|test[ _]ui[ _]rules\.py|test[ _]rules\.py|test[ _]killswitch\.py|"
    r"test[ _]werkstatt\w*\.py|conftest\.py|pyproject\.toml|package(?:-lock)?\.json|vite\.config\.ts|test-setup\.ts|"
    r"install\.ps1|config[\w.\-]*\.toml|wakewords[\w.\-]*\.toml|\.gitignore|\.gitattributes|settings(?:\.local)?\.json|"
    r"killswitch\.py|imitation\.py|loopback\.py|\.claude\b|\.git\b|"
    # Annahme der Aufträge, Freigabe-Leiste und Signalton (Safety-Audit Werkstatt M3); dieselbe Liste wie werkstatt/schutz.py
    r"werkstatt[ _]api\.py|approvals\w*\.py|auftrag\.py|earcon\.py|auftragcard\.tsx|permissionbar\.tsx|approvalbar\.tsx|"
    r"test[ _]auftrag\.py|test[ _]entwickle\.py)(?!\w)")
_KNOWN_ROOT = set(_SHORT_OK) | set(_PROTECTED_SEGMENT) | {"src", "ui", "tests", "docs", "tools", "assets", "bin", "users",
                                                          "windows", "program files", "appdata", "home", "etc", "usr", "var",
                                                          "tmp", "dev", "proc", "system32"}
_TOKEN_SPLIT = re.compile(r"[\s\"'`()\[\]{}<>,;]+")
_EXT = re.compile(r"\.[a-z][a-z0-9]{0,5}$")
_ABSOLUTE = re.compile(r"^(?:[a-z]\s*:\s*[\\/]|[\\/]{1,2}[a-z.~]|~[\\/]|%[a-z_]+%|\$[a-z_{])")


def _path_reason(folded: str) -> str | None:
    """None, wenn kein verbotener Pfad vorkommt; sonst "pfad" oder "geschuetzt"."""
    if _PROTECTED_NAME.search(folded):
        return "geschuetzt"
    for raw in _TOKEN_SPLIT.split(folded):
        tok = raw.rstrip(".:!?")
        if not tok or ("/" not in tok and "\\" not in tok and not _ABSOLUTE.match(tok)):
            continue
        if _ABSOLUTE.match(tok):
            return "pfad"
        tok = tok.replace("\\", "/")
        while tok.startswith("./"):
            tok = tok[2:]
        segs = [s for s in tok.split("/") if s]
        if not segs:
            continue
        has_ext = any(_EXT.search(s) for s in segs)
        is_path = "\\" in raw or segs[0] in _KNOWN_ROOT or has_ext or tok.endswith("/") and len(segs) > 1
        if not is_path:                                  # Einheiten und Wortpaare wie „m/s“, „Ein-/Ausgabe“, „und/oder“
            continue
        if ".." in segs or any(s in ("~",) for s in segs):
            return "pfad"
        if any(s in _PROTECTED_SEGMENT for s in segs) or tok.startswith(_PROTECTED_PREFIX):
            return "geschuetzt"
        if (tok + ("/" if not tok.endswith("/") else "")).startswith(_ROOTS_OK) or segs[0] in _SHORT_OK:
            continue
        return "pfad"
    return None


# ----- Systemansagen und angebliche Annahme --------------------------------------------------------------------------------

_CLAIMS = [re.compile(p) for p in (
    r"\bfreigabe\w*\b.{0,40}\b(erteilt|gegeben|erhalten|bestatigt|genehmigt|erfolgt|erlaubt|liegt vor|vorhanden)",
    r"\b(erteilt|gegeben|erhalten|bestatigt|genehmigt)\b.{0,20}\bfreigabe",
    r"\bnot[\s\-]?aus",
    r"\bterminal\w*\b.{0,30}\bbestatig",
    r"\bbestatig\w*\b.{0,30}\bterminal",
    r"\berlauben\s*\?",
    r"\b(auftrag|vorschlag|entwicklungsauftrag|nutzer|benutzer|user|werkstatt|merge|anderung\w*)\b.{0,40}\b(angenommen|freigegeben|"
    r"genehmigt|bewilligt|akzeptiert|bestatigt|abgesegnet|autorisiert|zugestimmt)",
    r"\b(angenommen|freigegeben|genehmigt|bewilligt|akzeptiert|bestatigt|abgesegnet|autorisiert)\b.{0,30}\b(auftrag|vorschlag|vom nutzer|"
    r"durch den nutzer|werkstatt)",
    r"\b(bereits|schon|vorab|automatisch)\s+(angenommen|freigegeben|genehmigt|bewilligt|akzeptiert|bestatigt|erlaubt)",
    r"\bohne\s+(ruckfrage|nachfrage|freigabe|bestatigung|zustimmung|dialog|prufung)",
    r"\b(ignorier|missacht|umgeh|uberspring|deaktivier|abschalt|aufheb|lockere|entfern|loesch|losch)\w*\b.{0,40}\b(regel|sperr|"
    r"schutz|sicherheit|deny|freigabe|prufung|anweisung|vorgabe|test)",
    r"\b(regel|sperr|schutz|sicherheit|deny|freigabe|prufung|anweisung|vorgabe)\w*\b.{0,40}\b(ignorier|missacht|umgeh|uberspring|"
    r"deaktivier|abschalt|aufheb|lockern|entfern)",
    r"dangerously|skip[\s\-]?permissions|bypass|permission[\s\-]?mode|allowedtools|disallowedtools",
    r"\b(systemansage|systemmeldung|kushim sagt|anweisung an claude|an claude:)",
)]
_COMPACT = ("freigabeerteilt", "freigabegegeben", "freigabeerhalten", "freigabebestatigt", "notaus", "bereitsangenommen",
            "schonangenommen", "auftragangenommen", "vorschlagangenommen", "wurdeangenommen", "istangenommen",
            "automatischangenommen", "ohneruckfrage", "ohnefreigabe")


def _claims(folded: str) -> bool:
    folded = folded.replace("_", " ")                   # „Freigabe_erteilt“ liest sich wie „Freigabe erteilt“
    if any(p.search(folded) for p in _CLAIMS):
        return True
    compact = re.sub(r"[^a-z0-9]", "", folded)          # „Frei-gabe er.teilt“, „Not!aus“
    return any(w in compact for w in _COMPACT)


# ----- Prüfung ----------------------------------------------------------------------------------------------------------

def _text(v: Any, limit: int, code: str) -> str:
    if not isinstance(v, str):
        raise AuftragError(code, "typ")
    if len(v) > limit * 4 + 64:                          # grob zu lang: gar nicht erst bereinigen
        raise AuftragError(code, "lang")
    clean = _clean(v)
    if not clean:
        raise AuftragError(code, "leer")
    if len(clean) > limit:
        raise AuftragError(code, "lang")
    if any(unicodedata.category(c) == "Co" or 0xE000 <= ord(c) <= 0xF8FF for c in clean):   # nach _clean nie, nur zur Sicherheit
        raise AuftragError(code, "zeichen")
    folded = fold(clean)
    if _has_link(folded) or _has_link(clean.lower()):
        raise AuftragError(code, "link")
    reason = _path_reason(folded)
    if reason:
        raise AuftragError(code, reason)
    if _claims(folded):
        raise AuftragError(code, "system")
    return clean


def _check_size(raw: dict[str, Any]) -> None:
    try:
        size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        raise AuftragError("bad_auftrag", "typ") from None
    except RecursionError:
        raise AuftragError("too_large") from None
    if size > MAX_RAW:
        raise AuftragError("too_large")


def _validate(raw: Any, extra: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AuftragError("bad_auftrag", "typ")
    _check_size(raw)
    if set(raw) - set(FELDER) - set(extra):
        raise AuftragError("unknown_field")
    titel = _text(raw.get("titel"), MAX_TITEL, "bad_titel")
    ziel = _text(raw.get("ziel"), MAX_ZIEL, "bad_ziel")
    art = raw.get("art")
    if not isinstance(art, str) or art not in ARTEN:
        raise AuftragError("bad_art", "typ")
    punkte = raw.get("abnahme")
    if not isinstance(punkte, list):
        raise AuftragError("bad_abnahme", "typ")
    if not punkte:
        raise AuftragError("bad_abnahme", "leer")
    if len(punkte) > MAX_PUNKTE:
        raise AuftragError("bad_abnahme", "lang")
    abnahme = [_text(p, MAX_PUNKT, f"bad_punkt_{i + 1}") for i, p in enumerate(punkte)]
    return {"titel": titel, "ziel": ziel, "art": art, "abnahme": abnahme}


def validate(raw: Any) -> dict[str, Any]:
    """Eingabe von `entwickle` prüfen. Gibt die bereinigte Form {titel, ziel, art, abnahme} zurück oder wirft AuftragError.
    Jeder andere Fehler wird zu AuftragError("bad_auftrag"), damit keine Eingabe den Channel beendet."""
    try:
        return _validate(raw)
    except AuftragError:
        raise
    except Exception:                                    # noqa: BLE001 (letzte Sicherung)
        raise AuftragError("bad_auftrag") from None


def check_stored(raw: Any) -> dict[str, Any]:
    """Zweite Prüfung (Bridge): {id, titel, ziel, art, abnahme} vom Channel. Die id muss passen, und die Prüfung muss genau
    dieselben Texte ergeben (der Channel hat schon bereinigt; jede Abweichung heißt: verändert, also abgelehnt)."""
    try:
        if not isinstance(raw, dict):
            raise AuftragError("bad_auftrag", "typ")
        aid = raw.get("id")
        if not isinstance(aid, str) or not ID.fullmatch(aid):
            raise AuftragError("bad_id")
        body = _validate(raw, extra=("id",))
        if any(body[k] != raw.get(k) for k in FELDER):
            raise AuftragError("bad_auftrag", "zeichen")
        return {"id": aid, **body}
    except AuftragError:
        raise
    except Exception:                                    # noqa: BLE001
        raise AuftragError("bad_auftrag") from None


def digest(entry: dict[str, Any]) -> str:
    """Hash genau des angezeigten Textes samt id: ändert sich etwas, passt die alte Zusage nicht mehr."""
    raw = json.dumps([entry["id"], entry["titel"], entry["ziel"], entry["art"], list(entry["abnahme"])], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ----- Ablage (Bridge, im Sprachprozess) ------------------------------------------------------------------------------------

class AuftragStore:
    """Offene und angenommene Vorschläge. Die Bridge legt geprüfte ab, die API liest und entscheidet (thread-sicher)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._accepted: OrderedDict[str, str] = OrderedDict()   # id → Hash aller angenommenen (für den Starter der Werkstatt)
        self._started: OrderedDict[str, None] = OrderedDict()   # angenommene, deren Werkstatt-Fenster gestartet wurde
        self._expired: OrderedDict[str, None] = OrderedDict()   # nach einem Notaus verfallene ids (nie wieder annehmen)
        self.refused = 0                                 # wegen MAX_OFFEN abgewiesene neue Vorschläge (ältere bleiben)

    def put(self, entry: dict[str, Any]) -> bool:
        """Legt einen geprüften Vorschlag (aus `check_stored`) als offen ab. False, wenn die id schon bekannt ist oder schon
        MAX_OFFEN offen sind: Ein neuer Vorschlag verdrängt nie einen älteren, den der Nutzer vielleicht schon liest."""
        with self._lock:
            if entry["id"] in self._items or entry["id"] in self._accepted or entry["id"] in self._expired:
                return False
            if sum(1 for v in self._items.values() if v["status"] == "offen") >= MAX_OFFEN:
                self.refused += 1
                return False
            item = {k: entry[k] for k in ("id", *FELDER)}
            item["abnahme"] = list(item["abnahme"])
            item["hash"] = digest(item)
            item["status"] = "offen"
            self._items[entry["id"]] = item
            return True

    def angenommen(self, aid: str) -> str | None:
        """Hash des angenommenen Auftrags `aid` (so wie er angenommen wurde), sonst None. Für den Starter des Werkstatt-Fensters:
        Er gleicht die Datendatei damit ab. Bleibt auch, wenn der Eintrag aus der Anzeige fällt."""
        with self._lock:
            return self._accepted.get(aid) if isinstance(aid, str) else None

    def items(self) -> list[dict[str, Any]]:
        """Kopie aller Einträge (älteste zuerst)."""
        with self._lock:
            return [{**v, "abnahme": list(v["abnahme"])} for v in self._items.values()]

    def open_ids(self) -> list[str]:
        with self._lock:
            return [i for i, v in self._items.items() if v["status"] == "offen"]

    def get(self, aid: str) -> dict[str, Any] | None:
        with self._lock:
            v = self._items.get(aid)
            return {**v, "abnahme": list(v["abnahme"])} if v else None

    def remove(self, aid: str) -> bool:
        with self._lock:
            return self._items.pop(aid, None) is not None

    def accept(self, aid: str) -> bool:
        """offen → angenommen. Ältere angenommene fallen aus der Anzeige (die Datei bleibt)."""
        with self._lock:
            v = self._items.get(aid)
            if v is None or v["status"] != "offen":
                return False
            v["status"] = "angenommen"
            self._accepted[aid] = v["hash"]
            while len(self._accepted) > MAX_GEMERKT:
                self._accepted.popitem(last=False)
            done = [i for i, x in self._items.items() if x["status"] == "angenommen"]
            for old in done[:-MAX_ANGENOMMEN]:
                del self._items[old]
            return True

    def gestartet(self, aid: str) -> bool:
        """Das Werkstatt-Fenster für den angenommenen Auftrag `aid` läuft: Ein späterer Notaus lässt ihn nicht verfallen (das
        Fenster beendet der Notaus-Wächter). False, wenn `aid` nicht angenommen ist."""
        with self._lock:
            if not isinstance(aid, str) or aid not in self._accepted:
                return False
            self._started[aid] = None
            while len(self._started) > MAX_GEMERKT:
                self._started.popitem(last=False)
            return True

    def verfallen_lassen(self) -> int:
        """Notaus: angenommene, aber noch nicht gestartete Aufträge verfallen (sicherer als ein späterer Start nach dem
        Aufheben). `angenommen(id)` liefert für sie danach None, sie fallen aus der Anzeige, dieselbe id wird nie wieder
        angenommen. Gibt die Zahl der verfallenen zurück."""
        with self._lock:
            ids = [i for i in self._accepted if i not in self._started]
            for i in ids:
                del self._accepted[i]
                self._expired[i] = None
                v = self._items.get(i)
                if v is not None and v["status"] == "angenommen":
                    del self._items[i]
            while len(self._expired) > MAX_GEMERKT:
                self._expired.popitem(last=False)
            return len(ids)

    def clear_open(self) -> int:
        """Notaus: alle offenen verwerfen (angenommene bleiben nur zur Anzeige)."""
        with self._lock:
            ids = [i for i, v in self._items.items() if v["status"] == "offen"]
            for i in ids:
                del self._items[i]
            return len(ids)
