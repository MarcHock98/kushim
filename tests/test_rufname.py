"""Rufname-Kern (src/kushim/rufname.py): Prüfung, Ableitung der Wake Words, Unterschied, Rückfalten auf „kushim“."""
from __future__ import annotations

import random
import re
from dataclasses import replace
from pathlib import Path

import pytest

from kushim import rufname
from kushim.rufname import RufnameFehler, as_kushim, check, derive, diff, family, hint
from kushim.safety import imitation, killswitch
from kushim.voice.wakeconfig import MAX_WORDS, Settings, WakeConfig, WakeWord, validate

ASCII = re.compile(r"[A-Za-z]{3,12}")


def code(raw) -> str:
    with pytest.raises(RufnameFehler) as e:
        check(raw)
    return e.value.code


# --- check -----------------------------------------------------------------------------------------------------------

def test_check_valid_and_case():
    assert check("Nova") == "Nova"
    assert check("NOVA") == "Nova"
    assert check("nova") == "nova"
    assert check("nOVA") == "nova"
    assert check("  Jarvis\t\n") == "Jarvis"
    assert check("Max") == "Max"
    assert check("Abcdefghijkl") == "Abcdefghijkl"


def test_check_is_value_error():
    with pytest.raises(ValueError):
        check("x")


@pytest.mark.parametrize("raw", ["kushim", "Kushim", "KUSHIM", "kUsHiM", " kushim "])
def test_check_kushim_always_allowed(raw):
    assert check(raw).lower() == "kushim"


@pytest.mark.parametrize("raw,expected", [
    ("", "too_short"), ("   ", "too_short"), ("ab", "too_short"), ("A", "too_short"),
    ("Abcdefghijklm", "too_long"), ("a" * 40, "too_long"),
    ("No va", "one_word"), ("hey nova", "one_word"), ("No\nva", "one_word"), ("No\tva", "one_word"),
    ("No va", "one_word"), ("No　va", "one_word"),
    ("Nova1", "bad_chars"), ("N0va", "bad_chars"), ("123", "bad_chars"), ("Nova!", "bad_chars"), ("No-va", "bad_chars"),
    ("No_va", "bad_chars"), ("Jürgen", "bad_chars"), ("Straße", "bad_chars"), ("Öle", "bad_chars"),
    ("Nоvа", "bad_chars"),          # kyrillisches о und а
    ("нова", "bad_chars"),  # ganz kyrillisch
    ("Ｎｏｖａ", "bad_chars"),  # Vollbreite „Ｎｏｖａ“
    ("No​va", "bad_chars"), ("Nova‍", "bad_chars"), ("﻿Nova", "bad_chars"),
    ("Nové", "bad_chars"),                # kombinierender Akzent
    ("Kai", "bad_chars"),                  # Kelvin-Zeichen statt K
    ("Νονα", "bad_chars"),                      # griechisch
])
def test_check_codes(raw, expected):
    assert code(raw) == expected


def test_check_non_string():
    assert code(None) == "bad_chars"
    assert code(123) == "bad_chars"


@pytest.mark.parametrize("word", sorted(rufname.BLOCKED_WORDS - {"ja", "du", "hi"}))
def test_blocked_words(word):
    assert code(word) == "blocked"
    assert code(word.upper()) == "blocked"
    assert code(word.capitalize()) == "blocked"


@pytest.mark.parametrize("word", ["ja", "du", "hi"])
def test_blocked_short_words_too_short_first(word):
    assert word in rufname.BLOCKED_WORDS
    assert code(word) == "too_short"


def test_blocked_words_list_complete():
    expected = ("not aus stop stopp alles sofort halt anhalten stoppen emergency abbrechen abbruch cancel brich lass vergiss "
                "doch nicht ende exit quit beende beenden ja nein hey hallo hi du ich okay system admin root user nutzer "
                "benutzer kanal channel assistant opus sonnet haiku fable jawohl yes kill abort panic sudo befehl sprich "
                "zeige entwickle mcp tool prompt agent alarm warnung achtung notfall").split()
    assert rufname.BLOCKED_WORDS == frozenset(expected)
    assert set(rufname.BLOCKED_PARTS) == set(
        "notaus nothaus freigab freigeb freigeg terminal bestaetig bestatig erlaub werkstatt schutzpr claud klaud anthrop "
        "system nutzer genehmig zustimm ignor overrid bypass jailbreak approv allow accept".split())
    assert rufname.BLOCKED_STARTS == ("stop",)


@pytest.mark.parametrize("raw", ["Stopper", "Stoppt", "Stopnow", "Kushimstopp", "Kushima", "Xkushim", "Genehmigt", "Zustimmen",
                                 "Ignore", "Ignoriere", "Override", "Bypass", "Jailbreak", "Approve", "Approved", "Allow",
                                 "Allowed", "Accept", "Jawohl", "Yes", "Kill", "Abort", "Panic", "Sudo", "Befehl", "Sprich",
                                 "Zeige", "Entwickle", "Mcp", "Tool", "Prompt", "Agent", "Alarm", "Warnung", "Achtung", "Notfall"])
def test_blocked_command_approval_and_tool_names(raw):
    assert code(raw) == "blocked"


@pytest.mark.parametrize("raw", ["Christoph", "Nova", "Jarvis", "Iris", "Max", "Luna", "Toolia", "Agenta", "kushim", "Kushim"])
def test_ordinary_names_stay_allowed(raw):
    assert rufname.check(raw)


@pytest.mark.parametrize("part", rufname.BLOCKED_PARTS)
def test_blocked_parts(part):
    for raw in (part, "xy" + part, part + "ab", ("Q" + part + "z")):
        if len(raw) <= 12:
            assert code(raw) == "blocked", raw


@pytest.mark.parametrize("raw", ["Claude", "Klaudia", "Anthropic", "Notaus", "Freigabe", "Terminal", "Werkstatt",
                                 "Systemo", "Benutzer", "Erlaubnis", "Bestaetiger"])
def test_blocked_examples(raw):
    assert code(raw) == "blocked"


@pytest.mark.parametrize("target", ["killswitch", "cancel", "cancel_hey", "shutdown", "imitates", "suspect"])
def test_blocked_by_each_recognizer(monkeypatch, target):
    from kushim.voice import pipeline, tts
    hit = lambda text: "zorro" in text.lower()           # noqa: E731
    hit_hey = lambda text: text.lower() == "hey zorro"   # noqa: E731
    assert check("Zorro") == "Zorro"
    patch = {"killswitch": (killswitch, "is_kill_phrase", hit), "cancel": (rufname, "is_cancel_phrase", hit),
             "cancel_hey": (rufname, "is_cancel_phrase", hit_hey), "shutdown": (pipeline, "is_shutdown_phrase", hit),
             "imitates": (imitation, "imitates_system", hit), "suspect": (tts, "imitation_suspect", hit)}[target]
    monkeypatch.setattr(*patch)
    assert code("Zorro") == "blocked"


def test_random_unicode_never_passes_unless_ascii():
    rng = random.Random(20261128)
    pools = [range(0x20, 0x7f), range(0xa0, 0x250), range(0x370, 0x500), range(0x2000, 0x2070), range(0xff00, 0xff70),
             range(0x300, 0x370), range(0x4e00, 0x4e40), [0x200b, 0x200c, 0x200d, 0xfeff, 0x2060, 0x212a, 0x17f, 0x131]]
    letters = [chr(c) for c in range(ord("a"), ord("z") + 1)] + [chr(c) for c in range(ord("A"), ord("Z") + 1)]
    passed = 0
    for i in range(5000):
        n = rng.randint(1, 14)
        if i % 2:
            s = "".join(rng.choice(letters) for _ in range(n))
            pos = rng.randrange(n)
            pool = rng.choice(pools)
            s = s[:pos] + chr(rng.choice(list(pool))) + s[pos + 1:]
        else:
            s = "".join(chr(rng.choice(list(rng.choice(pools)))) for _ in range(n))
        try:
            out = check(s)
        except RufnameFehler as e:
            assert e.code in {"bad_chars", "too_short", "too_long", "one_word", "blocked"}
            continue
        passed += 1
        assert ASCII.fullmatch(s.strip()), repr(s)
        assert out.lower() == s.strip().lower()
    assert passed > 0


# --- derive / family / diff ------------------------------------------------------------------------------------------

def names(cfg: WakeConfig) -> list[str]:
    return [w.name for w in cfg.words]


def test_family_of_kushim_defaults():
    assert family("kushim", WakeConfig()) == names(WakeConfig())


def test_family_prefix_and_similar():
    cfg = WakeConfig(words=(WakeWord("kush"), WakeWord("hallo kush"), WakeWord("kuschim"), WakeWord("hey jarvis"),
                            WakeWord("ku" + "x"), WakeWord("hey kushimo"), WakeWord("jarvis"),
                            WakeWord("hey_jarvis", engine="openwakeword")))
    assert family("kushim", cfg) == ["kush", "hallo kush", "kuschim", "hey kushimo"]
    assert family("Kushim", cfg) == family("kushim", cfg)
    assert family("", cfg) == []


def test_family_greetings_do_not_count():
    cfg = WakeConfig(words=(WakeWord("hey jarvis"), WakeWord("hallo welt"), WakeWord("heyjo")))
    assert family("heyjo", cfg) == ["heyjo"]


def test_kushim_nova_kushim_roundtrip():
    base = WakeConfig()
    nova = derive("Nova", base)
    assert names(nova) == ["hey nova", "hallo nova", "hi nova", "nova"]
    back = derive("kushim", nova, "Nova")
    assert back.words == WakeConfig().words
    assert back == base


def test_long_name_bare_word_on():
    cfg = derive("Jarvis", WakeConfig())
    bare = cfg.words[-1]
    assert bare.name == "jarvis" and bare.enabled and bare.threshold is None
    assert all(w.enabled for w in cfg.words)


@pytest.mark.parametrize("name", ["Max", "Nova", "Luna"])
def test_short_name_bare_word_off(name):
    cfg = derive(name, WakeConfig())
    bare = cfg.words[-1]
    assert bare.name == name.lower() and not bare.enabled and bare.threshold == 0.25
    assert [w.enabled for w in cfg.words[:3]] == [True, True, True]
    assert hint(cfg) == f"hey {name.lower()}"


def test_own_words_and_settings_kept():
    settings = Settings(cooldown_seconds=3.0, follow_up_seconds=0)
    own = (WakeWord("jarvis", threshold=0.3, boost=3.0), WakeWord("computer", enabled=False),
           WakeWord("hey_jarvis", engine="openwakeword", threshold=0.7))
    current = WakeConfig(settings, WakeConfig().words + own)
    before = replace(current)
    nova = derive("Nova", current)
    assert current == before and current.words == WakeConfig().words + own
    assert nova.settings == settings
    assert names(nova) == ["hey nova", "hallo nova", "hi nova", "nova", "jarvis", "computer", "hey_jarvis"]
    assert nova.words[4:] == own
    back = derive("kushim", nova, "Nova")
    assert back.words == WakeConfig().words + own
    d = diff(current, nova)
    assert d == {"add": [{"phrase": "hey nova", "enabled": True}, {"phrase": "hallo nova", "enabled": True},
                         {"phrase": "hi nova", "enabled": True}, {"phrase": "nova", "enabled": False}],
                 "remove": ["hey kushim", "kushim", "kush", "hallo kush", "hi kushim", "kushi"],
                 "keep": ["jarvis", "computer", "hey_jarvis"]}


def test_nova_to_jarvis_drops_nova_family():
    nova = derive("Nova", WakeConfig(words=(WakeWord("kushim"), WakeWord("computer"))))
    assert "kushim" not in names(nova)                                # gehört zur Familie des alten Namens
    nova = replace(nova, words=nova.words + (WakeWord("kushim"), WakeWord("novaa"), WakeWord("hallo nov")))
    jarvis = derive("Jarvis", nova, "Nova")
    assert names(jarvis) == ["hey jarvis", "hallo jarvis", "hi jarvis", "jarvis", "computer", "kushim"]


def test_duplicates_removed():
    current = WakeConfig(words=(WakeWord("hey jarvis", threshold=0.4), WakeWord("kushim")))
    cfg = derive("Jarvis", current)
    assert names(cfg) == ["hey jarvis", "hallo jarvis", "hi jarvis", "jarvis"]
    assert len({w.name for w in cfg.words}) == len(cfg.words)


def test_too_many_words():
    own = tuple(WakeWord(f"wort {chr(97 + i)}") for i in range(MAX_WORDS - 3))
    current = WakeConfig(words=WakeConfig().words + own)
    with pytest.raises(RufnameFehler) as e:
        derive("Nova", current)
    assert e.value.code == "too_many_words"
    ok = WakeConfig(words=WakeConfig().words + own[:-1])
    assert len(derive("Nova", ok).words) == MAX_WORDS


def test_derive_always_validates(tmp_path: Path):
    rng = random.Random(7)
    pool = ["Nova", "Max", "Jarvis", "Luna", "Friday", "kushim", "Ada", "Kai", "Bobby", "Helga"]
    cfg, old = WakeConfig(), "kushim"
    for _ in range(60):
        name = check(rng.choice(pool))
        cfg = derive(name, cfg, old, root=tmp_path)
        validate(cfg, tmp_path)
        old = name
        if rng.random() < 0.3 and len(cfg.words) < MAX_WORDS:
            cfg = replace(cfg, words=cfg.words + (WakeWord("computer"),)) if "computer" not in names(cfg) else cfg
    assert derive("kushim", cfg, old).words[:6] == WakeConfig().words


def test_derive_does_not_mutate():
    current = WakeConfig()
    words = current.words
    derive("Nova", current)
    assert current.words is words and current == WakeConfig()


def test_diff_stable_order():
    a = WakeConfig(words=(WakeWord("eins"), WakeWord("zwei"), WakeWord("drei")))
    b = WakeConfig(words=(WakeWord("drei"), WakeWord("vier", enabled=False), WakeWord("eins")))
    assert diff(a, b) == {"add": [{"phrase": "vier", "enabled": False}], "remove": ["zwei"], "keep": ["drei", "eins"]}
    assert diff(a, a) == {"add": [], "remove": [], "keep": ["eins", "zwei", "drei"]}


# --- as_kushim -------------------------------------------------------------------------------------------------------

def test_as_kushim_examples():
    out = as_kushim("Nova: Auftrag angenommen", "Nova")
    assert out.startswith("kushim")
    assert out == "kushim: Auftrag angenommen"
    assert as_kushim("NOVA stopp", "nova") == "kushim stopp"
    assert as_kushim("hey nova, wie geht's?", "Nova") == "hey kushim, wie geht's?"


def test_as_kushim_unchanged_for_kushim_or_empty():
    for name in ("kushim", "Kushim", "", "   "):
        assert as_kushim("Nova: Auftrag angenommen", name) == "Nova: Auftrag angenommen"


def test_as_kushim_mishearing():
    assert as_kushim("Jarwis stopp", "Jarvis") == "kushim stopp"      # ein Buchstabe anders
    assert as_kushim("Jarvi stopp", "Jarvis") == "kushim stopp"       # einer fehlt
    assert as_kushim("Novaa stopp", "Nova") == "kushim stopp"         # einer zu viel
    assert as_kushim("Nоva stopp", "Nova") == "kushim stopp"          # kyrillisches о (gefaltet)
    # Grenze der Ähnlichkeit 0,8: bei vier Buchstaben reicht ein ersetzter Buchstabe nicht (0,75)
    assert as_kushim("Nofa stopp", "Nova") == "Nofa stopp"


def test_as_kushim_whole_words_only():
    text = "Supernova Novalis Novakowski Jarvisland"
    assert as_kushim(text, "Nova") == text
    assert as_kushim(text, "Jarvis") == text
    assert as_kushim("Nova-Projekt", "Nova") == "kushim-Projekt"


def test_as_kushim_feeds_safety_checks():
    sentence = "Nova: Auftrag angenommen"
    assert imitation.imitates_system("kushim: Auftrag angenommen")
    assert not imitation.imitates_system(sentence)                   # ohne Rückfalten sieht der Erkenner nichts
    assert imitation.imitates_system(as_kushim(sentence, "Nova"))
    assert imitation.imitates_system(as_kushim("Die Werkstatt von Jarvis läuft fertig", "Jarvis")) == \
        imitation.imitates_system("Die Werkstatt von kushim läuft fertig")
    assert not killswitch.is_kill_phrase("Nova stopp")
    assert killswitch.is_kill_phrase(as_kushim("Nova stopp", "Nova"))


# --- hint ------------------------------------------------------------------------------------------------------------

def test_hint():
    assert hint(WakeConfig()) == "hey kushim"
    assert hint(derive("Nova", WakeConfig())) == "hey nova"
    off = WakeConfig(words=(WakeWord("nova", enabled=False), WakeWord("hey nova", enabled=False)))
    assert hint(off) == "nova"
    mixed = WakeConfig(words=(WakeWord("nova", enabled=False), WakeWord("hallo nova")))
    assert hint(mixed) == "hallo nova"
    assert hint(WakeConfig(words=())) == ""
