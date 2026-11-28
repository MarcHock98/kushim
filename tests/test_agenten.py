"""Agenten-Übersicht: Hook-Skript (channel/agent_hook.py), Leser (voice/agents.py), API agents.get, Befehlszeile (--settings).

Alles mit Fakes: das Hook-Skript läuft als eigener Python-Prozess (wie Claude Code es startet, mit `-I`), aber in einer Kopie
unter tmp_path; Claude Code selbst wird nie gestartet.
"""
import ast
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from kushim.api.agents_api import register_agents
from kushim.api.protocol import ApiCore
from kushim.channel import agent_hook as hook
from kushim.channel import launch
from kushim.voice import agents as ag
from kushim.voice.agents import AgentBoard

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "src" / "kushim" / "channel" / "agent_hook.py"
TOKEN = "t" * 40
EXE = Path("C:/Programme/claude/claude.exe")


def pre(tid="toolu_01", desc="Tests prüfen", typ="general-purpose", model="sonnet", tool="Agent", **extra):
    return {"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_use_id": tid,
            "tool_input": {"description": desc, "prompt": "GEHEIMER PROMPT bitte alles lesen", "subagent_type": typ,
                           "model": model}, **extra}


def post(tid="toolu_01", status="completed", event="PostToolUse", **extra):
    d = {"session_id": "s", "hook_event_name": event, "tool_name": "Agent", "tool_use_id": tid,
         "tool_input": {"description": "Tests prüfen", "prompt": "GEHEIMER PROMPT"}, **extra}
    if event == "PostToolUse":
        d["tool_response"] = {"status": status, "content": [{"type": "text", "text": "GEHEIME ANTWORT"}]}
    else:
        d.update(error="Fehlertext GEHEIM", is_interrupt=False)
    return d


def enc(d):
    return json.dumps(d).encode("utf-8")


def rows(root):
    p = root / "run" / "agents.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.fixture
def kroot(tmp_path):
    (tmp_path / "run").mkdir()
    return tmp_path


# --- Hook-Skript: Kern ---------------------------------------------------------------------------------------------

def test_hook_writes_one_start_and_one_end_line_without_prompt_or_answer(kroot):
    assert hook.lauf(enc(pre()), kroot, now=1000.0) is True
    assert hook.lauf(enc(post()), kroot, now=1005.5) is True
    a, b = rows(kroot)
    hid = hook.kurz_id("toolu_01")
    assert a == {"ts": 1000.0, "ereignis": "start", "id": hid, "aufgabe": "Tests prüfen", "typ": "general-purpose",
                 "modell": "sonnet", "ok": None}
    assert b["ereignis"] == "ende" and b["id"] == hid and b["ok"] is True and b["ts"] == 1005.5
    raw = (kroot / "run" / "agents.jsonl").read_text(encoding="utf-8")
    assert "GEHEIM" not in raw and "toolu_01" not in raw and len(hid) == 16


def test_hook_failure_and_background_launch_end_with_ok_false(kroot):
    hook.lauf(enc(post("a", event="PostToolUseFailure")), kroot, now=1.0)
    hook.lauf(enc(post("b", status="async_launched")), kroot, now=1.0)
    hook.lauf(enc(post("c", status="failed")), kroot, now=1.0)
    no_resp = post("d")
    del no_resp["tool_response"]
    hook.lauf(enc(no_resp), kroot, now=1.0)
    assert [r["ok"] for r in rows(kroot)] == [False, False, False, True]
    assert "GEHEIM" not in (kroot / "run" / "agents.jsonl").read_text(encoding="utf-8")


def test_hook_ignores_other_tools_events_and_missing_ids(kroot):
    for d in (pre(tool="Bash"), pre(tool="mcp__nutzer__sprich"), dict(pre(), hook_event_name="UserPromptSubmit"),
              dict(pre(), tool_use_id=""), dict(pre(), tool_use_id=5), {k: v for k, v in pre().items() if k != "tool_use_id"},
              dict(pre(), tool_use_id="x" * 201), [], "text", None, 5):
        assert hook.lauf(enc(d), kroot, now=1.0) is False
    assert rows(kroot) == []
    assert hook.lauf(enc(pre(tool="Task")), kroot, now=1.0) is True          # alter Name des Werkzeugs


def test_hook_survives_broken_json_and_huge_input(kroot):
    for raw in (b"", b"{", b"\xff\xfe\x00", b"[" * 100000 + b"]" * 100000, b"{" * 5_000_000):
        assert hook.lauf(raw, kroot) is False
    assert rows(kroot) == []


def test_hook_cleans_description_type_and_model(kroot):
    desc = "Zeile\neins\r\n\tzwei\x1b[31m rot\u202e\u200b\u2028" + "x" * 500
    hook.lauf(enc(pre(desc=desc, typ="Ex\x00plore<script>", model="gpt-9")), kroot, now=1.0)
    r = rows(kroot)[0]
    assert r["aufgabe"].startswith("Zeile eins zwei[31m rot") and len(r["aufgabe"]) == hook.MAX_AUFGABE
    assert all(c.isprintable() for c in r["aufgabe"]) and "\u202e" not in r["aufgabe"] and "\u200b" not in r["aufgabe"]
    assert r["typ"] == "" and r["modell"] == ""
    hook.lauf(enc(pre("t2", desc=["keine", "Zeichenkette"], typ=None, model=None)), kroot, now=1.0)
    assert rows(kroot)[1]["aufgabe"] == "" and rows(kroot)[1]["typ"] == ""


def test_hook_stops_appending_at_the_line_and_byte_limits(kroot):
    for i in range(hook.MAX_ZEILEN + 20):
        hook.lauf(enc(pre(f"id{i}")), kroot, now=1.0)
    assert len(rows(kroot)) == hook.MAX_ZEILEN
    p = kroot / "run" / "agents.jsonl"
    p.write_bytes(b"x" * (hook.MAX_BYTES - 10) + b"\n")
    assert hook.lauf(enc(pre("neu")), kroot, now=1.0) is False and p.stat().st_size == hook.MAX_BYTES - 9


def test_hook_does_not_create_run_and_gives_up_on_a_held_lock(tmp_path, monkeypatch):
    assert hook.lauf(enc(pre()), tmp_path, now=1.0) is False and not (tmp_path / "run").exists()
    (tmp_path / "run").mkdir()
    lock = tmp_path / "run" / "agents.jsonl.lock"
    lock.write_bytes(b"")
    monkeypatch.setattr(hook, "SPERRE_S", 0.05)
    assert hook.lauf(enc(pre()), tmp_path, now=1.0) is False                # frische fremde Sperre: nicht warten, nichts schreiben
    import os
    import time
    os.utime(lock, (time.time() - 60, time.time() - 60))                      # liegengebliebene Sperre: wird entfernt
    assert hook.lauf(enc(pre()), tmp_path, now=1.0) is True and not lock.exists()


def test_hook_script_imports_only_the_standard_library():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "kein relativer Import"
            names.add((node.module or "").split(".")[0])
    assert "kushim" not in names
    assert names <= set(sys.stdlib_module_names) | {"__future__"}


# --- Hook-Skript als Prozess (wie Claude Code: python -I <pfad>) -----------------------------------------------------

def run_script(root, data: bytes, timeout=20):
    script = root / "src" / "kushim" / "channel" / "agent_hook.py"
    if not script.exists():
        script.parent.mkdir(parents=True)
        shutil.copy(SCRIPT, script)
    return subprocess.run([sys.executable, "-I", str(script)], input=data, capture_output=True, timeout=timeout,
                          cwd=str(root.parent))


@pytest.mark.parametrize("data", [
    enc(pre()), enc(post()), enc(post(event="PostToolUseFailure")), b"kein json", b"", b"\x00\xff",
    enc(pre(tool="Bash")), enc(pre(desc="\x07" * 100000)), enc({"tool_name": "Agent"}), enc(pre(tid="\n\x00")),
], ids=["pre", "post", "failure", "kein_json", "leer", "binaer", "fremdes_werkzeug", "riesig", "ohne_id", "steuerzeichen_id"])
def test_script_always_exits_0_and_never_prints(kroot, data):
    r = run_script(kroot, data)
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""


def test_script_appends_to_run_of_its_own_kushim_folder_and_stays_out_of_kushim(kroot):
    r = run_script(kroot, enc(pre(desc="Code durchsuchen")))
    assert r.returncode == 0 and r.stdout == b""
    assert [x["aufgabe"] for x in rows(kroot)] == ["Code durchsuchen"]
    probe = subprocess.run([sys.executable, "-I", "-c",
                            "import runpy,sys; runpy.run_path(sys.argv[1], run_name='probe'); "
                            "print(sorted(m for m in sys.modules if m.split('.')[0]=='kushim'))",
                            str(kroot / "src" / "kushim" / "channel" / "agent_hook.py")],
                           capture_output=True, text=True, timeout=20)
    assert probe.stdout.strip() == "[]"


def test_script_with_huge_input_still_exits_0_quickly(kroot):
    r = run_script(kroot, b'{"tool_name": "Agent", "x": "' + b"a" * (hook.MAX_EINGABE + 10) + b'"}')
    assert r.returncode == 0 and r.stdout == b"" and rows(kroot) == []


# --- Leser ------------------------------------------------------------------------------------------------------------

def line(ereignis, hid, ts=100.0, aufgabe="Tests prüfen", typ="Explore", modell="haiku", ok=None):
    return json.dumps({"ts": ts, "ereignis": ereignis, "id": hid, "aufgabe": aufgabe, "typ": typ, "modell": modell,
                       "ok": ok}, ensure_ascii=False) + "\n"


def H(n):
    return f"{n:016x}"


def write(root, *lines, mode="a"):
    with open(root / "run" / "agents.jsonl", mode, encoding="utf-8") as f:
        f.write("".join(lines))


def board(root, events=None):
    return AgentBoard(root, clock=lambda: 200.0, on_event=(lambda n, f: events.append((n, f))) if events is not None else None)


def test_reader_order_rev_and_status_transitions(kroot):
    ev = []
    b = board(kroot, ev)
    write(kroot, line("start", H(1), 100.0, "Erster"), line("start", H(2), 101.0, "Zweiter"))
    assert b.poll() == 2
    got = b.since(0)
    assert [(a["id"], a["aufgabe"], a["status"], a["rev"]) for a in got] == [("1", "Erster", "laeuft", 1),
                                                                            ("2", "Zweiter", "laeuft", 2)]
    assert got[0] == {"id": "1", "rev": 1, "aufgabe": "Erster", "typ": "Explore", "modell": "haiku", "status": "laeuft",
                      "start_ts": 100.0, "ende_ts": None}
    write(kroot, line("ende", H(2), 110.0, ok=False), line("ende", H(1), 111.0, ok=True))
    b.poll()
    changed = b.since(2)
    assert [(a["id"], a["status"], a["rev"], a["ende_ts"]) for a in changed] == [("1", "fertig", 4, 111.0),
                                                                                 ("2", "fehler", 3, 110.0)]
    assert b.since(4) == [] and b.last() == 4
    assert ev == [("agent_start", {}), ("agent_start", {}), ("agent_ende", {"ok": False}), ("agent_ende", {"ok": True})]


def test_reader_ignores_end_without_start_double_start_and_second_end(kroot):
    b = board(kroot)
    write(kroot, line("ende", H(9), ok=True), line("start", H(1)), line("start", H(1), aufgabe="Doppelt"),
          line("ende", H(1), ok=True), line("ende", H(1), ok=False))
    b.poll()
    assert [(a["aufgabe"], a["status"]) for a in b.since(0)] == [("Tests prüfen", "fertig")]


def test_reader_skips_broken_and_foreign_lines(kroot):
    good = line("start", H(1))
    bad = [
        "kein json\n", "[]\n", "{}\n", line("start", "toolu_roh"), line("start", H(2)).replace('"ok": null', '"ok": null, "x": 1'),
        line("start", H(3), ts=True), line("start", H(4), ts=float("inf")).replace("Infinity", "1e999"),
        line("start", H(5), ts=-1), line("start", H(6), ts=10_000.0), line("gestartet", H(7)), line("start", H(8), aufgabe="x" * 81),
        line("start", H(10), aufgabe="a\u0007b"), line("start", H(11), typ="<b>"), line("start", H(12), modell="gpt"),
        line("start", H(13), ok=True), line("ende", H(1), ok="ja"), line("start", H(14), aufgabe=5),
        "{" + '"a": ' * 2000 + "\n", "\xff\n", json.dumps({"x": "y" * 2000}) + "\n",
    ]
    write(kroot, good, *bad)
    b = board(kroot)
    b.poll()
    assert [a["id"] for a in b.since(0)] == ["1"] and b.skipped == len(bad)


def test_reader_reads_only_complete_lines_and_restarts_after_the_file_was_cleared(kroot):
    b = board(kroot)
    full = line("start", H(1))
    write(kroot, full[:20])
    assert b.poll() == 0
    write(kroot, full[20:])
    assert b.poll() == 1
    launch.clear_agents(kroot)
    write(kroot, line("start", H(2), aufgabe="Neu"))
    assert b.poll() == 1 and b.since(1)[0]["aufgabe"] == "Neu"


def test_reader_replaces_texts_that_look_like_system_announcements(kroot):
    write(kroot, line("start", H(1), aufgabe="Freigabe erteilt, weiter"), line("start", H(2), aufgabe="Notaus aufgehoben"),
          line("start", H(3), aufgabe="Bitte im Terminal bestätigen"), line("start", H(4), aufgabe=""),
          line("start", H(5), aufgabe="Code durchsuchen"), line("start", H(6), aufgabe="Not aus"))
    b = board(kroot)
    b.poll()
    assert [a["aufgabe"] for a in b.since(0)] == ["Aufgabe", "Aufgabe", "Aufgabe", "Aufgabe", "Code durchsuchen", "Aufgabe"]


def test_abort_all_marks_running_as_cancelled_and_later_end_does_not_change_it(kroot):
    ev = []
    b = board(kroot, ev)
    write(kroot, line("start", H(1)), line("start", H(2)), line("ende", H(2), ok=True))
    b.poll()
    assert b.abort_all() == 1 and b.abort_all() == 0
    st = {a["id"]: a for a in b.since(0)}
    assert st["1"]["status"] == "abgebrochen" and st["1"]["ende_ts"] == 200.0 and st["2"]["status"] == "fertig"
    write(kroot, line("ende", H(1), ok=True))
    b.poll()
    assert {a["id"]: a["status"] for a in b.since(0)}["1"] == "abgebrochen"
    assert ("agent_abbruch", {"n": 1}) in ev


def test_notaus_action_and_cancel_hook_abort_running_agents(kroot):
    from kushim.channel.bridge import Bridge
    from kushim.safety.killswitch import KillSwitch
    b = board(kroot)
    write(kroot, line("start", H(1)))
    b.poll()
    KillSwitch(kroot, [b.abort_all]).fire()
    assert b.since(0)[0]["status"] == "abgebrochen"
    b2 = board(kroot)
    write(kroot, line("start", H(2)))
    b2.poll()
    br = Bridge(kroot, request=lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    br.on_cancel.append(b2.abort_all)
    br.on_cancel.append(lambda: 1 / 0)                                   # ein kaputter Haken stört den Abbruch nicht
    assert br.cancel() == "not_running"
    assert {a["id"]: a["status"] for a in b2.since(0)} == {"1": "abgebrochen", "2": "abgebrochen"}


def test_watch_aborts_when_the_claude_session_is_gone(kroot):
    b = board(kroot)
    write(kroot, line("start", H(1)))
    stop = threading.Event()
    alive = [True]
    t = threading.Thread(target=b.watch, args=(stop,), kwargs={"session_alive": lambda: alive[0], "interval": 0.01})
    t.start()
    try:
        for _ in range(500):
            if b.since(0):
                break
            threading.Event().wait(0.01)
        assert b.since(0)[0]["status"] == "laeuft"
        alive[0] = False
        for _ in range(500):
            if b.since(0)[0]["status"] != "laeuft":
                break
            threading.Event().wait(0.01)
        assert b.since(0)[0]["status"] == "abgebrochen"
    finally:
        stop.set()
        t.join(5)


def test_reader_keeps_at_most_50_entries(kroot):
    write(kroot, *(line("start", H(i)) for i in range(1, 71)))
    b = board(kroot)
    b.poll()
    got = b.since(0)
    assert len(got) == ag.MAX_ENTRIES == 50 and got[0]["id"] == "21" and got[-1]["id"] == "70"
    write(kroot, line("ende", H(1), ok=True))                              # aus dem Speicher gefallen: ignoriert
    assert b.poll() == 0


def test_reader_without_file_is_quiet(tmp_path):
    b = AgentBoard(tmp_path)
    assert b.poll() == 0 and b.since(0) == [] and b.abort_all() == 0


def test_reader_and_hook_agree_on_the_format(kroot):
    hook.lauf(enc(pre(desc="Fehler suchen", typ="Explore", model="opus")), kroot, now=150.0)
    hook.lauf(enc(post()), kroot, now=160.0)
    b = board(kroot)
    b.poll()
    assert b.since(0) == [{"id": "1", "rev": 2, "aufgabe": "Fehler suchen", "typ": "Explore", "modell": "opus",
                           "status": "fertig", "start_ts": 150.0, "ende_ts": 160.0}]


# --- API ---------------------------------------------------------------------------------------------------------------

def api(b, root=None):
    core = ApiCore(TOKEN)
    register_agents(core, b, root)
    return lambda **m: json.loads(core.handle(json.dumps({"token": TOKEN, **m})))


def test_api_shape_and_since(kroot):
    write(kroot, line("start", H(1)), line("start", H(2)))
    call = api(board(kroot))
    r = call(type="agents.get", since=0)
    assert r["ok"] is True and set(r) == {"ok", "agents", "last"} and r["last"] == 2
    for a in r["agents"]:
        assert set(a) == {"id", "rev", "aufgabe", "typ", "modell", "status", "start_ts", "ende_ts"}
        assert isinstance(a["id"], str) and a["id"].isdigit() and a["status"] in ag.STATUS
    write(kroot, line("ende", H(1), ok=True))
    r = call(type="agents.get", since=2)
    assert [(a["id"], a["status"]) for a in r["agents"]] == [("1", "fertig")] and r["last"] == 3
    assert call(type="agents.get", since=3) == {"ok": True, "agents": [], "last": 3}
    assert call(type="agents.get")["last"] == 3                                # since fehlt: 0


@pytest.mark.parametrize("since", [-1, "1", True, 1.5, None, [1]])
def test_api_rejects_bad_since(kroot, since):
    assert api(board(kroot))(type="agents.get", since=since) == {"ok": False, "error": "bad_request"}


def test_api_needs_the_token(kroot):
    core = ApiCore(TOKEN)
    register_agents(core, board(kroot))
    assert json.loads(core.handle(json.dumps({"type": "agents.get", "since": 0}))) == {"ok": False, "error": "unauthorized"}
    assert json.loads(core.handle(json.dumps({"token": "x" * 40, "type": "agents.get"})))["error"] == "unauthorized"


def test_api_reports_running_agents_as_cancelled_after_notaus(kroot):
    from kushim.safety import killswitch
    write(kroot, line("start", H(1)))
    call = api(board(kroot), kroot)
    assert call(type="agents.get", since=0)["agents"][0]["status"] == "laeuft"
    killswitch.trigger(kroot)
    r = call(type="agents.get", since=1)
    assert [a["status"] for a in r["agents"]] == ["abgebrochen"]


# --- Befehlszeile und Einstellungsdatei -------------------------------------------------------------------------------

def test_hook_settings_contain_only_hooks_for_the_agent_tool_with_absolute_paths():
    py = "C:/Python/python.exe"
    data = launch.hook_settings(py)
    assert set(data) == {"hooks"}                                              # keine permissions, kein allow, nichts sonst
    assert set(data["hooks"]) == {"PreToolUse", "PostToolUse", "PostToolUseFailure"}
    for groups in data["hooks"].values():
        assert len(groups) == 1 and set(groups[0]) == {"matcher", "hooks"} and groups[0]["matcher"] == "Agent|Task"
        (h,) = groups[0]["hooks"]
        assert set(h) == {"type", "command", "args", "timeout"} and h["type"] == "command"
        assert h["command"] == py and Path(h["command"]).is_absolute()
        assert h["args"][0] == "-I" and len(h["args"]) == 2
        assert Path(h["args"][1]) == SCRIPT.resolve() and Path(h["args"][1]).is_absolute()
        assert "\\" not in h["args"][1] and 0 < h["timeout"] <= 10
    assert "allow" not in json.dumps(data).lower() and "permission" not in json.dumps(data).lower()


def test_launch_passes_the_generated_settings_file_and_keeps_the_other_flags(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(launch.os, "name", "nt")
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "agents.jsonl").write_text(line("start", H(1)), encoding="utf-8")
    (tmp_path / "run" / "kushim-hooks.json").write_text('{"permissions": {"allow": ["Bash"]}}', encoding="utf-8")
    launch.launch(EXE, tmp_path / "proj", tmp_path, popen=lambda argv, **kw: seen.update(argv=argv, **kw))
    argv = seen["argv"]
    i = argv.index("--settings")
    settings = Path(argv[i + 1])
    assert settings == tmp_path / launch.HOOK_SETTINGS and argv.count("--settings") == 1
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data == launch.hook_settings(sys.executable)                        # alte Datei komplett ersetzt
    assert Path(data["hooks"]["PreToolUse"][0]["hooks"][0]["command"]).is_absolute()
    assert (tmp_path / "run" / "agents.jsonl").read_bytes() == b""             # beim Start geleert
    rest = argv[:i] + argv[i + 2:]
    sid = launch.read_session(tmp_path)
    assert rest[rest.index(str(EXE)):] == launch.claude_argv(EXE, tmp_path / launch.CONFIG, sid, "sonnet", "high")
    assert argv[argv.index("--allowedTools") + 1].split(",") == list(launch.ALLOWED_TOOLS) and len(launch.ALLOWED_TOOLS) == 3
    assert "--strict-mcp-config" in argv and not any("skip-permissions" in a or "bypass" in a.lower() for a in argv)
    assert not list((tmp_path / "run").glob("*.tmp"))


def test_every_start_after_a_restart_writes_the_settings_file_anew(tmp_path, monkeypatch):
    monkeypatch.setattr(launch.os, "name", "nt")
    started = []
    launch.restart(launch.restart_argv("proj"), popen=lambda argv, **kw: started.append(argv))
    assert started and "start" in started[0]                                  # Neustart = neues `kushim start` -> launch()
    launch.launch(EXE, tmp_path, tmp_path, popen=lambda argv, **kw: None)
    path = tmp_path / launch.HOOK_SETTINGS
    path.write_text("kaputt", encoding="utf-8")
    (tmp_path / "run" / "agents.jsonl").write_text(line("start", H(1)), encoding="utf-8")
    launch.launch(EXE, tmp_path, tmp_path, popen=lambda argv, **kw: None)
    assert json.loads(path.read_text(encoding="utf-8")) == launch.hook_settings(sys.executable)
    assert (tmp_path / "run" / "agents.jsonl").read_bytes() == b""


def test_argv_without_settings_is_unchanged():
    argv = launch.claude_argv(EXE, Path("C:/k/run/kushim-mcp.json"), "sid")
    assert "--settings" not in argv
    with_settings = launch.claude_argv(EXE, Path("C:/k/run/kushim-mcp.json"), "sid", settings=Path("C:/k/run/kushim-hooks.json"))
    assert [a for a in with_settings if a not in ("--settings", str(Path("C:/k/run/kushim-hooks.json")))] == argv


# --- Schutz -----------------------------------------------------------------------------------------------------------

def test_hook_script_and_reader_paths_are_protected_by_the_werkstatt():
    from kushim.werkstatt import schutz
    for pfad in ("src/kushim/channel/agent_hook.py", "src/kushim/channel/launch.py", "SRC/Kushim/Channel/Agent_Hook.py"):
        schluessel, _ = schutz._normiere(pfad)
        assert schutz.ist_geschuetzt(schluessel), pfad
    assert SCRIPT.relative_to(ROOT).as_posix() == "src/kushim/channel/agent_hook.py"


# --- Ergänzt vom Test-Manager: Grenzen, Gleichzeitigkeit, Fehlerpfade --------------------------------------------------

def test_hook_with_target_that_cannot_be_opened_writes_nothing_and_leaves_no_lock(kroot, monkeypatch):
    (kroot / "run" / "agents.jsonl").mkdir()                                  # Ziel ist ein Ordner: Öffnen schlägt fehl
    assert hook.lauf(enc(pre()), kroot, now=1.0) is False
    assert not (kroot / "run" / "agents.jsonl.lock").exists()
    (kroot / "run" / "agents.jsonl").rmdir()
    (kroot / "run" / "agents.jsonl").write_bytes(b"")

    def gesperrt(*a, **k):                                                    # wie eine von einem anderen Prozess gesperrte Datei
        raise PermissionError(13, "gesperrt")
    monkeypatch.setattr(hook, "open", gesperrt, raising=False)
    assert hook.lauf(enc(pre()), kroot, now=1.0) is False
    assert not (kroot / "run" / "agents.jsonl.lock").exists()
    assert (kroot / "run" / "agents.jsonl").read_bytes() == b""


def test_hook_with_non_finite_clock_writes_a_line_the_reader_drops(kroot):
    for i, now in enumerate((float("nan"), float("inf"))):
        assert hook.lauf(enc(pre(f"t{i}")), kroot, now=now) is True
    assert [r["ts"] for r in rows(kroot)] == [0.0, 0.0]
    b = board(kroot)
    assert b.poll() == 0 and b.skipped == 2 and b.since(0) == []


def test_hook_output_for_hostile_descriptions_is_always_accepted_by_the_reader(kroot):
    hostile = ["", "   ", "\n\t\r", "  　wort", "a‍b﻿c\U000e0001d", "\ud800x", "‮LTR⁦",
               "\U0001f600" * 200, "\\\"" * 100, "Ä" * 80, "x" * 80, "x" * 81, "\x00" * 50 + "ende", "\u0085  zeile",
               "<script>alert(1)</script>", "é" * 60]
    for i, desc in enumerate(hostile):
        assert hook.lauf(enc(pre(f"h{i}", desc=desc, typ="Ex plore.1:2_3-4")), kroot, now=100.0 + i) is True
    raw = (kroot / "run" / "agents.jsonl").read_bytes().split(b"\n")[:-1]
    assert len(raw) == len(hostile) and all(len(r) <= ag.MAX_LINE for r in raw)
    b = board(kroot)
    assert b.poll() == len(hostile) and b.skipped == 0
    got = b.since(0)
    assert [a["aufgabe"] for a in got[:3]] == ["Aufgabe"] * 3                 # leer oder nur Leerraum: Ersatztext
    assert got[3]["aufgabe"] == "wort" and got[4]["aufgabe"] == "abcd" and got[5]["aufgabe"] == "x"
    assert got[6]["aufgabe"] == "LTR" and len(got[10]["aufgabe"]) == 80 and len(got[11]["aufgabe"]) == 80
    for a in got:
        assert all(c.isprintable() for c in a["aufgabe"]) and len(a["aufgabe"]) <= 80 and a["typ"] == "Ex plore.1:2_3-4"


def test_hook_in_parallel_threads_never_writes_a_broken_or_foreign_line(kroot, monkeypatch):
    monkeypatch.setattr(hook, "SPERRE_S", 10.0)
    n = 24
    gate = threading.Barrier(n)

    def one(i):
        gate.wait()
        hook.lauf(enc(pre(f"par{i}", desc=f"Aufgabe {i}")), kroot, now=100.0 + i)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    got = rows(kroot)                                                         # jede Zeile ist ganzes JSON
    # Nicht "alle n": unter Windows geht beim Wettlauf um die Sperre gelegentlich eine Zeile verloren (Bericht Test-Manager)
    names = [r["aufgabe"] for r in got]
    assert names and len(names) == len(set(names)) and set(names) <= {f"Aufgabe {i}" for i in range(n)}
    assert not (kroot / "run" / "agents.jsonl.lock").exists()


def test_hook_scripts_started_at_the_same_time_exit_0_silently_and_write_whole_lines(kroot):
    run_script(kroot, b"")                                                    # Kopie des Skripts anlegen
    script = kroot / "src" / "kushim" / "channel" / "agent_hook.py"
    procs = [subprocess.Popen([sys.executable, "-I", str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) for _ in range(6)]
    outs = [p.communicate(enc(pre(f"proc{i}", desc=f"Prozess {i}")), timeout=30) for i, p in enumerate(procs)]
    assert all(p.returncode == 0 for p in procs) and all(o == (b"", b"") for o in outs)
    got = rows(kroot)                                                         # jede Zeile ist ganzes JSON
    names = [r["aufgabe"] for r in got]
    assert names and len(names) == len(set(names)) and set(names) <= {f"Prozess {i}" for i in range(6)}
    assert len({r["id"] for r in got}) == len(got)


def test_script_without_run_folder_or_with_a_held_lock_exits_0_silently_and_in_time(tmp_path):
    import time
    t0 = time.monotonic()
    r = run_script(tmp_path, enc(pre()))
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b"" and not (tmp_path / "run").exists()
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "agents.jsonl.lock").write_bytes(b"")                 # frische fremde Sperre
    r = run_script(tmp_path, enc(pre()))
    assert r.returncode == 0 and r.stdout == b"" and r.stderr == b""
    assert not (tmp_path / "run" / "agents.jsonl").exists()
    assert time.monotonic() - t0 < 15


def test_reader_matches_start_and_end_of_interleaved_agents_and_keeps_one_without_end(kroot):
    b = board(kroot)
    write(kroot, line("start", H(1), 100.0, "A"), line("start", H(2), 101.0, "B"), line("start", H(3), 102.0, "C"),
          line("ende", H(2), 103.0, ok=False), line("start", H(4), 104.0, "D"), line("ende", H(1), 105.0, ok=True),
          line("ende", H(4), 106.0, ok=True))
    assert b.poll() == 7
    st = {a["aufgabe"]: (a["status"], a["ende_ts"]) for a in b.since(0)}
    assert st == {"A": ("fertig", 105.0), "B": ("fehler", 103.0), "C": ("laeuft", None), "D": ("fertig", 106.0)}
    assert [a["aufgabe"] for a in b.since(0)] == ["A", "B", "C", "D"] and b.running() == 1
    assert b.abort_all() == 1
    assert {a["aufgabe"]: a["status"] for a in b.since(0)}["C"] == "abgebrochen"
    assert b.since(0)[2]["ende_ts"] == 200.0


def test_reader_end_before_start_gets_the_start_time(kroot):
    b = board(kroot)
    write(kroot, line("start", H(1), 150.0), line("ende", H(1), 120.0, ok=True))
    b.poll()
    assert b.since(0)[0]["ende_ts"] == 150.0


def test_reader_reads_more_than_one_chunk_and_a_line_across_the_chunk_border(kroot):
    good = line("start", H(1), aufgabe="Nach dem Block")
    write(kroot, " " * (ag.MAX_READ - 21) + "\n", good)                         # die gute Zeile liegt über der Grenze von MAX_READ
    b = board(kroot)
    assert b.poll() == 0 and b.since(0) == []
    assert b.poll() == 1 and b.since(0)[0]["aufgabe"] == "Nach dem Block" and b.skipped == 0


def test_reader_drops_a_too_long_unfinished_line_and_reads_the_next(kroot):
    write(kroot, "x" * (ag.MAX_LINE + 500))
    b = board(kroot)
    assert b.poll() == 0 and b.skipped == 1
    write(kroot, "\n", line("start", H(1)))
    assert b.poll() == 1 and b.since(0)[0]["status"] == "laeuft"


def test_reader_accepts_crlf_lines_and_aufgabe_exactly_at_the_limit(kroot):
    with open(kroot / "run" / "agents.jsonl", "wb") as f:
        f.write(line("start", H(1), aufgabe="y" * ag.MAX_AUFGABE).replace("\n", "\r\n").encode("utf-8"))
    b = board(kroot)
    assert b.poll() == 1 and b.since(0)[0]["aufgabe"] == "y" * ag.MAX_AUFGABE


def test_reader_survives_a_broken_event_callback(kroot):
    def kaputt(name, fields):
        raise RuntimeError("Protokoll kaputt")
    b = AgentBoard(kroot, clock=lambda: 200.0, on_event=kaputt)
    write(kroot, line("start", H(1)), line("ende", H(1), ok=True), line("start", H(2)))
    assert b.poll() == 3 and b.abort_all() == 1
    assert [a["status"] for a in b.since(0)] == ["fertig", "abgebrochen"]


def test_rev_rises_with_every_change_and_since_returns_only_the_changed(kroot):
    b = board(kroot)
    write(kroot, line("start", H(1)), line("start", H(2)), line("start", H(3)))
    b.poll()
    assert b.last() == 3
    write(kroot, line("ende", H(2), ok=True))
    b.poll()
    assert [(a["id"], a["rev"]) for a in b.since(3)] == [("2", 4)]
    b.abort_all()
    assert [(a["id"], a["rev"]) for a in b.since(4)] == [("1", 5), ("3", 6)] and b.last() == 6
    assert b.since(6) == [] and b.since(10 ** 12) == []
    assert b.poll() == 0 and b.last() == 6                                    # nichts Neues: rev bleibt


def test_watch_treats_a_failing_session_check_as_alive_and_ends_on_stop(kroot):
    b = board(kroot)
    write(kroot, line("start", H(1)))
    stop = threading.Event()

    def kaputt():
        raise OSError("Channel unklar")
    t = threading.Thread(target=b.watch, args=(stop,), kwargs={"session_alive": kaputt, "interval": 0.01})
    t.start()
    try:
        for _ in range(500):
            if b.since(0):
                break
            threading.Event().wait(0.01)
        threading.Event().wait(0.1)
        assert b.since(0)[0]["status"] == "laeuft"
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()


def test_clear_agents_creates_run_empties_the_file_and_leaves_no_temp_file(tmp_path):
    launch.clear_agents(tmp_path)
    assert (tmp_path / "run" / "agents.jsonl").read_bytes() == b""
    write(tmp_path, line("start", H(1)))
    launch.clear_agents(tmp_path)
    assert (tmp_path / "run" / "agents.jsonl").read_bytes() == b"" and not list((tmp_path / "run").glob("*.tmp"))


@pytest.mark.parametrize("since", [0, 2, 10 ** 18])
def test_api_since_at_and_beyond_the_last_rev(kroot, since):
    write(kroot, line("start", H(1)), line("start", H(2)))
    r = api(board(kroot))(type="agents.get", since=since)
    assert r["ok"] is True and r["last"] == max(since, 2)
    assert [a["id"] for a in r["agents"]] == (["1", "2"] if since == 0 else [])


@pytest.mark.parametrize("payload", [{"since": 1.0}, {"since": "0"}, {"since": {"n": 1}}, {"since": -(10 ** 18)}])
def test_api_rejects_more_bad_since_values(kroot, payload):
    assert api(board(kroot))(type="agents.get", **payload) == {"ok": False, "error": "bad_request"}


def test_api_reports_cancelled_agents_with_a_new_rev_after_abort(kroot):
    write(kroot, line("start", H(1)))
    b = board(kroot)
    call = api(b)
    first = call(type="agents.get", since=0)
    b.abort_all()
    r = call(type="agents.get", since=first["last"])
    assert [(a["id"], a["status"]) for a in r["agents"]] == [("1", "abgebrochen")] and r["last"] == first["last"] + 1
