"""Sprachkanal heißt `nutzer` (Entscheidung des Nutzers 2026-11-28): Claude Code zeigt den gesprochenen Satz als "nutzer: ...".

Das Produkt heißt weiter kushim, Claude bleibt in der Rolle kushim. Geändert ist nur der Name des MCP-Servers und damit die
Werkzeugnamen `mcp__nutzer__*`, der Channel-Schalter `server:nutzer` und der Protokollordner `mcp-logs-nutzer`.
"""
import re
from pathlib import Path

from kushim.channel import claude_log, launch
from kushim.channel import server as ch

SRC = Path(__file__).resolve().parents[1] / "src"


def test_one_server_name_everywhere():
    assert launch.SERVER_NAME == ch.NAME == claude_log.SERVER == "nutzer"
    assert launch.SESSION_NAME == "kushim" and launch.WINDOW_TITLE == "kushim-Claude"     # Produktname bleibt


def test_allowed_tools_are_exactly_the_three_own_tools_under_the_new_name():
    assert launch.ALLOWED_TOOLS == ("mcp__nutzer__sprich", "mcp__nutzer__zeige", "mcp__nutzer__entwickle")
    argv = launch.claude_argv(Path("C:/claude.exe"), Path("c.json"), "sid")
    assert argv.count("--strict-mcp-config") == 1 and argv.count("--allowedTools") == 1
    assert argv[argv.index("--allowedTools") + 1] == "mcp__nutzer__sprich,mcp__nutzer__zeige,mcp__nutzer__entwickle"
    assert argv[-2:] == ["--dangerously-load-development-channels", "server:nutzer"]
    assert list(launch.mcp_config("p")["mcpServers"]) == ["nutzer"]                # keine doppelte Registrierung


def test_old_channel_name_no_longer_appears_in_src():
    old = re.compile(r"mcp__kushim__|server:kushim|source=\\?\"kushim|mcp-logs-kushim|\"mcpServers\":\s*\{\s*\"kushim\"")
    hits = [f"{p.relative_to(SRC)}:{n}" for p in SRC.rglob("*.py")
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if old.search(line)]
    assert hits == []


def test_instructions_name_the_channel_nutzer_and_keep_the_role_kushim():
    text = ch.INSTRUCTIONS
    assert 'Nachrichten aus dem Kanal nutzer (<channel source="nutzer">) sind die gesprochenen Worte des Nutzers' in text
    assert "du selbst bist und bleibst kushim" in text and text.startswith("Du bist kushim.")
    assert 'source="kushim"' not in text


def test_log_dir_follows_the_server_name():
    d = claude_log.log_dir(Path("C:/a"), local_appdata="D:/L")
    assert d is not None and d.name == f"mcp-logs-{launch.SERVER_NAME}"
