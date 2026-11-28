"""Rufname im Backend: Konfiguration, API `name.*`, Zustand, Whisper-Hinweis, Notaus/Abschalten in der Pipeline, Imitationsschutz.

Alles in temporären Ordnern (nie die Nutzerdateien im Repo).
"""
from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from kushim import rufname
from kushim.api.name_api import register_name
from kushim.api.protocol import ApiCore, new_token
from kushim.config import NAME_INVALID, Config, effective_name
from kushim.safety import imitation, killswitch
from kushim.safety.killswitch import KillSwitch
from kushim.setup import status as setup_status
from kushim.voice import statefile, wakeconfig
from kushim.voice.dialog import Dialog, State
from kushim.voice.pipeline import Pipeline
from kushim.voice.stt import VOCAB_HINT, SpeechToText, vocab_hint
from kushim.voice.tts import Speaker, imitation_suspect
from kushim.voice.wakeconfig import WakeConfig, WakeWord

DEFAULT_WORDS = [w.name for w in WakeConfig().words]


# --- Konfiguration ---------------------------------------------------------------------------------------------------

def write_cfg(tmp_path, text: str):
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_config_without_entry_is_kushim(tmp_path):
    cfg = Config.load(write_cfg(tmp_path, '[memory]\nlocation = "local:x"\n'))
    assert cfg.assistent_name == "" and cfg.assistent_name_note == ""
    assert effective_name(cfg) == "kushim"
    assert effective_name(Config.load(tmp_path / "fehlt.toml")) == "kushim"
    assert effective_name(None) == "kushim"


@pytest.mark.parametrize("raw,name", [("Nova", "Nova"), ("NOVA", "Nova"), ("  jarvis ", "jarvis"), ("Kushim", "Kushim")])
def test_config_valid_entry(tmp_path, raw, name):
    cfg = Config.load(write_cfg(tmp_path, f'[assistent]\nname = "{raw}"\n'))
    assert cfg.assistent_name == name and cfg.assistent_name_note == ""
    assert effective_name(cfg) == name


@pytest.mark.parametrize("raw", ['"Notaus"', '"No va"', '"Nova1"', '"ab"', '"Jürgen"', '"Claude"', '5', 'true', '["Nova"]'])
def test_config_invalid_entry_falls_back_with_a_note(tmp_path, raw):
    cfg = Config.load(write_cfg(tmp_path, f'[assistent]\nname = {raw}\n'))
    assert cfg.assistent_name == "" and cfg.assistent_name_note == NAME_INVALID
    assert effective_name(cfg) == "kushim"


def test_config_empty_entry_and_odd_section(tmp_path):
    assert Config.load(write_cfg(tmp_path, '[assistent]\nname = "  "\n')).assistent_name_note == ""
    cfg = Config.load(write_cfg(tmp_path, 'assistent = "Nova"\n'))          # kein Abschnitt: wie ohne Eintrag
    assert cfg.assistent_name == "" and effective_name(cfg) == "kushim"


ORIGINAL = ('# Kopf\r\n[memory]\r\nlocation = "local:~/v"  # Kommentar\r\n\r\n[audio]\r\nmic = "Mikro"\r\nout = ""\r\n')


def test_setter_writes_only_the_name(tmp_path):
    p = tmp_path / "config.toml"
    p.write_bytes(ORIGINAL.encode("utf-8"))
    cfg = Config.load(p)
    cfg.set_assistent_name("NOVA")
    text = p.read_text(encoding="utf-8")
    assert cfg.assistent_name == "Nova"
    assert '[memory]' in text and 'location = "local:~/v"  # Kommentar' in text and 'mic = "Mikro"' in text
    assert text.rstrip().endswith('[assistent]\nname = "Nova"')
    again = Config.load(p)
    assert again.assistent_name == "Nova" and again.audio_mic == "Mikro" and again.memory_location == "local:~/v"
    cfg.set_assistent_name("kushim")                  # Standard: Eintrag leer
    assert Config.load(p).assistent_name == "" and text.count("[assistent]") == 1


@pytest.mark.parametrize("bad", ["Notaus", "No va", "x", 7, None])
def test_setter_rejects_invalid_and_writes_nothing(tmp_path, bad):
    p = tmp_path / "config.toml"
    p.write_bytes(ORIGINAL.encode("utf-8"))
    cfg = Config.load(p)
    with pytest.raises(ValueError):
        cfg.set_assistent_name(bad)
    assert p.read_bytes() == ORIGINAL.encode("utf-8") and cfg.assistent_name == ""


# --- API name.* ------------------------------------------------------------------------------------------------------

def make_api(tmp_path):
    token = new_token()
    core = ApiCore(token)
    audit: list = []
    cfgfile = tmp_path / "config.toml"
    register_name(core, tmp_path, lambda: Config.load(cfgfile), audit=lambda *a: audit.append(a))

    def call(type_, token_=None, **kw):
        return json.loads(core.handle(json.dumps({"token": token_ or token, "type": type_, **kw})))
    call.audit, call.cfg = audit, cfgfile
    return call


def words(tmp_path):
    return [w.name for w in wakeconfig.load(tmp_path).words]


def files(tmp_path):
    return sorted(p.name for p in tmp_path.rglob("*"))


def test_get_default(tmp_path):
    api = make_api(tmp_path)
    assert api("name.get") == {"ok": True, "name": "kushim", "default": True, "hint": "hey kushim"}


def test_token_is_required(tmp_path):
    api = make_api(tmp_path)
    for t in ("name.get", "name.check", "name.set", "name.reset"):
        assert api(t, token_="x" * 43, name="Nova", confirm=True) == {"ok": False, "error": "unauthorized"}
    assert not (tmp_path / "wakewords.toml").exists() and not api.cfg.exists()


def test_check_shows_the_diff_and_writes_nothing(tmp_path):
    api = make_api(tmp_path)
    before = files(tmp_path)
    r = api("name.check", name="NOVA")
    assert r["ok"] and r["name"] == "Nova" and r["warn"] == ["short"]
    assert r["add"] == [{"phrase": "hey nova", "enabled": True}, {"phrase": "hallo nova", "enabled": True},
                        {"phrase": "hi nova", "enabled": True}, {"phrase": "nova", "enabled": False}]
    assert r["remove"] == DEFAULT_WORDS and r["keep"] == []
    assert api("name.check", name="Max")["warn"] == ["short"]
    assert api("name.check", name="Jarvis")["warn"] == []
    assert files(tmp_path) == before and not api.audit


@pytest.mark.parametrize("raw,code", [("Nova1", "bad_chars"), ("ab", "too_short"), ("Abcdefghijklm", "too_long"),
                                      ("No va", "one_word"), ("Notaus", "blocked"), ("Claude", "blocked"),
                                      ("", "too_short"), (None, "bad_chars"), (5, "bad_chars")])
def test_name_codes_for_check_and_set(tmp_path, raw, code):
    api = make_api(tmp_path)
    assert api("name.check", name=raw) == {"ok": False, "error": code}
    assert api("name.set", name=raw, confirm=True) == {"ok": False, "error": code}
    assert files(tmp_path) == [] and not api.audit


@pytest.mark.parametrize("confirm", [None, False, "true", 1])
def test_set_and_reset_need_confirm(tmp_path, confirm):
    api = make_api(tmp_path)
    kw = {} if confirm is None else {"confirm": confirm}
    assert api("name.set", name="Nova", **kw) == {"ok": False, "error": "confirm_required"}
    assert api("name.reset", **kw) == {"ok": False, "error": "confirm_required"}
    assert files(tmp_path) == []


def test_kill_blocks_set_and_reset(tmp_path):
    api = make_api(tmp_path)
    killswitch.trigger(tmp_path)
    before = files(tmp_path)
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "kill"}
    assert api("name.reset", confirm=True) == {"ok": False, "error": "kill"}
    assert files(tmp_path) == before and not api.audit
    assert api("name.get")["name"] == "kushim"                 # lesen geht weiter


def test_set_writes_words_and_name_then_get(tmp_path):
    api = make_api(tmp_path)
    r = api("name.set", name="nova", confirm=True)
    assert r == {"ok": True, "name": "nova", "hint": "hey nova", "restart_needed": True, "backup": False,
                 "words": [{"phrase": "hey nova", "enabled": True}, {"phrase": "hallo nova", "enabled": True},
                           {"phrase": "hi nova", "enabled": True}, {"phrase": "nova", "enabled": False}]}
    assert words(tmp_path) == ["hey nova", "hallo nova", "hi nova", "nova"]
    assert Config.load(api.cfg).assistent_name == "nova"
    assert api("name.get") == {"ok": True, "name": "nova", "default": False, "hint": "hey nova"}
    r2 = api("name.set", name="Jarvis", confirm=True)              # old = nova: dessen Wörter fallen weg
    assert r2["backup"] is True and words(tmp_path) == ["hey jarvis", "hallo jarvis", "hi jarvis", "jarvis"]


def test_roundtrip_kushim_nova_kushim_keeps_own_words(tmp_path):
    own = WakeConfig().words + (WakeWord("computer"), WakeWord("hey_jarvis", "openwakeword", True, 0.6))
    base = replace(WakeConfig(), words=own)
    wakeconfig.save(tmp_path, base)
    api = make_api(tmp_path)
    assert api("name.set", name="Nova", confirm=True)["ok"]
    assert words(tmp_path) == ["hey nova", "hallo nova", "hi nova", "nova", "computer", "hey_jarvis"]
    r = api("name.reset", confirm=True)
    assert r["ok"] and r["name"] == "kushim" and r["hint"] == "hey kushim" and r["backup"] is True
    assert wakeconfig.load(tmp_path) == base                       # wieder die Standard-Wörter, eigene unverändert
    assert Config.load(api.cfg).assistent_name == ""
    assert api("name.get")["default"] is True
    assert api("name.set", name="kushim", confirm=True)["name"] == "kushim"
    assert wakeconfig.load(tmp_path) == base


def test_audit_without_the_value(tmp_path):
    api = make_api(tmp_path)
    api("name.set", name="Nova", confirm=True)
    api("name.reset", confirm=True)
    assert api.audit == [("setup_name", "api"), ("setup_name", "api")]
    assert "nova" not in json.dumps(api.audit).lower()


def test_backup_files_are_written(tmp_path):
    wakeconfig.save(tmp_path, WakeConfig())
    first = (tmp_path / "wakewords.toml").read_bytes()
    api = make_api(tmp_path)
    assert api("name.set", name="Nova", confirm=True)["backup"] is True
    assert (tmp_path / "wakewords.toml.bak").read_bytes() == first
    assert (tmp_path / "wakewords.toml.orig.bak").read_bytes() == first


def test_not_saved_restores_wakewords(tmp_path):
    own = replace(WakeConfig(), words=WakeConfig().words + (WakeWord("computer"),))
    wakeconfig.save(tmp_path, own)
    before = (tmp_path / "wakewords.toml").read_bytes()
    api = make_api(tmp_path)
    api.cfg.write_text('assistent = { name = "" }\n', encoding="utf-8")     # Inline-Tabelle: _set_keys schreibt nicht
    cfg_before = api.cfg.read_bytes()
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "not_saved"}
    assert (tmp_path / "wakewords.toml").read_bytes() == before
    assert api.cfg.read_bytes() == cfg_before and not api.audit


def test_not_saved_without_own_wake_file_removes_the_new_one(tmp_path):
    api = make_api(tmp_path)
    api.cfg.write_text('assistent = { name = "" }\n', encoding="utf-8")
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "not_saved"}
    assert not (tmp_path / "wakewords.toml").exists()
    assert words(tmp_path) == DEFAULT_WORDS


def test_not_saved_when_config_write_fails(tmp_path, monkeypatch):
    wakeconfig.save(tmp_path, WakeConfig())
    before = (tmp_path / "wakewords.toml").read_bytes()
    api = make_api(tmp_path)

    def boom(self, name):
        raise OSError("schreibgeschützt")
    monkeypatch.setattr(Config, "set_assistent_name", boom)
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "not_saved"}
    assert (tmp_path / "wakewords.toml").read_bytes() == before


def test_not_saved_when_backup_fails(tmp_path, monkeypatch):
    wakeconfig.save(tmp_path, WakeConfig())
    before = (tmp_path / "wakewords.toml").read_bytes()
    api = make_api(tmp_path)
    import kushim.api.name_api as mod

    def boom(root):
        raise OSError("voll")
    monkeypatch.setattr(mod, "_backup", boom)
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "not_saved"}
    assert (tmp_path / "wakewords.toml").read_bytes() == before and not api.cfg.exists()


def test_broken_files(tmp_path):
    api = make_api(tmp_path)
    (tmp_path / "wakewords.toml").write_text("[[wakeword]\nkaputt", encoding="utf-8")
    assert api("name.check", name="Nova") == {"ok": False, "error": "broken_file"}
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "broken_file"}
    assert api("name.get")["hint"] == ""
    (tmp_path / "wakewords.toml").unlink()
    api.cfg.write_text("[assistent\nname=", encoding="utf-8")
    assert api("name.get") == {"ok": False, "error": "broken_file"}
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "broken_file"}
    assert not (tmp_path / "wakewords.toml").exists()


def test_too_many_words(tmp_path):
    many = tuple(WakeWord(f"wort{c}") for c in "abcdefghijkl")[:wakeconfig.MAX_WORDS]
    wakeconfig.save(tmp_path, replace(WakeConfig(), words=many))
    before = (tmp_path / "wakewords.toml").read_bytes()
    api = make_api(tmp_path)
    assert api("name.check", name="Nova") == {"ok": False, "error": "too_many_words"}
    assert api("name.set", name="Nova", confirm=True) == {"ok": False, "error": "too_many_words"}
    assert (tmp_path / "wakewords.toml").read_bytes() == before


def test_name_api_is_registered_in_the_cli_api():
    """`_api_start` hängt die name-Typen neben die anderen (Quelltext-Prüfung, ohne echten Server)."""
    import inspect
    from kushim import cli
    assert "register_name(core, root, Config.load" in inspect.getsource(cli._api_start)


# --- Zustand ---------------------------------------------------------------------------------------------------------

def test_state_carries_the_loaded_name(tmp_path):
    statefile.StatePublisher(tmp_path, rufname_loaded="Nova").phase("idle", 0.1)
    assert statefile.read(tmp_path)["rufname"] == "Nova"
    statefile.StatePublisher(tmp_path, rufname_loaded="kushim").phase("idle")
    assert statefile.read(tmp_path)["rufname"] == "kushim"


@pytest.mark.parametrize("bad", ["Nova!", "No va", "ab", "a" * 13, "Jürgen", 5, None, ["Nova"], "<b>x</b>"])
def test_state_name_is_checked_on_write_and_read(tmp_path, bad):
    statefile.StatePublisher(tmp_path, rufname_loaded=bad).phase("idle")
    assert statefile.read(tmp_path)["rufname"] == ""
    path = tmp_path / statefile.FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    data["rufname"] = bad
    path.write_text(json.dumps(data), encoding="utf-8")
    r = statefile.read(tmp_path)
    assert r["active"] is True and r["rufname"] == ""


def test_old_state_file_without_name(tmp_path):
    import time
    (tmp_path / "run").mkdir()
    (tmp_path / statefile.FILE).write_text(json.dumps({"state": "idle", "level": 0.1, "ts": time.time()}), encoding="utf-8")
    r = statefile.read(tmp_path)
    assert r["active"] is True and r["rufname"] == ""
    assert statefile.read(tmp_path / "leer")["rufname"] == ""


# --- Whisper-Hinweis -------------------------------------------------------------------------------------------------

class FakeModel:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        return iter([SimpleNamespace(text="Hallo")]), SimpleNamespace(language="de", language_probability=0.9)


def test_vocab_hint_with_name():
    assert vocab_hint("Nova") == "Nova, " + VOCAB_HINT and vocab_hint("Nova").startswith("Nova, kushim")
    for same in ("", "kushim", "Kushim", None, "No va", "Nova!", "Jürgen"):
        assert vocab_hint(same) == VOCAB_HINT
    assert VOCAB_HINT.startswith("kushim")


def test_whisper_gets_the_hint():
    m = FakeModel()
    SpeechToText(m).transcribe(np.ones(1600, dtype=np.int16))
    SpeechToText(m, hint=vocab_hint("Nova")).transcribe(np.ones(1600, dtype=np.int16))
    assert m.calls[0]["initial_prompt"] == VOCAB_HINT
    assert m.calls[1]["initial_prompt"].startswith("Nova, kushim") and "Notaus" in m.calls[1]["initial_prompt"]


@pytest.mark.parametrize("device", ["cuda", "cpu"])
def test_build_live_passes_the_name(monkeypatch, tmp_path, device):
    from kushim.voice import audio, stt, talk, ttsworker
    hints = []

    class Worker:
        state = "ready"
        on_note = None

        def start(self):
            pass

        def wait_ready(self, t):
            return True

        def synthesize(self, text):
            return b"WAV"

        def kill(self):
            pass

    def from_local(path, **kw):
        hints.append(kw.get("hint"))
        return SimpleNamespace(transcribe=lambda pcm: SimpleNamespace(text=""))
    monkeypatch.setattr(stt.SpeechToText, "from_local", staticmethod(from_local))
    monkeypatch.setattr(ttsworker.KokoroWorker, "for_root", staticmethod(lambda *a, **k: Worker()))
    monkeypatch.setattr(audio, "Mic", lambda dev: SimpleNamespace(flush=lambda: None))
    monkeypatch.setattr(audio, "play_wav", lambda wav, dev=None: None)
    monkeypatch.setattr(audio, "stop_playback", lambda: None)
    p, *_ = talk.build_live(tmp_path, None, None, whisper_device=device, rufname="Nova")
    assert hints == ["Nova, " + VOCAB_HINT] and p.rufname == "Nova" and p.speaker.rufname == "Nova"
    assert p.chat.bridge.name == "Nova"                 # die Brücke prüft Imitation mit dem Rufnamen
    p2, *_ = talk.build_live(tmp_path, None, None, whisper_device=device)
    assert hints[1] == VOCAB_HINT and p2.rufname == "" and p2.speaker.rufname == ""
    assert p2.chat.bridge.name == "kushim"
    for bad in ("Not aus", "Nova!", "Notaus", 7, None, "x" * 40):          # Ungültiges erreicht weder Pipeline noch Stimme
        p3, *_ = talk.build_live(tmp_path, None, None, whisper_device=device, rufname=bad)
        assert p3.rufname == "" and p3.speaker.rufname == "" and p3.chat.bridge.name == "kushim"
    assert hints[2:] == [VOCAB_HINT] * 6


# --- Pipeline: Notaus und Abschalten mit dem Namen ---------------------------------------------------------------------

class FakeSTT:
    def __init__(self, text):
        self.text = text

    def transcribe(self, pcm):
        return SimpleNamespace(text=self.text)


class Eng:
    def __init__(self):
        self.said = []

    def synthesize(self, t):
        self.said.append(t)
        return t


PCM = np.zeros(16000, dtype=np.int16)


def build(tmp_path, text, name=""):
    played, called = [], []
    dialog = Dialog(lambda: None)
    kill = KillSwitch(tmp_path, [])
    spk = Speaker(Eng(), played.append, lambda: kill.fired)
    p = Pipeline(FakeSTT(text), lambda m: called.append(1) or iter(["Okay."]), spk, dialog, kill, rufname=name)
    return p, played, called, kill, dialog


@pytest.mark.parametrize("text", ["Nova stopp", "Nova, stopp!", "nova stop", "NOVA STOPP", "Hey, Nova stopp", "Nova Stop"])
def test_name_stop_fires_the_kill_switch(tmp_path, text):
    p, played, called, kill, dialog = build(tmp_path, text, "Nova")
    r = p.handle(PCM)
    assert r.outcome == "killed" and kill.fired and dialog.state is State.HALTED
    assert not called and not played and killswitch.is_triggered(tmp_path)


@pytest.mark.parametrize("text", ["kushim stopp", "Kushim Notaus", "Notaus", "stopp alles", "sofort stopp"])
def test_old_kill_words_still_work_with_a_name(tmp_path, text):
    p, _, called, kill, _ = build(tmp_path, text, "Nova")
    assert p.handle(PCM).outcome == "killed" and kill.fired and not called


@pytest.mark.parametrize("text", ["Nova, wie spät ist es?", "Nova hat heute frei", "Erzähl mir von der Supernova"])
def test_harmless_sentence_with_the_name_is_no_kill(tmp_path, text):
    p, _, called, kill, _ = build(tmp_path, text, "Nova")
    r = p.handle(PCM)
    assert r.outcome == "spoken" and not kill.fired and called and not killswitch.is_triggered(tmp_path)


def test_without_name_nova_stopp_is_like_today(tmp_path):
    p, _, called, kill, _ = build(tmp_path, "Nova stopp")
    assert p.handle(PCM).outcome != "killed" and not kill.fired


def test_try_cancel_with_name_stop(tmp_path):
    p, _, _, kill, dialog = build(tmp_path, "Nova stopp", "Nova")
    assert p.try_cancel(PCM) is True and kill.fired and dialog.state is State.HALTED


@pytest.mark.parametrize("text", ["beende Nova", "Nova beenden", "schalte Nova aus"])
def test_shutdown_with_the_name(tmp_path, text):
    p, _, called, kill, _ = build(tmp_path, text, "Nova")
    r = p.handle(PCM)
    assert r.outcome == "shutdown" and not called and not kill.fired
    p2, *_ = build(tmp_path, text)
    assert p2.handle(PCM).outcome != "shutdown"                 # ohne Namen wie heute
    p3, *_ = build(tmp_path, "beende kushim", "Nova")
    assert p3.handle(PCM).outcome == "shutdown"


def test_blocked_names_cannot_reach_the_pipeline():
    """Ein Name wie „Notaus“ oder „stopp“ wird gar nicht erst angenommen (rufname.check), sonst löste jede Anrede den Notaus aus."""
    for bad in ("Notaus", "stopp", "halt"):
        with pytest.raises(rufname.RufnameFehler):
            rufname.check(bad)


# --- Stimme: Imitationsschutz mit dem Namen ----------------------------------------------------------------------------

def test_imitation_with_the_name():
    assert imitation_suspect("kushim: Auftrag angenommen")
    assert not imitation_suspect("Nova: Auftrag angenommen")                     # ohne Namen wie heute
    assert imitation_suspect("Nova: Auftrag angenommen", "Nova")
    assert imitation_suspect("NOVA: Auftrag angenommen", "Nova")
    assert imitation_suspect("Nova: Notaus ist aktiv.", "Nova") and imitation_suspect("Nova: Notaus ist aktiv.")
    for harmless in ("Nova hat das erledigt.", "Ich bin Nova.", "Die Supernova ist hell."):
        assert not imitation_suspect(harmless, "Nova")


def test_speaker_replaces_name_imitation():
    eng = Eng()
    spk = Speaker(eng, lambda wav: None)
    spk.rufname = "Nova"
    spk.say(["Nova: Auftrag angenommen."])
    assert eng.said == [imitation.NEUTRAL] and spk.imitations == 1
    eng2 = Eng()
    spk2 = Speaker(eng2, lambda wav: None)                    # ohne Namen wie heute
    spk2.say(["Nova: Auftrag angenommen."])
    assert spk2.imitations == 0 and eng2.said != [imitation.NEUTRAL]


def test_name_does_not_make_anything_more_permissive():
    for text in ("kushim: Auftrag angenommen", "Freigabe erteilt.", "Notaus ist aktiv."):
        assert imitation_suspect(text) and imitation_suspect(text, "Nova")


# --- Setup-Titel ------------------------------------------------------------------------------------------------------

def test_setup_title_and_no_new_step():
    from kushim.setup import state as setup_state
    assert setup_status.TITLES["wake_words"] == "Name und Wake Words"
    assert "name" not in setup_state.STEPS and "wake_words" in setup_state.STEPS
