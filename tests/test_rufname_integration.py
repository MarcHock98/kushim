"""Rufname über die Modulgrenzen (Test-Manager, 2026-11-28).

Die Einzelteile prüfen test_rufname.py, test_rufname_backend.py und test_channel_rufname.py. Hier der ganze Weg des Namens:
- config.toml -> cli._start_run -> launch -> run/kushim-mcp.json -> `--rufname` -> Channel -> instructions / sprich,
- config.toml -> cli talk -> build_live -> Whisper-Hinweis, Pipeline, Speaker, Brücke; dazu StatePublisher (voice.state),
- name.set -> frisches Config.load und wakeconfig.load (auch „kushim“ und Groß-/Kleinschreibung),
- der API-Vertrag zwischen Backend (name_api, statefile) und App (ui/src/lib/rufname.ts, NameSetting.tsx, mock.ts).
Alles in temporären Ordnern; die Nutzerdateien im Repo werden weder gelesen noch geschrieben.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from kushim import cli, rufname
from kushim.api.name_api import register_name
from kushim.api.protocol import ApiCore, new_token
from kushim.channel import launch
from kushim.channel import server as ch
from kushim.claude_cli import base
from kushim.config import Config, effective_name
from kushim.safety import imitation
from kushim.voice import statefile, wakeconfig
from kushim.voice.pipeline import strip_wake_words
from kushim.voice.stt import VOCAB_HINT
from kushim.voice.wakeconfig import WakeConfig, WakeWord

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "ui" / "src"
INSTRUCTIONS_SHA = "ce6282ce8b32301143c54fee7c7f406f284a7b5d2b0d0c13263ef102962c6c11"     # Stand vor dem Rufnamen
HEUTE_ARGS = ["-m", "kushim.channel"]
EXE = Path("C:/fake/claude.exe")


class Stop(Exception):
    pass


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_api(root: Path, cfgfile: Path):
    token = new_token()
    core = ApiCore(token)
    register_name(core, root, lambda: Config.load(cfgfile))

    def call(type_, **kw):
        return json.loads(core.handle(json.dumps({"token": token, "type": type_, **kw})))
    return call


def channel_replies(name: str) -> tuple[str, dict]:
    """Was Claude vom Kanal mit diesem Namen bekommt: (instructions, Werkzeug sprich)."""
    out = io.StringIO()
    c = ch.Channel(out, log=lambda s: None, name=name)
    c.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    c.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    got = [json.loads(line) for line in out.getvalue().splitlines()]
    return got[0]["result"]["instructions"], got[1]["result"]["tools"][0]


# --- 1. config.toml -> kushim start -> run/kushim-mcp.json -> --rufname -> Channel ----------------------------------------

@pytest.fixture
def start_env(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    (proj / ".git").mkdir(parents=True)
    for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA",
                "CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION"):
        monkeypatch.delenv(var, raising=False)
    cfgfile = tmp_path / "config.toml"
    base_text = (f'[memory]\nlocation = "local:{(tmp_path / "vault").as_posix()}"\n'
                 f'[claude]\nfolders = ["proj|{proj.as_posix()}"]\n')
    cfgfile.write_text(base_text, encoding="utf-8")
    monkeypatch.setenv("KUSHIM_CONFIG", str(cfgfile))
    monkeypatch.setattr(base, "find_claude", lambda: EXE)
    monkeypatch.setattr(base, "version", lambda exe: (2, 1, 311))
    monkeypatch.setattr(base, "auth_status", lambda exe: SimpleNamespace(logged_in=True, method="claude.ai"))
    from kushim.claude_cli import folders as cfolders
    real = cfolders.validate_path
    monkeypatch.setattr(cfolders, "validate_path", lambda raw, vault: real(raw, vault, home=tmp_path / "home"))
    real_launch = launch.launch
    argvs: list = []

    def fake_launch(exe, folder, root, **kw):          # das echte launch (schreibt die MCP-Datei), nur ohne Prozess und Selbsttest
        real_launch(exe, folder, root, popen=lambda argv, **k: argvs.append(argv), hook_test=lambda: None, **kw)
        raise launch.HookFehler("Testende")            # danach nichts mehr starten (kein talk, kein Fenster)
    monkeypatch.setattr(launch, "launch", fake_launch)
    monkeypatch.setattr(cli, "_main", lambda argv: pytest.fail("talk darf in diesem Test nicht starten"))

    def run(extra: str = "") -> dict:
        cfgfile.write_text(base_text + extra, encoding="utf-8")
        args = SimpleNamespace(folder=None, mic=None, out=None, ui=False, no_ui=True, vollbild=False)
        assert cli._start(args, Config.load(cfgfile), tmp_path) == 1          # 1: unser HookFehler nach dem Schreiben
        return json.loads((tmp_path / launch.CONFIG).read_text(encoding="utf-8"))
    return SimpleNamespace(run=run, cfg=cfgfile, root=tmp_path, argvs=argvs, base=base_text)


def _server_args(mcp: dict) -> list[str]:
    assert list(mcp) == ["mcpServers"] and list(mcp["mcpServers"]) == [launch.SERVER_NAME]
    entry = mcp["mcpServers"][launch.SERVER_NAME]
    assert set(entry) == {"command", "args"} and entry["args"][:2] == HEUTE_ARGS
    return entry["args"]


@pytest.mark.parametrize("extra,name", [
    ('[assistent]\nname = "Nova"\n', "Nova"),
    ('[assistent]\nname = "NOVA"\n', "Nova"),
    ('[assistent]\nname = "jarvis"\n', "jarvis"),
    ('[assistent]\nname = "Iris"\n', "Iris"),
])
def test_start_chain_carries_the_name_from_config_to_the_channel(start_env, extra, name):
    args = _server_args(start_env.run(extra))
    assert args == HEUTE_ARGS + ["--rufname", name]
    got = ch.rufname_arg(args[2:])                       # so sieht `python -m kushim.channel` seine Argumente
    assert got == name
    instr, sprich = channel_replies(got)
    assert instr == ch.instructions(name) and instr.startswith(f"Du bist {name}. {name} ist dein Name")
    assert ch.PROGRAMM_SATZ in instr and sprich == ch.sprich_tool(name) and f"Sprich als {name}" in sprich["description"]
    assert name not in " ".join(start_env.argvs[-1])     # der Name steht nur in der MCP-Datei, nie in Claudes Befehlszeile


@pytest.mark.parametrize("extra", [
    "",                                                  # kein Abschnitt
    "[assistent]\n",                                     # Abschnitt ohne Eintrag
    '[assistent]\nname = ""\n',                          # leer = Standard (so schreibt name.set „kushim“)
    '[assistent]\nname = "kushim"\n',                    # von Hand
    '[assistent]\nname = "Kushim"\n',
    '[assistent]\nname = "Notaus"\n',                    # ungültig: es gilt kushim
    '[assistent]\nname = "Nova Max"\n',
    '[assistent]\nname = 7\n',
    'assistent = "Nova"\n',                              # falscher Typ des Abschnitts
])
def test_start_chain_without_a_valid_name_is_exactly_like_before(start_env, extra):
    args = _server_args(start_env.run(extra))
    assert args == HEUTE_ARGS
    instr, sprich = channel_replies(ch.rufname_arg(args[2:]))
    assert instr == ch.INSTRUCTIONS and sha(instr) == INSTRUCTIONS_SHA and sprich == ch.SPRICH_TOOL


def test_start_chain_after_name_set_and_reset_through_the_api(start_env):
    api = make_api(start_env.root, start_env.cfg)
    start_env.cfg.write_text(start_env.base, encoding="utf-8")
    assert api("name.set", name="nOVA", confirm=True)["ok"]
    cfg = Config.load(start_env.cfg)                     # was die API schrieb, liest der Start genau so
    args = SimpleNamespace(folder=None, mic=None, out=None, ui=False, no_ui=True, vollbild=False)
    assert cli._start(args, cfg, start_env.root) == 1
    mcp = json.loads((start_env.root / launch.CONFIG).read_text(encoding="utf-8"))
    assert _server_args(mcp) == HEUTE_ARGS + ["--rufname", "nova"]
    assert api("name.reset", confirm=True)["ok"]
    assert cli._start(args, Config.load(start_env.cfg), start_env.root) == 1
    mcp = json.loads((start_env.root / launch.CONFIG).read_text(encoding="utf-8"))
    assert _server_args(mcp) == HEUTE_ARGS


# --- 2. config.toml -> kushim talk -> build_live -> Whisper, Pipeline, Speaker, Brücke; StatePublisher ---------------------

def _fake_heavy_parts(monkeypatch, hints: list):
    from kushim.voice import audio, stt, ttsworker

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

    class Model:
        def __init__(self, hint):
            self.hint = hint

    def from_local(path, **kw):
        hints.append(kw.get("hint"))
        return stt.SpeechToText(Model(kw.get("hint")), hint=kw.get("hint", VOCAB_HINT))
    monkeypatch.setattr(stt.SpeechToText, "from_local", staticmethod(from_local))
    monkeypatch.setattr(ttsworker.KokoroWorker, "for_root", staticmethod(lambda *a, **k: Worker()))
    monkeypatch.setattr(audio, "Mic", lambda dev: SimpleNamespace(flush=lambda: None))
    monkeypatch.setattr(audio, "play_wav", lambda wav, dev=None: None)
    monkeypatch.setattr(audio, "stop_playback", lambda: None)


@pytest.fixture
def talk_env(tmp_path, monkeypatch):
    """`kushim talk` mit config.toml und wakewords.toml aus tmp_path; build_live läuft echt bis auf Whisper, Kokoro, Mikrofon."""
    from kushim.voice import talk, talklog
    import kushim.safety.killswitch as ks
    cfgfile = tmp_path / "config.toml"
    cfgfile.write_text("", encoding="utf-8")
    monkeypatch.setenv("KUSHIM_CONFIG", str(cfgfile))
    monkeypatch.setattr(cli, "_gpu_plan", lambda cfg: ([], SimpleNamespace(whisper_device="cpu", whisper_index=0)))
    monkeypatch.setattr(talklog, "TalkLog", lambda path: SimpleNamespace(write=lambda *a, **k: None))
    monkeypatch.setattr(ks, "is_triggered", lambda root: False)
    real_load = wakeconfig.load
    monkeypatch.setattr(wakeconfig, "load", lambda root: real_load(tmp_path))     # nie die wakewords.toml im Repo
    hints: list = []
    _fake_heavy_parts(monkeypatch, hints)
    real_build = talk.build_live
    built: list = []

    def build_live(root, out_device, in_device, **kw):
        p, kill, mic, ack = real_build(tmp_path, out_device, in_device, **kw)      # tmp_path statt des Repo-Ordners
        built.append(SimpleNamespace(pipeline=p, kill=kill, kw=kw))
        raise Stop()
    monkeypatch.setattr(talk, "build_live", build_live)

    def run():
        with pytest.raises(Stop):
            cli._main(["talk"])
        return built[-1]
    api = make_api(tmp_path, cfgfile)
    return SimpleNamespace(run=run, api=api, cfg=cfgfile, root=tmp_path, hints=hints)


def test_talk_chain_after_name_set(talk_env):
    assert talk_env.api("name.set", name="NOVA", confirm=True)["ok"]
    b = talk_env.run()
    p = b.pipeline
    assert b.kw["rufname"] == "Nova"
    assert b.kw["wake_names"] == ["hey nova", "hallo nova", "hi nova"]        # bloßes „nova“ (4 Buchstaben) bleibt aus
    assert talk_env.hints[-1] == "Nova, " + VOCAB_HINT and p.stt.hint == "Nova, " + VOCAB_HINT
    assert p.rufname == "Nova" and p.speaker.rufname == "Nova" and p.chat.bridge.name == "Nova"
    assert tuple(p.wake_names) == ("hey nova", "hallo nova", "hi nova")
    # Großschreibung im Gesprochenen gegen kleingeschriebene Wake Words: Anrede fällt weg, „NOVA stopp“ ist Notaus
    assert strip_wake_words("Hey Nova, wie spät ist es?", p.wake_names) == "wie spät ist es?"
    assert strip_wake_words("HALLO NOVA mach Licht", p.wake_names) == "mach Licht"
    assert p._kill_text("NOVA STOPP") == "kushim STOPP" and p._kill_text("Nova, wie spät ist es?") is None
    assert p._is_shutdown("beende Nova")
    assert ch.guard_named("Nova: Auftrag angenommen.", p.chat.bridge.name) == (imitation.NEUTRAL, True)


@pytest.mark.parametrize("content", ["", "[assistent]\n", '[assistent]\nname = ""\n', '[assistent]\nname = "kushim"\n',
                                     '[assistent]\nname = "Kushim"\n', '[assistent]\nname = "Notaus"\n'])
def test_talk_chain_without_a_name_is_like_before(talk_env, content):
    talk_env.cfg.write_text(content, encoding="utf-8")
    b = talk_env.run()
    p = b.pipeline
    assert b.kw["wake_names"] == [w.name for w in WakeConfig().enabled()]     # Wake Words unangetastet
    assert talk_env.hints[-1] == VOCAB_HINT and p.stt.hint == VOCAB_HINT
    assert p.chat.bridge.name == "kushim"
    assert p._kill_text("Nova stopp") is None and not p._is_shutdown("beende Nova")
    assert p._kill_text("kushim stopp") == "kushim stopp"
    assert not (talk_env.root / "wakewords.toml").exists()                   # nichts geschrieben


def test_talk_chain_after_reset_is_like_before(talk_env):
    assert talk_env.api("name.set", name="Jarvis", confirm=True)["ok"]
    assert talk_env.run().kw["rufname"] == "Jarvis"
    assert talk_env.api("name.reset", confirm=True)["ok"]
    b = talk_env.run()
    assert b.kw["rufname"] == "" and b.kw["wake_names"] == [w.name for w in WakeConfig().enabled()]
    assert b.pipeline.stt.hint == VOCAB_HINT and b.pipeline.chat.bridge.name == "kushim"


def _talk_until_publisher(tmp_path, monkeypatch, content: str) -> dict:
    """`kushim talk` bis zum StatePublisher; liefert dessen Argumente. Alles Schwere ist gefälscht."""
    from kushim.voice import agents, talk, talklog, wakebuild
    import kushim.safety.killswitch as ks
    cfgfile = tmp_path / "config.toml"
    cfgfile.write_text(content, encoding="utf-8")
    monkeypatch.setenv("KUSHIM_CONFIG", str(cfgfile))
    monkeypatch.setattr(cli, "_gpu_plan", lambda cfg: ([], SimpleNamespace(whisper_device="cpu", whisper_index=0)))
    log = SimpleNamespace(write=lambda *a, **k: None, timed=lambda f, **k: f, tuning=lambda *a, **k: None)
    monkeypatch.setattr(talklog, "TalkLog", lambda path: log)
    monkeypatch.setattr(ks, "is_triggered", lambda root: False)
    monkeypatch.setattr(wakeconfig, "load", lambda root: WakeConfig())
    pipeline = SimpleNamespace(handle=lambda pcm: None, metrics=None, chat=None, tts=None, speaker=None)
    monkeypatch.setattr(talk, "build_live", lambda *a, **kw: (pipeline, SimpleNamespace(actions=[]), None, lambda: None))
    monkeypatch.setattr(agents, "AgentBoard", lambda root, on_event=None: SimpleNamespace(abort_all=lambda: None,
                                                                                         watch=lambda *a, **k: None))
    monkeypatch.setattr(wakebuild, "build_detector", lambda cfg, root: None)
    seen: dict = {}

    def publisher(root, **kw):
        seen.update(kw)
        raise Stop()
    monkeypatch.setattr(statefile, "StatePublisher", publisher)
    with pytest.raises(Stop):
        cli._main(["talk"])
    return seen


@pytest.mark.parametrize("content,loaded", [("", "kushim"), ('[assistent]\nname = ""\n', "kushim"),
                                            ('[assistent]\nname = "NOVA"\n', "Nova"),
                                            ('[assistent]\nname = "Notaus"\n', "kushim")])
def test_talk_publishes_the_loaded_name_for_voice_state(tmp_path, monkeypatch, content, loaded):
    assert _talk_until_publisher(tmp_path, monkeypatch, content)["rufname_loaded"] == loaded


# --- 3. name.set -> frisches Config.load / wakeconfig.load -----------------------------------------------------------------

@pytest.mark.parametrize("typed,stored,shown", [("Nova", "Nova", "Nova"), ("NOVA", "Nova", "Nova"), ("nova", "nova", "nova"),
                                                ("kushim", "", "kushim"), ("KUSHIM", "", "kushim"), ("Kushim", "", "kushim")])
def test_set_then_fresh_loads_agree(tmp_path, typed, stored, shown):
    cfgfile = tmp_path / "config.toml"
    api = make_api(tmp_path, cfgfile)
    r = api("name.set", name=typed, confirm=True)
    assert r["ok"] and r["name"] == shown
    cfg = Config.load(cfgfile)
    assert cfg.assistent_name == stored and cfg.assistent_name_note == "" and effective_name(cfg) == shown
    assert f'name = "{stored}"' in cfgfile.read_text(encoding="utf-8")
    wc = wakeconfig.load(tmp_path)
    assert [{"phrase": w.name, "enabled": w.enabled} for w in wc.words] == r["words"]
    assert rufname.hint(wc) == r["hint"] == api("name.get")["hint"]
    assert all(w.name == w.name.lower() for w in wc.words)                   # Wake Words immer klein
    low = shown.lower()
    assert r["hint"] == f"hey {low}"
    assert api("name.get") == {"ok": True, "name": shown, "default": low == "kushim", "hint": f"hey {low}"}
    # die anderen Teile laden danach dasselbe
    assert cli._rufname_of(cfg) == (rufname.check(stored) if stored else "kushim")
    assert launch.mcp_config("py", cli._rufname_of(cfg))["mcpServers"]["nutzer"]["args"] == (
        HEUTE_ARGS if low == "kushim" else HEUTE_ARGS + ["--rufname", stored])
    if low == "kushim":
        assert wc == WakeConfig()


def test_hand_written_kushim_in_config_counts_as_default_and_set_replaces_its_words(tmp_path):
    cfgfile = tmp_path / "config.toml"
    cfgfile.write_text('[assistent]\nname = "Kushim"\n', encoding="utf-8")
    api = make_api(tmp_path, cfgfile)
    assert api("name.get") == {"ok": True, "name": "Kushim", "default": True, "hint": "hey kushim"}
    pub = statefile.StatePublisher(tmp_path, rufname_loaded=effective_name(Config.load(cfgfile)))
    pub.phase("idle", 0.0)
    assert statefile.read(tmp_path)["rufname"] == "Kushim"          # die App vergleicht ohne Groß-/Kleinschreibung (sameName)
    r = api("name.set", name="Nova", confirm=True)
    assert r["ok"] and [w["phrase"] for w in r["words"]] == ["hey nova", "hallo nova", "hi nova", "nova"]   # kushim-Wörter weg


def test_set_with_a_different_case_of_the_same_name_keeps_the_words(tmp_path):
    cfgfile = tmp_path / "config.toml"
    api = make_api(tmp_path, cfgfile)
    first = api("name.set", name="Nova", confirm=True)["words"]
    r = api("name.set", name="nova", confirm=True)
    assert r["ok"] and r["words"] == first and Config.load(cfgfile).assistent_name == "nova"


def test_own_words_survive_name_changes_and_load_back_unchanged(tmp_path):
    own = replace_words(WakeConfig(), WakeConfig().words + (WakeWord("computer"),))
    wakeconfig.save(tmp_path, own)
    cfgfile = tmp_path / "config.toml"
    api = make_api(tmp_path, cfgfile)
    for name in ("Nova", "Jarvis", "Iris"):
        assert api("name.set", name=name, confirm=True)["ok"]
        names = [w.name for w in wakeconfig.load(tmp_path).words]
        assert "computer" in names and not any("kushim" in n for n in names)
        assert sum(name.lower() in n for n in names) == 4 and len(names) == 5      # nur Wörter des aktuellen Namens
    assert api("name.reset", confirm=True)["ok"]
    assert wakeconfig.load(tmp_path) == own and Config.load(cfgfile).assistent_name == ""


def replace_words(cfg: WakeConfig, words) -> WakeConfig:
    from dataclasses import replace
    return replace(cfg, words=tuple(words))


# --- 4. API-Vertrag Backend <-> App ------------------------------------------------------------------------------------------

def _ts(path: str) -> str:
    p = UI / path
    if not p.exists():
        pytest.skip(f"{path} fehlt")
    return p.read_text(encoding="utf-8")


def _backend_codes() -> set[str]:
    doc = __import__("kushim.api.name_api", fromlist=["x"]).__doc__
    line = next(l for l in doc.splitlines() if l.startswith("Fehlercodes:"))
    return {c.strip(" .") for c in line.split(":", 1)[1].split(",")}


def test_every_backend_error_code_has_a_fixed_text_in_the_app():
    cases = set(re.findall(r'case "([a-z_]+)"', _ts("components/NameSetting.tsx")))
    codes = _backend_codes()
    assert codes == {"confirm_required", "kill", "blocked", "bad_chars", "too_short", "too_long", "one_word",
                     "too_many_words", "broken_file", "not_saved"}
    assert codes <= cases, codes - cases
    # die Codes von rufname.check stehen alle in der Liste
    doc_codes = set(re.findall(r"[a-z_]+", rufname.RufnameFehler.__doc__.split("`code`:", 1)[1]))
    assert doc_codes <= codes


def test_backend_actually_produces_only_documented_codes(tmp_path):
    api = make_api(tmp_path, tmp_path / "config.toml")
    codes = _backend_codes()
    for raw in ("Nova1", "ab", "A" * 13, "No va", "Notaus", None, 5, "", "Növa", "Claude"):
        r = api("name.check", name=raw)
        assert not r["ok"] and r["error"] in codes, raw
    assert api("name.set", name="Nova")["error"] in codes


def test_mock_uses_only_backend_codes_and_the_same_fields():
    mock = _ts("lib/mock.ts")
    part = mock[mock.index("===== Rufname"):mock.index("===== Ende Rufname")]
    mock_codes = set(re.findall(r'"([a-z_]+)"', " ".join(re.findall(r"error:\s*\"[a-z_]+\"|return \"[a-z_]+\"", part))))
    assert mock_codes - {"unknown_type"} <= _backend_codes(), mock_codes
    for field in ("name:", "default:", "hint:", "add:", "remove:", "keep:", "warn:", "words:", "restart_needed:", "backup"):
        assert field in part, field


def test_backend_replies_have_the_fields_the_app_reads(tmp_path):
    api = make_api(tmp_path, tmp_path / "config.toml")
    g = api("name.get")
    assert set(g) == {"ok", "name", "default", "hint"} and isinstance(g["default"], bool)
    c = api("name.check", name="Nova")
    assert set(c) == {"ok", "name", "add", "remove", "keep", "warn"}
    assert all(set(w) == {"phrase", "enabled"} for w in c["add"])
    assert all(isinstance(x, str) for x in c["remove"] + c["keep"] + c["warn"])
    s = api("name.set", name="Nova", confirm=True)
    assert set(s) == {"ok", "name", "hint", "words", "restart_needed", "backup"}
    assert all(set(w) == {"phrase", "enabled"} and isinstance(w["enabled"], bool) for w in s["words"])
    r = api("name.reset", confirm=True)
    assert set(r) == set(s) and r["name"] == "kushim"
    ts = _ts("lib/rufname.ts") + _ts("components/NameSetting.tsx")
    for field in ("r.name", "r.default", "r.hint", "r.words", "r.add", "r.remove", "r.keep", "r.warn", "w.phrase", "w.enabled"):
        assert field in ts, field
    assert '"short"' in ts and "short" in json.dumps(api("name.check", name="Max"))


def test_constants_match_between_backend_and_app():
    ts = _ts("lib/rufname.ts")
    assert f'DEFAULT_NAME = "{rufname.DEFAULT}"' in ts
    assert f'DEFAULT_HINT = "{rufname.hint(WakeConfig())}"' in ts
    assert f"NAME_MIN = {rufname.MIN_LEN};" in ts and f"NAME_MAX = {rufname.MAX_LEN};" in ts


def test_voice_state_rufname_field_matches_what_the_app_reads(tmp_path):
    from kushim.api.voice_api import register_voice
    token = new_token()
    core = ApiCore(token)
    register_voice(core, tmp_path)
    ask = lambda: json.loads(core.handle(json.dumps({"token": token, "type": "voice.state"})))
    assert ask()["rufname"] == "" and ask()["active"] is False                # ohne Dienst: leer (App wertet es dann nicht)
    statefile.StatePublisher(tmp_path, rufname_loaded="Nova").phase("idle", 0.1)
    r = ask()
    assert r["active"] is True and r["rufname"] == "Nova"
    assert "r.rufname" in _ts("App.tsx") and "voice.active ? voice.rufname" in _ts("App.tsx")
    statefile.StatePublisher(tmp_path, rufname_loaded="kushim").phase("idle", 0.1)
    assert ask()["rufname"] == "kushim"


# --- 5. Anrede ist nie Notaus, Abbruch oder Abschalten; doctor und setup zeigen den Namen nur an -----------------------------

@pytest.mark.parametrize("name", ["Nova", "Max", "Iris", "Jarvis", "Ada", "Alexa", "Otto"])
def test_addressing_by_name_never_kills_cancels_or_shuts_down(talk_env, name):
    from kushim.tasks import is_cancel_phrase
    assert talk_env.api("name.set", name=name, confirm=True)["ok"]
    p = talk_env.run().pipeline
    low = name.lower()
    for text in (f"hey {name}", name, f"Hallo {name}!", f"hi {low}", f"{name}, wie spät ist es?", f"Danke {name}."):
        assert p._kill_text(text) is None and not p._is_shutdown(text), text
        assert not is_cancel_phrase(strip_wake_words(text, p.wake_names) or "x"), text
    assert p._kill_text(f"{name} stopp") is not None and p._is_shutdown(f"beende {name}")


def _cli_output(monkeypatch, capsys, tmp_path, content, cmd):
    cfgfile = tmp_path / "config.toml"
    cfgfile.write_text(content, encoding="utf-8")
    monkeypatch.setenv("KUSHIM_CONFIG", str(cfgfile))
    import kushim.doctor as doctor
    from kushim.setup import status as setup_status
    ok = SimpleNamespace(ok=True, name="Test", hint="")
    monkeypatch.setattr(doctor, "run_checks", lambda root, vault: [ok])
    monkeypatch.setattr(doctor, "claude_checks", lambda *a: [])
    monkeypatch.setattr(setup_status, "compute", lambda *a, **k: [])
    monkeypatch.setattr(setup_status, "restricted_notes", lambda steps: [])
    monkeypatch.setattr(setup_status, "first_start", lambda steps: False)
    rc = cli._main([cmd])
    return rc, capsys.readouterr().out


@pytest.mark.parametrize("content,doctor_line,setup_line", [
    ("", "[ok]    Rufname: kushim", "Rufname: kushim (Standard)"),
    ('[assistent]\nname = "NOVA"\n', "[ok]    Rufname: Nova", "Rufname: Nova"),
    ('[assistent]\nname = "Notaus"\n', "[Hinweis] Rufname ungültig, es gilt kushim",
     "Rufname: kushim (Standard)  [Hinweis] Rufname ungültig, es gilt kushim"),
])
def test_doctor_and_setup_show_the_name_without_changing_the_result(monkeypatch, capsys, tmp_path, content, doctor_line,
                                                                     setup_line):
    rc, out = _cli_output(monkeypatch, capsys, tmp_path, content, "doctor")
    assert rc == 0 and doctor_line in out.splitlines()                # ein ungültiger Name macht doctor nicht rot
    rc, out = _cli_output(monkeypatch, capsys, tmp_path, content, "setup")
    assert rc == 0 and setup_line in out.splitlines()
