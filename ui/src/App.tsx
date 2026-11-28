import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { PermissionBar, type PermissionRequest } from "./components/PermissionBar";
import { AuftragCard, parseAuftrag, startFehlerText, type Auftrag, type LaufApi, type StartInfo } from "./components/AuftragCard";   // P7 Stufe 2: Entwicklungsauftrag
import { Core3D } from "./components/Core3D";
import { FolderPanel } from "./components/FolderPanel";
import { Dashboard, type DashData } from "./components/Dashboard";
import { MemoryPanel } from "./components/MemoryPanel";
import { MIRO_AN_TEXT, parseMiro, SecurityPanel, type Overview } from "./components/SecurityPanel";
import { MicTuning } from "./components/MicTuning";
import { parseSystem, type SysData } from "./components/SystemPanel";
import { ViewCard, ViewTabs } from "./components/stage/ViewCard";
import { ART_LABEL, hasSystem, parseItem, type View as StageView } from "./lib/stage";
import { mergeEntries, parseEntry, Transcript, youText, type Entry } from "./components/Transcript";
import { YouLine } from "./components/YouLine";
import { AgentLines, AgentsPanel, useAgents } from "./components/Agents";   // Agenten-Übersicht (agents.get, nur lesen)
import { IconFullscreen, IconFullscreenExit, IconHome, IconMemory, IconOverview, IconShield } from "./components/Icons";
import { HaltedBanner, KillButton } from "./components/KillButton";
import { ApiClient, type Credentials } from "./lib/api";
import { isAvatarState, resolveState, STATE_VIEW, stateLabel, type AvatarState } from "./lib/avatarState";
import { cleanName, RufnameContext, useRufnameState } from "./lib/rufname";   // Rufname (name.get, voice.state.rufname)
import { NameBox } from "./components/NameSetting";
import { MockSocket } from "./lib/mock";
import { SetupHost } from "./components/SetupWizard";      // E3: Setup-Assistent
import { avatarSize, coreSmall, useBoxSize } from "./lib/useBoxSize";
import { CompactBar, UsageLine, useUsage } from "./components/CompactBar";   // E2: kleines Fenster und Verbrauch
import { inTauri, windowCommand, windowQuery } from "./lib/windowCmd";
import { parseTts, VoiceChip, type TtsState } from "./components/VoiceChip";

const WHY: Record<string, string> = {
  offline: "kein laufender Dienst gefunden (run/api.json fehlt oder ist nicht lesbar)",
  bad_file: "run/api.json ist beschädigt",
  "ws-connect": "Verbindung zum Dienst auf 127.0.0.1 fehlgeschlagen (Dienst beendet oder Verbindung gesperrt)",
  "no-credentials": "keine Zugangsdaten (nur in der App oder mit ?mock)",
};

type View = "home" | "dashboard" | "security" | "memory";

const POLL_MS = 2000;
const VOICE_POLL_MS = 200;
const SYSTEM_POLL_MS = 3000;
const STAGE_POLL_MS = 1000;

/** Welche Ansicht die Bühne gerade zeigt (id). Im reinen Gespräch keine: dann steht nur der Kern groß in der Mitte.
 *  Was gezeigt wird, entscheidet Claude Code über das Werkzeug `zeige` (stage.get), nie die Oberfläche selbst. */
type Shown = string | null;

/** Bühnenwechsel mit Animation (View Transitions in WebView2/Chromium); ohne Unterstützung oder bei weniger Bewegung sofort.
 *  Startet ein neuer Wechsel, bevor der vorige fertig ist, überspringt der Browser den vorigen (AbortError „Transition was
 *  skipped“, im verdeckten Fenster InvalidStateError). Dann scheitern `ready` und je nach Fall `finished`: gewollt, darum still
 *  abgefangen, damit kein unbehandelter Fehler in der Konsole landet. Der Wechsel selbst (flushSync) läuft trotzdem.
 *  Wirft der Wechsel selbst, scheitern alle drei mit demselben Fehler: der bleibt sichtbar, einmal (über `updateCallbackDone`). */
export function staged(change: () => void): void {
  type Transition = { ready?: Promise<unknown>; finished?: Promise<unknown>; updateCallbackDone?: Promise<unknown> };
  const doc = document as Document & { startViewTransition?: (cb: () => void) => Transition | undefined };
  const calm = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (doc.startViewTransition && !calm) {
    const t = doc.startViewTransition(() => flushSync(change));
    const quiet = (p: Promise<unknown> | undefined, onlySkip: boolean) => {
      if (!p || typeof p.then !== "function") return;
      p.then(undefined, (e: unknown) => { if (onlySkip && !skipped(e)) throw e; });
    };
    quiet(t?.ready, false);
    quiet(t?.finished, false);
    quiet(t?.updateCallbackDone, true);
  }
  else change();
}
const skipped = (e: unknown) => e instanceof DOMException && (e.name === "AbortError" || e.name === "InvalidStateError");

export type Loader = () => Promise<{ client: ApiClient }>;

/** Echte Zugangsdaten kommen vom Tauri-Rustteil (liest run/api.json). Ohne Tauri: nur mit ?mock das gefälschte Backend. */
export async function defaultLoader(): Promise<{ client: ApiClient }> {
  const inTauri = "__TAURI_INTERNALS__" in window;
  if (!inTauri) {
    if (!new URLSearchParams(location.search).has("mock")) throw new Error("no-credentials");
    const demo = new URLSearchParams(location.search).has("demo");
    return { client: new ApiClient({ port: 1, token: "t".repeat(43) }, (u) => { const m = new MockSocket(u); if (demo) m.demo(); return m; }) };
  }
  const { invoke } = await import("@tauri-apps/api/core");
  const creds = await invoke<Credentials>("api_info");
  return { client: new ApiClient(creds) };
}

const isRequest = (x: unknown): x is PermissionRequest => {       // Antwort des Backends prüfen, nicht blind vertrauen
  const r = x as Record<string, unknown> | null;
  return !!r && typeof r.request_id === "string" && typeof r.digest === "string" && typeof r.tool_name === "string"
    && typeof r.description === "string" && typeof r.input_preview === "string" && typeof r.summary === "string";
};

/** `start` aus `werkstatt.decide`: nur {gestartet: true} oder {gestartet: false, fehler: Code}; sonst null (älteres Backend). */
function parseStart(x: unknown): StartInfo | null {
  const r = x as Record<string, unknown> | null;
  if (!r || typeof r !== "object" || typeof r.gestartet !== "boolean") return null;
  if (r.gestartet) return { gestartet: true };
  return { gestartet: false, fehler: typeof r.fehler === "string" && /^[a-z_]{1,32}$/.test(r.fehler) ? r.fehler : "intern" };
}

export function App({ load = defaultLoader }: { load?: Loader }) {
  const [connected, setConnected] = useState(false);
  const [kill, setKill] = useState<boolean | null>(null);
  const [voice, setVoice] = useState<{ active: boolean; state?: AvatarState; level: number; tts: TtsState | null; rufname?: string | null }>({ active: false, level: 0, tts: null });
  const [pending, setPending] = useState<PermissionRequest[]>([]);
  const [auftraege, setAuftraege] = useState<Auftrag[]>([]);          // Vorschläge von Claude (entwickle), nur per Klick entscheiden
  const [hiddenDone, setHiddenDone] = useState<string[]>([]);         // ausgeblendete angenommene (nur Anzeige)
  const [starts, setStarts] = useState<Record<string, StartInfo>>({});  // Ergebnis des Werkstatt-Starts je angenommenem Auftrag
  const [auftragTry, setAuftragTry] = useState(0);                    // nach einem Fehler: Karte neu aufbauen (Sperre läuft neu)
  const deciding = useRef(new Set<string>());
  const [toast, setToast] = useState("");
  const [why, setWhy] = useState("");
  const [view, setView] = useState<View>("home");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [dash, setDash] = useState<DashData | null>(null);
  const [dashNo, setDashNo] = useState(false);
  const [sys, setSys] = useState<SysData | null>(null);
  const [sysNo, setSysNo] = useState(false);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [shown, setShown] = useState<Shown>(null);           // Bühne: null = Dialog (nur Kern), sonst Zeige-Modus
  const [views, setViews] = useState<StageView[]>([]);        // von Claude gezeigt (älteste zuerst, höchstens 20)
  const stageSeq = useRef(0);
  const lastRev = useRef(0);                                  // höchste Änderungsnummer (rev) aus transcript.get
  const [rated, setRated] = useState<Record<number, 1 | -1>>({});
  const lastSpoken = useMemo(() => [...entries].reverse().find((e) => youText(e) !== "") ?? null, [entries]);   // für die Zeile „Du:“
  const client = useRef<ApiClient | null>(null);
  const viewRef = useRef<HTMLElement | null>(null);
  const box = useBoxSize(viewRef);

  // ----- E2: kleines Fenster (docs/ui-e2e3-plan.md, Abschnitt 3). Ändert nur Größe und Lage des eigenen Fensters; im Browser nur die Klasse.
  // Das große Layout bleibt im kleinen Fenster ganz eingehängt (nur versteckt): kein Zustand geht verloren (Lösch-Fristen,
  // Suchtext, Entwürfe, Bühne). Nur sein Kern (Core3D) wird abgebaut, damit es nie zwei WebGL-Kerne gibt.
  const [compact, setCompact] = useState(false);
  const [onTop, setOnTop] = useState(false);
  const compactRef = useRef(false);
  const onTopRef = useRef(false);
  const kleinRef = useRef<HTMLButtonElement | null>(null);
  const bigScroll = useRef(0);
  // Vollbild (nur in der App, nur im großen Fenster). Aus dem Vollbild ins kleine Fenster verlässt der Rustteil das Vollbild
  // selbst (Plan in set_compact) und stellt es beim Zurück auf groß wieder her; die Oberfläche merkt sich dasselbe.
  const [canFull] = useState(inTauri);
  const [full, setFull] = useState(false);
  const fullRef = useRef(false);
  const fullBeforeSmall = useRef(false);
  const fullTouched = useRef(false);                    // schon umgeschaltet: eine spätere Antwort von is_fullscreen zählt nicht
  const showFull = useCallback((on: boolean) => { fullRef.current = on; setFull(on); }, []);
  const toggleFull = useCallback(() => {
    if (compactRef.current || !inTauri()) return;
    const on = !fullRef.current;
    fullTouched.current = true;
    showFull(on);
    void windowCommand("set_fullscreen", { on }).then((ok) => { if (!ok && fullRef.current === on && !compactRef.current) showFull(!on); });
  }, [showFull]);
  const toggleCompact = useCallback(() => {
    const on = !compactRef.current;
    if (on) bigScroll.current = viewRef.current?.scrollTop ?? 0;     // versteckt verliert der Bereich die Scrollposition
    fullTouched.current = true;
    if (on) { fullBeforeSmall.current = fullRef.current; showFull(false); }
    else { showFull(fullBeforeSmall.current); fullBeforeSmall.current = false; }
    compactRef.current = on;
    onTopRef.current = on;                              // klein: immer im Vordergrund an (abschaltbar), groß: aus
    setCompact(on);
    setOnTop(on);
    void windowCommand("set_compact", { on });
  }, [showFull]);
  const toggleOnTop = useCallback(() => {
    const on = !onTopRef.current;
    onTopRef.current = on;
    setOnTop(on);
    void windowCommand("set_always_on_top", { on });
  }, []);
  useEffect(() => {                                     // Strg+Umschalt+M: nur mit Fokus im Fenster, nur genau diese Kombination
    const onKey = (e: KeyboardEvent) => {
      if (!e.ctrlKey || !e.shiftKey || e.altKey || e.metaKey || e.repeat || e.key.toLowerCase() !== "m" || !document.hasFocus()) return;
      e.preventDefault();
      toggleCompact();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleCompact]);
  useEffect(() => {                                     // F11: Vollbild an/aus; nur ohne Strg/Alt/Meta, nur in der App, nicht im kleinen Fenster
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "F11" || e.ctrlKey || e.altKey || e.metaKey || compactRef.current || !inTauri()) return;
      e.preventDefault();
      if (!e.repeat) toggleFull();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleFull]);
  useEffect(() => {                                     // Start (auch nach F5 im kleinen Fenster): Rustteil auf groß, wie die Oberfläche
    void windowCommand("set_compact", { on: false });
    let stop = false;
    void windowQuery("is_fullscreen").then((on) => {    // mit --fullscreen gestartet oder im Vollbild neu geladen
      if (!stop && on !== null && !fullTouched.current && !compactRef.current) showFull(on);
    });
    return () => { stop = true; };
  }, [showFull]);
  const wasCompact = useRef(false);
  useLayoutEffect(() => {                               // zurück im großen Fenster: dieselbe Scrollposition, bevor gezeichnet wird
    if (!compact && wasCompact.current && viewRef.current) viewRef.current.scrollTop = bigScroll.current;
  }, [compact]);
  useEffect(() => {                                     // und Tastaturfokus auf „Klein“ (nach den Effekten der Kinder)
    if (wasCompact.current && !compact) kleinRef.current?.focus();
    wasCompact.current = compact;
  }, [compact]);
  // ----- Ende E2 (Zustand)

  const refresh = useCallback(async () => {
    const c = client.current;
    if (!c) return;
    const r = await c.call("safety.status");
    if (r.ok) { setConnected(true); setKill(r.kill === true); }
    else if (r.error === "offline" || r.error === "timeout") setConnected(false);
  }, []);

  const connect = useCallback(async () => {
    try {
      client.current?.close();
      const { client: c } = await load();
      c.onDisconnect = () => setConnected(false);
      await c.connect();
      client.current = c;
      await refresh();
    } catch (e) {
      setConnected(false);
      const msg = e instanceof Error ? e.message : typeof e === "string" ? e : "unbekannt";
      setWhy(/^[a-z_-]{1,30}$/.test(msg) ? msg : "unbekannt");     // nur kurze feste Codes, nie Text oder Pfade
    }
  }, [load, refresh]);

  useEffect(() => { void connect(); return () => client.current?.close(); }, [connect]);
  useEffect(() => {
    const id = setInterval(() => { if (connected) void refresh(); }, POLL_MS);
    return () => clearInterval(id);
  }, [connected, refresh]);

  useEffect(() => {                                     // Zustand und Pegel der Sprach-Pipeline (nur Zahlen und Namen)
    if (!connected) { setVoice({ active: false, level: 0, tts: null }); return; }
    let busy = false;
    const id = setInterval(async () => {
      if (busy || document.hidden) return;              // verdeckt: nicht abfragen
      busy = true;
      const r = await client.current?.call("voice.state");
      busy = false;
      if (r?.ok && r.active === true && isAvatarState(r.state)) {
        const level = typeof r.level === "number" ? Math.min(1, Math.max(0, r.level)) : 0;
        setVoice({ active: true, state: r.state, level, tts: parseTts(r.tts),        // tts fehlt (älterer Dienst): kein Stimm-Chip
          rufname: cleanName(r.rufname) });                                          // Name, den der Sprachdienst geladen hat (fehlt: null)
      } else if (r?.ok) setVoice({ active: false, level: 0, tts: null });
    }, VOICE_POLL_MS);
    return () => clearInterval(id);
  }, [connected]);

  useEffect(() => {                                     // offene Freigaben von Claude Code abfragen (nur anzeigen, nie selbst entscheiden)
    if (!connected) { setPending([]); return; }
    let stop = false;
    const get = async () => {
      const r = await client.current?.call("approvals.get");
      if (stop || !r?.ok) return;
      const p = (Array.isArray(r.pending) ? r.pending : []).filter(isRequest);
      setPending((old) => (old.length === p.length && old.every((o, i) => o.digest === p[i].digest) ? old : p));
    };
    void get();
    const id = setInterval(get, 1000);
    return () => { stop = true; clearInterval(id); };
  }, [connected]);

  useEffect(() => {                                     // P7 Stufe 2: Vorschläge für Entwicklungsaufträge (nur anzeigen; entschieden wird per Klick)
    if (!connected) { setAuftraege([]); return; }
    let stop = false;
    const get = async () => {
      const r = await client.current?.call("werkstatt.get");
      if (stop || !r?.ok) return;
      const list = (Array.isArray(r.auftraege) ? r.auftraege : []).map(parseAuftrag).filter((x): x is Auftrag => x !== null);
      setAuftraege((old) => (old.length === list.length && old.every((o, i) => o.id === list[i].id && o.hash === list[i].hash
        && o.status === list[i].status) ? old : list));
    };
    void get();
    const id = setInterval(get, 1000);
    return () => { stop = true; clearInterval(id); };
  }, [connected]);

  useEffect(() => {                                     // Verlauf: nur geänderte Einträge (seit rev), nicht bei verdecktem Fenster
    if (!connected) return;
    let stop = false, busy = false;
    const pull = async () => {
      if (busy || document.hidden) return;
      busy = true;
      const r = await client.current?.call("transcript.get", { since: lastRev.current });
      busy = false;
      if (stop || !r?.ok || !Array.isArray(r.entries) || r.entries.length === 0) return;
      const fresh = r.entries.map(parseEntry).filter((e) => e !== null);
      const last = typeof r.last === "number" && Number.isSafeInteger(r.last) ? r.last : 0;
      lastRev.current = Math.max(lastRev.current, last, ...fresh.map((e) => e.rev));
      if (fresh.length === 0) return;
      setEntries((old) => mergeEntries(old, fresh));     // nach id: ein neuer Stand ersetzt die Zeile, nichts doppelt
    };
    void pull();
    const id = setInterval(pull, 1000);
    return () => { stop = true; clearInterval(id); };
  }, [connected]);

  useEffect(() => {                                     // Sicherheitsstatus: selten abfragen
    if (!connected) { setOverview(null); return; }
    let stop = false;
    const pull = async () => {
      if (document.hidden) return;
      const r = await client.current?.call("safety.overview");
      if (!stop && r?.ok && typeof r.kill === "boolean") setOverview(r as unknown as Overview);
    };
    void pull();
    const id = setInterval(pull, view === "security" ? 3000 : 10000);
    return () => { stop = true; clearInterval(id); };
  }, [connected, view]);

  useEffect(() => {                                     // Übersicht nur abfragen, solange sie offen ist
    if (!connected || compact || view !== "dashboard") return;
    let stop = false;
    const pull = async () => {
      if (document.hidden) return;
      const r = await client.current?.call("dashboard.get");
      if (!stop && r?.ok && Array.isArray(r.timers)) setDash(r as unknown as DashData);
      else if (!stop && r && !r.ok && r.error === "unknown_type") setDashNo(true);       // dieser Dienst hat keine Übersicht (ohne Sprachdienst)
    };
    void pull();
    const id = setInterval(pull, 2000);
    return () => { stop = true; clearInterval(id); };
  }, [connected, view]);

  useEffect(() => {                                     // Systemzustand nur abfragen, solange er gezeigt wird und das Fenster sichtbar ist
    if (!connected || compact || view !== "home" || !hasSystem(views.find((v) => v.id === shown))) return;
    let stop = false;
    const pull = async () => {
      if (document.hidden) return;
      const r = await client.current?.call("system.stats");
      if (stop || !r) return;
      if (r.ok) { setSys(parseSystem(r)); setSysNo(false); }
      else if (r.error === "unknown_type") setSysNo(true);                    // älterer Dienst ohne Systemwerte
    };
    void pull();
    const id = setInterval(pull, SYSTEM_POLL_MS);
    return () => { stop = true; clearInterval(id); };
  }, [connected, compact, view, shown, views]);

  useEffect(() => {                                     // Ansichten von Claude (zeige): neue öffnen die Bühne, schliessen räumt ab
    if (!connected) return;
    let stop = false, busy = false;
    const pull = async () => {
      if (busy || document.hidden) return;
      busy = true;
      const r = await client.current?.call("stage.get", { since: stageSeq.current });
      busy = false;
      if (stop || !r?.ok || !Array.isArray(r.items)) return;
      if (typeof r.last === "number") stageSeq.current = Math.max(stageSeq.current, r.last);
      const items = r.items.map(parseItem).filter((i) => i !== null);
      if (items.length === 0) return;
      let open: string | null = null;
      const closed = new Set<string>();
      for (const it of items) { if ("schliessen" in it) closed.add(it.id); else open = it.id; }
      setViews((old) => {
        let next = [...old];
        for (const it of items) {
          next = next.filter((v) => v.id !== it.id);
          if (!("schliessen" in it)) next.push(it);
        }
        return next.slice(-20);
      });
      staged(() => setShown((cur) => open ?? (cur && closed.has(cur) ? null : cur)));
    };
    void pull();
    const id = setInterval(pull, STAGE_POLL_MS);
    return () => { stop = true; clearInterval(id); };
  }, [connected]);

  useEffect(() => {                                     // Notaus: Bühne abräumen, nichts mehr zeigen
    if (kill) { setShown(null); setViews([]); setAuftraege([]); }
  }, [kill]);

  const rate = useCallback(async (id: number, rating: 1 | -1) => {
    const r = await client.current?.call("feedback.add", { entry: id, rating });
    if (r?.ok || (r && !r.ok && r.error === "already_rated")) setRated((old) => ({ ...old, [id]: old[id] ?? rating }));
    else setToast("Die Bewertung konnte nicht gespeichert werden.");
  }, []);

  const decide = useCallback(async (p: PermissionRequest, approve: boolean) => {
    // Entschieden wird genau für die angezeigte Anfrage (nie für die, die gerade nachrückt).
    if (!pending.some((o) => o.request_id === p.request_id && o.digest === p.digest)) return;
    setPending((old) => old.filter((o) => o.request_id !== p.request_id));   // nie doppelt absenden
    const r = await client.current?.call("approvals.decide", { request_id: p.request_id, approve, digest: p.digest, ...(approve ? { confirm: true } : {}) });
    if (r?.ok) setToast(approve ? "Erlaubt. Claude Code macht weiter." : "Abgelehnt. Claude Code führt es nicht aus.");
    else setToast(r && !r.ok && r.error === "stale" ? "Die Anfrage hat sich geändert. Bitte neu prüfen."
      : r && !r.ok && r.error === "kill" ? "Notaus ist aktiv. Nichts wurde entschieden."
      : r && !r.ok && r.error === "terminal_only" ? "Der Text ist gekürzt. Erlauben bitte im Terminal."
      : "Nichts mehr zu entscheiden (erledigt oder Claude Code nicht erreichbar).");
    setTimeout(() => setToast(""), 5000);
  }, [pending]);

  const decideAuftrag = useCallback(async (x: Auftrag, accept: boolean) => {
    // Nur per Klick auf der Karte, nur für genau den angezeigten Text (id und Hash), jeder Vorschlag nur einmal gleichzeitig.
    if (!auftraege.some((o) => o.id === x.id && o.hash === x.hash && o.status === "offen") || deciding.current.has(x.id)) return;
    deciding.current.add(x.id);
    const r = await client.current?.call("werkstatt.decide",
      { id: x.id, hash: x.hash, entscheidung: accept ? "annehmen" : "ablehnen", confirm: true });
    deciding.current.delete(x.id);
    if (r?.ok) {
      setAuftraege((old) => (accept ? old.map((o) => (o.id === x.id ? { ...o, status: "angenommen" as const } : o))
        : old.filter((o) => o.id !== x.id)));
      const start = accept ? parseStart(r.start) : null;
      if (start) setStarts((old) => ({ ...old, [x.id]: start }));
      setToast(!accept ? "Entwicklungsauftrag abgelehnt und verworfen."
        : start?.gestartet === false ? `Entwicklungsauftrag angenommen. ${startFehlerText(start.fehler)}`
        : start?.gestartet ? "Entwicklungsauftrag angenommen. Das Werkstatt-Fenster startet."
        : "Entwicklungsauftrag angenommen.");
    } else {
      const err = r && !r.ok ? r.error : "";
      setToast(err === "stale" ? "Der Vorschlag hat sich geändert. Bitte neu prüfen."
        : err === "kill" ? "Notaus ist aktiv. Nichts wurde entschieden."
        : err === "not_saved" ? "Der Auftrag konnte nicht gespeichert werden. Nichts wurde angenommen."
        : "Nichts mehr zu entscheiden (erledigt oder Dienst nicht erreichbar).");
      setAuftragTry((n) => n + 1);                       // Karte neu aufbauen: wieder 700 ms Sperre, Fokus auf Ablehnen
    }
    setTimeout(() => setToast(""), 5000);
  }, [auftraege]);

  const laufApi = useMemo<LaufApi>(() => ({            // Stand und Abbrechen einer Werkstatt (nur aus der angenommenen Karte)
    status: async (id) => {
      const r = await client.current?.call("werkstatt.status", { id });
      return r?.ok ? r : null;
    },
    abbrechen: async (id) => {
      const r = await client.current?.call("werkstatt.abbrechen", { id, confirm: true });
      return r?.ok && typeof r.abgebrochen === "boolean" ? r.abgebrochen : null;
    },
  }), []);

  const doKill = useCallback(async () => {
    setKill(true);                                      // sofort sichtbar, das Backend bestätigt beim nächsten Abruf
    await client.current?.call("safety.kill");
    void refresh();
  }, [refresh]);
  const doResume = useCallback(async () => {
    await client.current?.call("safety.resume", { confirm: true });
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); void doKill(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doKill]);

  const closeShown = useCallback(() => staged(() => setShown(null)), []);
  // Eine Ansicht bleibt offen, auch wenn der Nutzer dazwischenspricht. Nur Esc oder "schließe es" schließt sie.
  useEffect(() => {
    if (!shown || compact) return;                      // im kleinen Fenster ist die Bühne nicht zu sehen: Esc schliesst dort nichts
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !(e.target as HTMLElement | null)?.closest?.(".approval")) closeShown(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [shown, compact, closeShown]);

  // Rufname: name.get beim Verbinden; angezeigt wird der Name, den der laufende Sprachdienst geladen hat, sonst der gespeicherte
  const rufname = useRufnameState(client, connected, voice.active ? voice.rufname ?? null : null);
  const shownView = views.find((v) => v.id === shown) ?? null;
  const state = resolveState({ connected, killActive: kill, backendState: pending.length > 0 ? "asking" : voice.active ? voice.state : undefined });
  const stateView = STATE_VIEW[state];
  const miroOn = parseMiro(overview)?.aktiv === true;       // Plakette „Miro an“: nur lesen, aus safety.overview (fehlt: keine)
  const stateText = stateLabel(state, rufname.shownHint);
  // P7 Stufe 2: eine Karte zur Zeit, nie gleichzeitig mit einer Freigabe von Claude (die hat Vorrang, Claude wartet darauf)
  const asking = pending.length > 0 && state === "asking";
  const openAuftraege = auftraege.filter((a) => a.status === "offen");
  const doneAuftrag = [...auftraege].reverse().find((a) => a.status === "angenommen" && !hiddenDone.includes(a.id)) ?? null;
  const cardAuftrag = asking || state === "halted" ? null : openAuftraege[0] ?? doneAuftrag;
  const auftragKey = cardAuftrag ? `${cardAuftrag.id}:${cardAuftrag.hash}:${cardAuftrag.status}:${auftragTry}` : "";

  const NAV:{ id: View; label: string; icon: ReactNode }[] = [
    { id: "home", label: "Start", icon: <IconHome /> },
    { id: "dashboard", label: "Übersicht", icon: <IconOverview /> },
    { id: "memory", label: "Gedächtnis", icon: <IconMemory /> },
    { id: "security", label: "Sicherheit", icon: <IconShield /> },
  ];

  // ----- E2: Verbrauch (im kleinen Fenster und in der Übersicht) und das kleine Fenster selbst
  const usage = useUsage(client, connected, compact || view === "dashboard");
  // Agenten von Claude Code: nur mit laufendem Sprachdienst abfragen; kennt der Dienst agents.get nicht, keine Anzeige
  const { agents, supported: agentsOk } = useAgents(client, connected && voice.active);
  const agentsLive = connected && voice.active && agentsOk;
  const compactBar = compact ? (
    <CompactBar state={state} level={voice.level} connected={connected} voiceActive={voice.active}
      last={entries.length > 0 ? entries[entries.length - 1] : null}
      request={pending.length > 0 && state === "asking" ? pending[0] : null} more={pending.length - 1}
      onDecide={(p, a) => void decide(p, a)} onKill={() => void doKill()} onResume={() => void doResume()}
      onBig={toggleCompact} onTop={onTop} onToggleTop={toggleOnTop} usage={usage} tts={voice.active ? voice.tts : null}
      view={shownView ? { id: shownView.id, titel: shownView.titel } : null} toast={toast}
      auftrag={cardAuftrag && cardAuftrag.status === "offen" ? cardAuftrag : null} auftragKey={auftragKey}
      auftragMore={openAuftraege.length - 1} onAuftrag={(x, accept) => void decideAuftrag(x, accept)}
      agents={agentsLive ? agents : []} />
  ) : null;
  // ----- Ende E2

  return (
    <RufnameContext.Provider value={rufname}>
    <div className={`app ${compact ? "is-compact " : ""}${state === "halted" ? "is-halted" : ""}`}>
      <header className="head" hidden={compact}>
        <img className="logo" src="/kushim.png" alt="" width={28} height={28} />
        <span className="brand">{rufname.shown}</span>
        <span className="label brand-sub">Sprachassistent</span>
        {connected && miroOn && <span className="miro-chip" title={`Miro ${MIRO_AN_TEXT}`}>Miro an</span>}
        <span className="status" aria-live={stateView.live} title={stateText}>{stateText}</span>
        {voice.active && voice.tts && <VoiceChip tts={voice.tts} />}
        {canFull && (
          <button type="button" className="head-small head-full" aria-pressed={full} onClick={toggleFull}
            title={full ? "Vollbild beenden (F11)" : "Vollbild (F11)"}>
            {full ? <IconFullscreenExit /> : <IconFullscreen />}<span className="head-word">{full ? "Vollbild beenden" : "Vollbild"}</span>
          </button>
        )}
        <button ref={kleinRef} type="button" className="head-small" onClick={toggleCompact} title="Kleines Fenster (Strg+Umschalt+M)">Klein</button>
        <KillButton onKill={() => void doKill()} />
      </header>
      <nav className="rail" aria-label="Bereiche" hidden={compact}>
        {NAV.map((n) => (
          <button key={n.id} type="button" aria-current={view === n.id ? "page" : undefined} onClick={() => setView(n.id)}>
            {n.icon}<span className="rail-label">{n.label}</span>
          </button>
        ))}
      </nav>
      {compactBar}
      <main className="view" ref={viewRef} hidden={compact}>
        {!compact && state === "halted" && <HaltedBanner onResume={() => void doResume()} />}
        {!compact && pending.length > 0 && state === "asking" && <PermissionBar request={pending[0]} more={pending.length - 1} onDecide={(p, a) => void decide(p, a)} />}
        {!compact && cardAuftrag && (
          <AuftragCard key={auftragKey} auftrag={cardAuftrag} more={cardAuftrag.status === "offen" ? openAuftraege.length - 1 : openAuftraege.length}
            onDecide={(x, accept) => void decideAuftrag(x, accept)}
            onHide={() => setHiddenDone((old) => [...old.slice(-20), cardAuftrag.id])}
            start={starts[cardAuftrag.id] ?? null} lauf={laufApi} />
        )}
        {!compact && <div className="toast" role="status" aria-live="polite">{toast}</div>}
        {/* E3: Setup-Assistent, Eintrag „Einrichtung“ und Zeile für den eingeschränkten Modus; offen verdeckt er .content per CSS */}
        <SetupHost client={client} connected={connected} kill={kill === true} view={view} />
        <div className="content">
          <MemoryPanel client={client} connected={connected} active={!compact && view === "memory"} />
          {view === "dashboard" && (
            <div className="overview">
              {connected && <div className="overview-usage"><UsageLine usage={usage} /></div>}
              {connected && (
                <section className="panel overview-log" aria-labelledby="log-h">
                  <div className="panel-head"><h2 id="log-h">Verlauf</h2><span className="label">{entries.length} Einträge</span></div>
                  <Transcript entries={entries} rated={rated} onRate={(id, r) => void rate(id, r)} />
                </section>
              )}
              {views.length > 0 && (
                <section className="panel overview-shown" aria-labelledby="shown-h">
                  <div className="panel-head"><h2 id="shown-h">Gezeigt</h2><span className="label">{views.length} Ansichten</span></div>
                  <ul className="shown-list">
                    {[...views].reverse().map((v) => (
                      <li key={v.id}>
                        <span><span className="label">{ART_LABEL[v.art]}</span> {v.titel}{v.stand && <small> · Stand: {v.stand}</small>}</span>
                        <button type="button" onClick={() => { setView("home"); staged(() => setShown(v.id)); }}>Zeigen</button>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
              {connected && agentsOk && <AgentsPanel agents={agents} />}
              <aside className="overview-claude" aria-label="Claude">
                <FolderPanel client={client} connected={connected} />
              </aside>
              <div className="overview-dash"><Dashboard data={dash} overview={overview} unavailable={dashNo} /></div>
            </div>
          )}
          {view === "security" && <SecurityPanel overview={overview} />}
          {/* Mikrofon-Schwellen im laufenden Betrieb und Rufname: eigene Kästen neben dem (nur lesenden) Sicherheitsstatus */}
          {view === "security" && (
            <div className="sec-boxes">
              <MicTuning client={client} connected={connected} kill={kill === true} visible={!compact} />
              <NameBox client={client} connected={connected} kill={kill === true} />
            </div>
          )}
          {view === "home" && (
            <section className="stage" aria-label="Gespräch" data-state={state} data-mode={shownView ? "zeige" : "dialog"}>
              <div className="stage-core">
                {!compact && <Core3D state={state} size={shownView ? coreSmall(box) : avatarSize(box)} level={voice.level} />}
                <p className="line">{stateText}</p>
                <YouLine entry={lastSpoken} />
                {agentsLive && <AgentLines agents={agents} />}
                {connected && !voice.active && state === "idle" && (
                  <p className="hint">Der Sprachdienst läuft nicht. Starte ihn mit „kushim talk“.</p>
                )}
                {state === "offline" && why && <p className="hint">Grund: {WHY[why] ?? why}</p>}
                {state === "offline" && (
                  <button type="button" className="primary" onClick={() => void connect()}>Erneut versuchen</button>
                )}
              </div>
              {shownView && (
                <div className="stage-content">
                  <ViewTabs views={views} active={shownView.id} onPick={(id) => staged(() => setShown(id))} />
                  <ViewCard key={shownView.id} view={shownView} sys={sys} sysNo={sysNo} onClose={closeShown} />
                </div>
              )}
            </section>
          )}
        </div>
      </main>
    </div>
    </RufnameContext.Provider>
  );
}
