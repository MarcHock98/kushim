"""Statische Regeln für die Oberfläche (ui/): kein Netz außer ws://127.0.0.1, keine Rechte, keine Geheimnisse im Speicher."""
import json
import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "ui"
SRC = [p for p in (UI / "src").rglob("*") if p.suffix in {".ts", ".tsx"} and ".test." not in p.name]


def test_no_network_apis_except_the_local_websocket_client():
    bad = re.compile(r"\b(fetch|XMLHttpRequest|EventSource|sendBeacon|innerHTML|dangerouslySetInnerHTML|localStorage|sessionStorage|indexedDB)\b")
    hits = [f"{p.name}: {m.group(0)}" for p in SRC for m in bad.finditer(p.read_text(encoding="utf-8"))]
    assert not hits, hits


def test_only_loopback_websocket_urls_in_source():
    urls = {u for p in SRC for u in re.findall(r"(?:wss?|https?)://[^\s\"'`)]+", p.read_text(encoding="utf-8"))}
    assert all(u.startswith("ws://127.0.0.1") for u in urls), urls


def test_csp_allows_only_self_and_loopback_websocket():
    conf = json.loads((UI / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    csp = conf["app"]["security"]["csp"]
    assert "default-src 'self'" in csp and "connect-src ws://127.0.0.1:*" in csp
    assert "http://" not in csp.replace("http://ipc.localhost", "") and "https:" not in csp and "*" not in csp.replace(":*", "")
    html = (UI / "index.html").read_text(encoding="utf-8")
    assert "default-src 'self'" in html and not re.search(r"(src|href)=[\"']https?://", html)


def test_tauri_capabilities_are_minimal():
    cap = json.loads((UI / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8"))
    assert cap["permissions"] == ["core:default"]


def test_rust_part_has_no_network_or_process_code():
    rs = (UI / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
    assert not re.search(r"std::net|std::process|Command::new|reqwest|hyper|tokio::net|fs::write|remove_file", rs)
    toml = (UI / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    assert not re.search(r"reqwest|hyper|tauri-plugin", toml)


RUST_COMMANDS = ["api_info", "set_compact", "set_always_on_top", "grow_for_approval", "attention", "set_fullscreen", "is_fullscreen"]
WINDOW_QUERIES = ["is_fullscreen"]                    # nur lesen (ja/nein), über windowQuery


def test_rust_commands_are_a_fixed_list_and_never_take_focus():
    """E2 (docs/ui-e2e3-plan.md, Abschnitt 3): genau diese Befehle, nur das eigene Fenster, nie Fokus holen, nichts Neues öffnen.
    Vollbild (Plan des Nutzers, freigegeben 2026-11-28): nur `set_fullscreen` am eigenen Fenster, nie exklusiv (Bildschirmmodus),
    beim Start nur bei genau dem Argument `--fullscreen`."""
    rs = (UI / "src-tauri" / "src" / "main.rs").read_text(encoding="utf-8")
    handler = re.findall(r"generate_handler!\[([^\]]*)\]", rs)
    assert len(handler) == 1 and [c.strip() for c in handler[0].split(",") if c.strip()] == RUST_COMMANDS, handler
    assert sorted(re.findall(r"#\[tauri::command\]\s*fn (\w+)", rs)) == sorted(RUST_COMMANDS)
    assert not re.search(r"set_focus|unminimize|UserAttentionType::Critical|WebviewWindowBuilder|WindowBuilder|\.show\(\)|set_simple_fullscreen|Exclusive|set_fullscreen_on_monitor|set_ignore_cursor_events|eval\(", rs)
    code = rs.split("#[cfg(test)]")[0]
    assert re.findall(r"std::env::args\(\)", code) == ["std::env::args()"]            # Argumente nur an einer Stelle gelesen
    assert re.findall(r'"-[^"]*"', code) == ['"--fullscreen"']                        # und nur dieses eine


def test_ui_calls_only_the_known_rust_commands_and_never_focuses_the_window():
    calls = {m for p in SRC for m in re.findall(r"\binvoke(?:<[^>]*>)?\(\s*[\"'](\w+)[\"']", p.read_text(encoding="utf-8"))}
    calls |= {m for p in SRC for m in re.findall(r"\bwindow(?:Command|Query)\(\s*[\"'](\w+)[\"']", p.read_text(encoding="utf-8"))}
    assert calls and calls <= set(RUST_COMMANDS), calls
    wrapper = (UI / "src" / "lib" / "windowCmd.ts").read_text(encoding="utf-8")
    union = re.search(r"export type WindowCommand = ([^;]+);", wrapper)
    assert union and sorted(re.findall(r'"(\w+)"', union.group(1))) == sorted(set(RUST_COMMANDS[1:]) - set(WINDOW_QUERIES)), union
    queries = re.search(r"export type WindowQuery = ([^;]+);", wrapper)
    assert queries and re.findall(r'"(\w+)"', queries.group(1)) == WINDOW_QUERIES, queries
    hits = [p.name for p in SRC if re.search(r"\bwindow\.focus\(|getCurrentWindow|getCurrentWebviewWindow|setFocus", p.read_text(encoding="utf-8"))]
    assert not hits, hits


def test_invoke_only_in_the_window_wrapper_and_the_api_info_loader():
    """Tauri-Aufrufe nur an zwei Stellen: `windowCmd.ts` (Fensterbefehle, nacheinander) und der Loader in `App.tsx` (`api_info`).
    Kein direkter Griff auf `__TAURI_INTERNALS__` (nur die Abfrage, ob es Tauri gibt) und kein globales `__TAURI__`."""
    users = sorted(p.name for p in SRC if re.search(r"\binvoke\b", p.read_text(encoding="utf-8")))
    assert users == ["App.tsx", "windowCmd.ts"], users
    app = (UI / "src" / "App.tsx").read_text(encoding="utf-8")
    assert re.findall(r"\binvoke(?:<[^>]*>)?\(\s*[\"'](\w+)[\"']", app) == ["api_info"]
    assert not re.search(r"\binvoke(?:<[^>]*>)?\(\s*[^\"'\s]", app)                  # in App.tsx nie ein berechneter Befehlsname
    for p in SRC:
        text = p.read_text(encoding="utf-8")
        uses = len(re.findall(r"__TAURI_INTERNALS__", text))
        checks = len(re.findall(r"[\"']__TAURI_INTERNALS__[\"'] in window\b", text))
        assert uses == checks, p.name                                                  # nur „gibt es Tauri?“, nie .invoke o. Ä.
        assert uses == 0 or p.name in {"App.tsx", "windowCmd.ts"}, p.name
        assert "__TAURI__" not in text, p.name


# --- Responsives Verhalten: Regeln im Stylesheet (Vitest liefert CSS leer, deshalb hier) -----------------------------

CSS = (UI / "src" / "styles" / "app.css").read_text(encoding="utf-8")


def test_css_has_the_three_layout_steps_and_the_two_column_show_mode():
    assert re.search(r'@media \(max-width: 799px\)[\s\S]*?grid-template-areas: "head" "view" "rail"', CSS)       # Leiste unten
    assert re.search(r"@media \(min-width: 1100px\)[\s\S]*?--rail-w: 200px", CSS)                              # Beschriftung neben dem Symbol
    assert re.search(r'@media \(min-width: 1000px\)[\s\S]*?\.stage\[data-mode="zeige"\] \{ grid-template-columns:', CSS)  # Zeige-Modus: Kern | Inhalt
    assert re.search(r"@media \(max-width: 599px\)", CSS)                                                       # schmale Telefone


def test_css_cards_and_lists_wrap_by_themselves_and_nothing_has_a_fixed_width():
    assert re.search(r"\.dash \{[^}]*repeat\(auto-fit, minmax\(min\(100%, 340px\), 1fr\)\)", CSS)
    assert re.search(r"\.security \{[^}]*repeat\(auto-fit, minmax\(min\(100%, 360px\), 1fr\)\)", CSS)
    assert re.search(r"\.facts \{[^}]*repeat\(auto-fill, minmax\(min\(100%, 340px\), 1fr\)\)", CSS)
    assert not re.search(r"width: min\(100%, (480|640)px\)", CSS)


def test_css_touch_targets_hidden_elements_and_box_sizing():
    assert re.search(r"button \{[^}]*min-height: var\(--hit\)", CSS)
    assert "[hidden] { display: none !important; }" in CSS
    assert "*, *::before, *::after { box-sizing: border-box; }" in CSS


def test_css_uses_only_tokens_for_colors():
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", CSS)
    for f in (UI / "src").rglob("*.tsx"):
        if ".test." not in f.name:
            assert not re.search(r'["\']#[0-9a-fA-F]{3,8}["\']', f.read_text(encoding="utf-8").replace('|| "#888"', "")), f.name


def test_css_approval_bar_stays_in_view_and_scrolls_inside():
    assert re.search(r"\.approval \{[^}]*position: sticky[^}]*overflow: auto", CSS)


def test_no_emoji_in_the_ui_source():
    emoji = re.compile("[\U0001F300-\U0001FAFF☀-➿⇧]")
    bad = [f.name for f in (UI / "src").rglob("*.tsx") if ".test." not in f.name and emoji.search(f.read_text(encoding="utf-8"))]
    assert not bad, bad

def test_katex_is_only_used_in_one_place_and_never_trusts_the_formula():
    users = [p.name for p in SRC if "katex" in p.read_text(encoding="utf-8")]
    assert users == ["Tex.tsx"], users                     # Formeln laufen nur über die eine Komponente
    src = (UI / "src" / "components" / "stage" / "Tex.tsx").read_text(encoding="utf-8")
    calls = [l for l in src.splitlines() if "katex.render(" in l]
    assert calls and all("trust: false" in l for l in calls), calls
    assert "trust: true" not in src and "renderToString" not in src   # kein HTML-Text, keine Links aus Formeln


def test_no_code_from_strings_no_workers_no_webassembly():
    """P5 (docs/ui-p5-plan.md, Abschnitte 2 und 9): Claude schickt nur Modellnamen und Zahlen, nie Code. Darum gibt es in der
    Oberfläche keinen Weg, Text auszuführen, keinen Worker und kein WebAssembly."""
    bad = re.compile(r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\bWebAssembly\b|\bnew\s+(?:Shared)?Worker\b|\bimportScripts\b")
    hits = [f"{p.name}: {m.group(0)}" for p in SRC for m in bad.finditer(p.read_text(encoding="utf-8"))]
    assert not hits, hits


def test_no_worker_import_through_a_bundler_suffix():
    """Auch über das Bündelwerkzeug darf kein Worker entstehen: kein `?worker`, `?sharedworker` oder `?worker&inline` im Import."""
    suffix = re.compile(r"[\"'`][^\"'`\n]*\?[\w&=-]*\b(?:shared)?worker\b", re.IGNORECASE)
    for sample in ('import W from "./w.ts?worker"', "import W from './w.ts?sharedworker'", 'import W from "./w.ts?worker&inline"', 'import W from "./w.ts?url&worker"'):
        assert suffix.search(sample), sample                      # die Regel selbst erkennt die Formen
    for sample in ('const a = x?.worker', 'const a = "worker"', 'import W from "./worker.ts"'):
        assert not suffix.search(sample), sample
    hits = [f"{p.name}: {m.group(0)}" for p in SRC for m in suffix.finditer(p.read_text(encoding="utf-8"))]
    assert not hits, hits


def test_shader_material_only_in_the_core():
    users = sorted(p.name for p in SRC if "ShaderMaterial" in p.read_text(encoding="utf-8"))
    assert users == ["Core3D.tsx"], users                 # keine Shader aus Ansichten, nur der feste Kern


def test_physics_has_no_unseeded_randomness():
    src = (UI / "src" / "lib" / "physics.ts").read_text(encoding="utf-8")
    assert "Math.random" not in src                       # Zufall nur mit Startwert (gleiche Eingabe, gleiche Simulation)
    chem = UI / "src" / "lib" / "chem.ts"                 # P5b, sobald es die Datei gibt
    assert not chem.exists() or "Math.random" not in chem.read_text(encoding="utf-8")


def test_csp_never_allows_eval_wasm_blob_or_workers():
    conf = json.loads((UI / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    html = (UI / "index.html").read_text(encoding="utf-8")
    meta = re.search(r'http-equiv="Content-Security-Policy"\s+content="([^"]*)"', html)
    assert meta, "CSP-Meta fehlt in index.html"
    for csp in (conf["app"]["security"]["csp"], meta.group(1)):
        for word in ("unsafe-eval", "wasm-unsafe-eval", "blob:", "worker-src"):
            assert word not in csp, (word, csp)


def test_the_view_card_does_not_share_a_class_with_the_main_area():
    card = (UI / "src" / "components" / "stage" / "ViewCard.tsx").read_text(encoding="utf-8")
    assert "className={`view-card view-${view.art}`}" in card and "className={`view " not in card
    assert ".view-card {" in CSS and CSS.count(chr(10) + ".view {") == 1     # .view gehört nur dem Hauptbereich (Scrollen)


# --- P7 Stufe 1: eigene Simulationen (sim_eigen) -------------------------------------------------------------------------

FORMEL = UI / "src" / "lib" / "formel.ts"
EIGEN_SIM = UI / "src" / "lib" / "eigenSim.ts"
# Ein Fall je Opcode einer Stapelmaschine: Operationen, einstellige Operation und Funktionsnamen der festen Liste.
OPCODE_FALL = re.compile(
    r"\bcase\s+[\"'](?:\+|-|\*|/|\^|<|<=|>|>=|==|!=|neg|sin|cos|tan|asin|acos|atan|sinh|cosh|tanh|exp|log|log10|sqrt|abs|sign|floor|ceil"
    r"|atan2|min|max|hypot|mod|clamp|wenn)[\"']\s*:")


def test_only_formel_ts_executes_opcodes():
    """P7 (Plan Stufe 1): Formeln kommen als RPN vom Backend und laufen nur über die Stapelmaschine in `formel.ts`. Keine andere
    Datei verteilt Opcodes auf Rechenschritte (kein zweiter Interpreter), und nur `formel.ts` legt den Stapel an."""
    assert FORMEL.exists() and EIGEN_SIM.exists()
    for sample in ('case "neg": return', "case '+': x", 'case "wenn" :'):
        assert OPCODE_FALL.search(sample), sample                    # die Regel selbst erkennt die Formen
    for sample in ('case "laeuft":', 'case "pendel":', 'case "koerper":'):
        assert not OPCODE_FALL.search(sample), sample
    users = sorted(p.name for p in SRC if OPCODE_FALL.search(p.read_text(encoding="utf-8")))
    assert users == ["formel.ts"], users
    src = FORMEL.read_text(encoding="utf-8")
    assert "export function pruefeRpn(" in src and "export function kompiliere(" in src
    assert "GEPRUEFT.has(" in src                                      # übersetzt wird nur, was die Prüfung angenommen hat
    defs = sorted(p.name for p in SRC if re.search(r"\bfunction\s+(?:pruefeRpn|kompiliere)\b", p.read_text(encoding="utf-8")))
    assert defs == ["formel.ts"], defs


def test_formel_and_eigen_sim_have_no_text_parser():
    """Die Oberfläche liest nie Formeltext: in `formel.ts` (und im Rechenkern `eigenSim.ts`) kein Zerleger, keine Zeichen-für-Zeichen-
    Auswertung, keine regulären Ausdrücke über Text; eigenSim.ts nimmt Formeln nur über `formel.ts`."""
    bad = re.compile(
        r"\bnew\s+RegExp\b|\bRegExp\s*\(|\.(?:match|matchAll|split|charAt|search|exec|test)\s*\(|[Tt]oken|[Pp]ars(?:e|er|ing)|[Ll]exer|\bscanner\b"
        r"|(?:^|[=(,:!&|?;{}\[]\s*)/(?![/*])(?:\\.|[^/\n\\])+/[dgimsuy]*")
    for sample in ("const r = /a+b/g;", "x.split(',')", "tokenize(s)", "parseFormel(t)", 'new RegExp("x")', "s.charAt(0)"):
        assert bad.search(sample), sample
    for sample in ("const q = a / b / c;", "st[sp - 1] / b", "// Kommentar mit / Strich"):
        assert not bad.search(sample), sample
    src = FORMEL.read_text(encoding="utf-8")
    code = "\n".join(l.split("//", 1)[0] for l in src.splitlines())
    assert not bad.search(code), bad.search(code)
    assert not re.search(r"[Tt]oken|[Pp]arser|[Ll]exer", src)            # auch nicht in Kommentaren
    sim = EIGEN_SIM.read_text(encoding="utf-8")
    sim_code = "\n".join(l.split("//", 1)[0] for l in sim.splitlines())
    hits = [m.group(0) for m in bad.finditer(sim_code)]
    assert not hits, hits
    assert re.search(r'from "\./formel"', sim)


EIGEN_VIEW = UI / "src" / "components" / "stage" / "EigenSimulation.tsx"


def test_eigen_simulation_view_never_parses_formula_text():
    """Die Ansicht `EigenSimulation.tsx` zeichnet nur: keine Zerlegung von Text, keine eigene Ausführung von RPN (nur über eigenSim.ts),
    Gleichungen nur als TeX über Tex.tsx. Abzeichen und Hinweis setzt die Oberfläche selbst."""
    assert EIGEN_VIEW.exists()
    src = EIGEN_VIEW.read_text(encoding="utf-8")
    code = "\n".join(l.split("//", 1)[0] for l in src.splitlines())
    bad = re.compile(r"\bnew\s+RegExp\b|\bRegExp\s*\(|\.(?:match|matchAll|split|exec|test|search|charAt)\s*\(|[Tt]oken|[Pp]arser|[Ll]exer"
                     r"|\b(?:pruefeRpn|kompiliere|uebersetze)\b")
    hits = [m.group(0) for m in bad.finditer(code)]
    assert not hits, hits
    assert not re.search(r"""from ["'][./]*lib/formel["']""", src)          # rechnet nur über eigenSim.ts
    assert re.search(r"""from ["']\.\./\.\./lib/eigenSim["']""", src)
    assert "<Tex " in src and "katex" not in src                             # TeX nur über die eine Komponente
    assert "EIGEN_HINWEIS" in src and '"Eigene Simulation · ungeprüft"' in src


def test_eigen_sim_has_no_unseeded_randomness_and_no_code_from_strings():
    for p in (FORMEL, EIGEN_SIM):
        src = p.read_text(encoding="utf-8")
        assert "Math.random" not in src, p.name                        # Zufall nur über mulberry32(startwert)
        assert not re.search(r"\beval\s*\(|\bFunction\s*\(|\bnew\s+Function\b|\bWorker\b|\bimport\s*\(", src), p.name
