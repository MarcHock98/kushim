// Gefälschtes Backend für Entwicklung und Tests (kein Netz). Antwortet wie `ApiCore`: Token zuerst, neutrale Fehler.
import type { Socket, TuningBounds, TuningValues } from "./api";
import EIGEN_FIXTURE from "../fixtures/eigen_ansichten.json";

/** Ein Eintrag wie `transcript.get` ihn liefert (src/kushim/voice/transcript.py), mit allen Feldern. */
export interface MockEntry {
  id: number; rev: number; heard: string; raw: string; ts: number; status: "pending" | "sent" | "dropped"; reason: string;
  sent_ts: number | null; reply: string; outcome: string; unspoken: number;
}

/** Vollständiger Eintrag mit den Standardwerten des Backends: rev = id, raw = heard, gesendet zur Erkennungszeit, Antwort leer,
 *  alles gesprochen (unspoken 0). */
export function transcriptEntry(p: Partial<MockEntry> & { id: number }): MockEntry {
  const ts = p.ts ?? Date.now() / 1000;
  const status = p.status ?? "sent";
  return { rev: p.id, heard: "", raw: p.heard ?? "", ts, status, reason: "", sent_ts: status === "sent" ? ts : null, reply: "",
    outcome: "spoken", unspoken: 0, ...p };
}

/** Ein Agent wie `agents.get` ihn liefert (Vertrag Agenten-Übersicht), mit allen Feldern. */
export interface MockAgent {
  id: string; rev: number; aufgabe: string; typ: string; modell: string; status: "laeuft" | "fertig" | "fehler" | "abgebrochen";
  start_ts: number; ende_ts: number | null;
}

/** Vollständiger Agent mit Standardwerten: rev 1, Typ „general-purpose“, Modell „opus“, läuft seit jetzt, noch kein Ende. */
export function agentEntry(p: Partial<MockAgent> & { id: string }): MockAgent {
  return { rev: 1, aufgabe: "", typ: "general-purpose", modell: "opus", status: "laeuft", start_ts: Date.now() / 1000, ende_ts: null, ...p };
}

let lauf = 0;
/** Kennung eines Laufs wie vom Dienst: 16 Hex-Zeichen, je Mock-Dienst neu (gezählt, nicht zufällig). */
function newLauf(): string {
  lauf += 1;
  return (lauf * 2654435761 % 4294967296).toString(16).padStart(8, "0") + lauf.toString(16).padStart(8, "0");
}

export class MockSocket implements Socket {
  onmessage: Socket["onmessage"] = null;
  onclose: Socket["onclose"] = null;
  onopen: Socket["onopen"] = null;
  onerror: Socket["onerror"] = null;
  kill = false;
  voice: { active: boolean; state: string; level: number } = { active: false, state: "idle", level: 0 };
  /** Zustand der Sprachausgabe wie das Feld `tts` von voice.state (statefile.py); null = älterer Dienst ohne das Feld.
   *  Im Browser: `?mock&tts=loading|ready|cpu|failed|off` (Sprachdienst läuft), `?mock&tts=alt` (Feld fehlt). */
  tts: "loading" | "ready" | "cpu" | "failed" | "off" | null = "ready";
  pending: { request_id: string; tool_name: string; description: string; input_preview: string; digest: string; summary: string;
    truncated?: boolean }[] = [];
  entries: MockEntry[] = [];                            // wie transcript.get: alle Felder (id, rev, heard, raw, ts, status, ...)
  revSeq = 0;                                           // höchste vergebene rev (hear/change)
  /** Wie `Transcript.heard` nach der Spracherkennung: neuer Eintrag „pending“ (mit `reason` gleich „dropped“). Gibt die id zurück. */
  hear(raw: string, heard: string, reason = ""): number {
    const id = Math.max(0, ...this.entries.map((e) => e.id)) + 1;
    this.revSeq = Math.max(this.revSeq, ...this.entries.map((e) => e.rev)) + 1;
    this.entries.push(transcriptEntry({ id, rev: this.revSeq, raw, heard, ts: Date.now() / 1000,
      status: reason ? "dropped" : "pending", reason, sent_ts: null, outcome: "" }));
    return id;
  }
  /** Wie `sent`, `drop` und `add`: Felder eines Eintrags ändern, rev steigt. */
  change(id: number, patch: Partial<Omit<MockEntry, "id" | "rev">>): void {
    this.revSeq = Math.max(this.revSeq, ...this.entries.map((e) => e.rev)) + 1;
    this.entries = this.entries.map((e) => (e.id === id ? { ...e, ...patch, rev: this.revSeq } : e));
  }
  folders: string[] = [];
  overview: Record<string, unknown> = {
    kill: false, tools_active: [], vault: { where: "local", exists: true, open: true },
    backup: { configured: true, age_days: 2 }, money_limit_eur: 0, audit: [],
    miro: { aktiv: false, hinweis: "" },               // Standard aus; ?mock&miro an, ?mock&miro=ungueltig mit Hinweis
  };
  private miroFromUrl(query: URLSearchParams): void {
    if (!query.has("miro")) return;
    this.overview.miro = query.get("miro") === "ungueltig"
      ? { aktiv: false, hinweis: "Miro-Schalter ungültig (nur true oder false), Miro bleibt aus" }   // wie kushim.miro.MIRO_INVALID
      : { aktiv: true, hinweis: "" };
  }
  facts: { id: number; text: string; kind: string; source: string; created: number }[] = [];
  deleted: number[] = [];
  system: Record<string, unknown> | null = {          // Beispielwerte; null = Dienst kennt system.stats nicht
    cpu: { percent: 34 }, memory: { percent: 61, used_gb: 9.8, total_gb: 16 },
    gpu: { percent: 22, vram_used_mb: 3100, vram_total_mb: 8192, temp_c: 58 },
    disk: { percent: 41, used_gb: 412, total_gb: 1000 }, battery: { present: false, percent: null, on_ac: null },
    net: { down_mbit: 42.1, up_mbit: 8.3 }, system: { os: "Windows 11", uptime_s: 568800 }, warn_at: 80,
  };
  stage: Record<string, unknown>[] = [];                // Ansichten wie von Claude über `zeige` (mit seq)
  stageSeq = 0;
  /** Wie Claudes Werkzeug `zeige`: legt eine Ansicht ab, die die Oberfläche über stage.get abholt. */
  show(view: Record<string, unknown>): void {
    this.stageSeq += 1;
    this.stage = [...this.stage.filter((v) => v.id !== view.id), { ...view, seq: this.stageSeq }];
  }
  dash: Record<string, unknown> = { timers: [], tasks: [], pending_approvals: 0, results: [] };
  folderProposal: { name: string; path: string } | null = null;
  rated = new Set<number>();
  ratings: { entry: number; rating: number }[] = [];
  sent: unknown[] = [];
  /** P7 Stufe 2: Vorschläge wie `werkstatt.get` (src/kushim/api/werkstatt_api.py). `?mock&auftrag` zeigt das Beispiel. */
  auftraege: MockAuftrag[] = [];
  /** Wie die Datendatei `run/werkstatt/<id>/auftrag.json`: was angenommen wurde (nur im Mock, nichts startet). */
  accepted: MockAuftrag[] = [];
  /** Ergebnis des Werkstatt-Starts nach dem Annehmen (`start` in werkstatt.decide). `?mock&auftrag&werkstatt=startfehler`
   *  zeigt einen Fehlstart (Sperrregeln fehlen). Im Mock startet nie etwas, nur der Stand wird nachgebildet. */
  werkstattStart: { gestartet: boolean; fehler?: string } = { gestartet: true };
  /** Stand je Werkstatt wie `werkstatt.status` (run/werkstatt/<id>/status.json); `?mock&auftrag=lauf` zeigt einen laufenden. */
  laeufe: Record<string, MockLauf> = {};
  abbrueche: string[] = [];

  /** E2b: Verbrauch wie `usage.get` (alle Felder, wie das Backend sie liefert); null = Dienst kennt usage.get nicht.
   *  Im Browser wählt `?mock&usage=alt` den veralteten Stand und `?mock&usage=keine` „nicht verfügbar“. */
  usage: Record<string, unknown> | null = usageDemo("frisch");

  /** Agenten wie `agents.get` (alle Felder); `agentsSupported = false` ist ein älterer Dienst ohne agents.get.
   *  Im Browser: `?mock&agenten=laeuft|fehler|viele|alt` (mit laufendem Sprachdienst). */
  agents: MockAgent[] = [];
  agentsSupported = true;
  agentRev = 0;
  /** Kennung des Laufs (16 Hex), neu bei jedem Start des Sprachdienstes; `agentRestart` ahmt einen Neustart nach. */
  agentLauf = newLauf();
  /** Wie der Dienst nach einem Neustart: neuer Lauf, keine Agenten, Zähler von vorn. */
  agentRestart(): void {
    this.agentLauf = newLauf();
    this.agents = [];
    this.agentRev = 0;
  }
  /** Wie der Dienst einen neuen Agenten meldet: neue rev. Gibt den Agenten zurück. */
  agentStart(p: Partial<MockAgent> & { id: string }): MockAgent {
    this.agentRev += 1;
    const a = agentEntry({ ...p, rev: this.agentRev });
    this.agents = [...this.agents.filter((o) => o.id !== a.id), a];
    return a;
  }
  /** Wie der Dienst einen Agenten ändert (Status, Ende): rev steigt. Ende ist bei beendeten ohne Angabe „jetzt“. */
  agentChange(id: string, patch: Partial<Omit<MockAgent, "id" | "rev">>): void {
    this.agentRev += 1;
    const ende = patch.status && patch.status !== "laeuft" && patch.ende_ts === undefined ? { ende_ts: Date.now() / 1000 } : {};
    this.agents = this.agents.map((a) => (a.id === id ? { ...a, ...patch, ...ende, rev: this.agentRev } : a));
  }
  private agentTimers: ReturnType<typeof setTimeout>[] = [];

  constructor(public url: string, private token = "t".repeat(43), private fail = false) {
    const query = new URLSearchParams(typeof location !== "undefined" ? location.search : "");
    const pick = query.get("usage");
    if (pick === "alt" || pick === "keine") this.usage = usageDemo(pick);
    if (query.has("freigabe")) this.pending = [{ request_id: "demo1", tool_name: "Bash", description: "Tests ausführen (Beispiel)",
      input_preview: "cd ui && npx vitest run", digest: "d".repeat(64), summary: "Claude möchte die Tests ausführen.", truncated: false }];
    if (query.has("auftrag")) this.auftraege = [auftragDemo()];       // P7 Stufe 2: Karte „Entwicklungsauftrag“
    if (query.get("auftrag") === "lauf") {                            // angenommen, Werkstatt läuft seit 7 min und testet
      const a = auftragDemo({ status: "angenommen" });
      this.auftraege = [a];
      this.laeufe[a.id] = laufDemo({ phase: "tests", bestanden: 412, fehlgeschlagen: 0, seit: 7 * 60, alter: 4 });
    }
    if (query.get("werkstatt") === "startfehler") this.werkstattStart = { gestartet: false, fehler: "settings" };
    this.setupFromUrl();                               // E3: ?mock&setup (Erststart), ?mock&setup&novoice (ohne Sprachdienst)
    this.tuningFromUrl();                               // Mikrofon: ?mock&mic=aus (Sprachdienst aus), ?mock&mic=stimme (per Stimme verstellt)
    this.ttsFromUrl();                                  // Stimm-Chip: ?mock&tts=loading|cpu|failed (mit Beispiel „nicht gesprochen“)
    this.agentsFromUrl();                               // Agenten: ?mock&agenten=laeuft|fehler|viele|alt
    this.nameFromUrl();                                 // Rufname: ?mock&name=Nova (Dienst läuft damit), ?mock&name=Nova&alt (noch mit kushim)
    this.miroFromUrl(query);                            // Miro: ?mock&miro (an), ?mock&miro=ungueltig (aus mit Hinweis)
    queueMicrotask(() => (this.fail ? this.onerror?.() : this.onopen?.()));
  }

  // ===== E3 Setup-Assistent (Mock): setup.*, audio.*, voice.level_*, wake.*; Formen wie im Vertrag, Beispieldaten =====
  setupSteps: Record<string, "open" | "done" | "skipped"> = Object.fromEntries(SETUP_IDS.map((s) => [s, "done"]));
  checks: { id: string; label: string; ok: boolean; hint: string }[] = [
    { id: "pkg_faster_whisper", label: "Python-Paket faster_whisper (Spracherkennung)", ok: true, hint: "" },
    { id: "pkg_sounddevice", label: "Python-Paket sounddevice (Mikrofon)", ok: true, hint: "" },
    { id: "model_whisper", label: "Whisper-Modell", ok: true, hint: "" },
    { id: "model_tts", label: "Stimme Kokoro Martin", ok: true, hint: "" },
    { id: "tts_venv", label: "Sprachausgabe-Umgebung (tools/kokoro/venv)", ok: true, hint: "" },
    { id: "model_kws", label: "Wake-Word-Modell", ok: true, hint: "" },
    { id: "gpu_libs", label: "GPU-Bibliotheken (cuBLAS/cuDNN)", ok: true, hint: "" },
    { id: "kill_off", label: "Notaus nicht aktiv", ok: true, hint: "kushim resume" },
    { id: "vault", label: "Vault vorhanden", ok: false, hint: "kushim memory init" },
    { id: "claude_installed", label: "Claude Code installiert", ok: true, hint: "" },
    { id: "claude_version", label: "Claude Code mindestens 2.1.234 (ist 2.1.240)", ok: true, hint: "" },
    { id: "claude_login", label: "In Claude Code angemeldet", ok: false, hint: "claude auth login" },
  ];
  claudeChecking = false;                               // erste Claude-Prüfung läuft: Platzhalter statt claude_*, Schritt „Wird geprüft“
  checksReply: Record<string, unknown> | null = null;   // Tests: setup.checks genau so beantworten (Fehler, kaputte Einträge)
  levelOverride: Record<string, unknown> | null = null; // Tests: voice.level_result genau so beantworten
  noWakeCount = false;                                  // Variante: älterer Sprachdienst ohne wake_count/wake_last
  devices: { inputs: string[]; outputs: string[] } | null = {
    inputs: ["Mikrofon (USB Audio Device)", "Headset-Mikrofon (Jabra Evolve 65)", "Mikrofonarray (Realtek Audio)"],
    outputs: ["Lautsprecher (Realtek Audio)", "Kopfhörer (Jabra Evolve 65)"],
  };
  audio = { mic: "", out: "" };
  levels = { speech_level: 200, barge_in_level: 250 };
  words: { phrase: string; enabled: boolean }[] = ["hey kushim", "kushim", "kush", "hallo kush", "hi kushim", "kushi"].map((phrase) => ({ phrase, enabled: true }));
  wakeCount = 0;
  wakeLast = "";
  voiceUnavailable = false;                             // Variante: kein Sprachdienst (Pegeltest und Wake-Word-Test gehen nicht)
  levelUnavailable = false;                             // Variante: Sprachdienst läuft, der Pegeltest steht aber nicht zur Verfügung
  levelStart: number | null = null;                     // Pegeltest: 3 s still sein, dann 6 s sprechen, dann Vorschlag
  /** Variante: Sprachprozess läuft mit Schwellen zur Laufzeit; level_apply gilt dann sofort (restart_needed false) und meldet
   *  `live_clamped: true`, wenn ein Wert auf die Live-Grenzen begrenzt wurde (in der Datei steht er unverändert). */
  levelApplyLive = false;
  now = () => Date.now();

  /** Wie beim ersten Start: alle Schritte offen. */
  firstStart(): void { for (const s of SETUP_IDS) this.setupSteps[s] = "open"; }
  /** Wie der Sprachdienst ein Wake Word erkennt (nur Zähler und Name). */
  wake(phrase: string): void { this.wakeCount += 1; this.wakeLast = phrase; }
  /** Vorführung im Browser: Pegel bewegt sich, alle 6 s wird ein aktives Wake Word „erkannt“. */
  setupDemo(): void {
    this.voice = { active: !this.voiceUnavailable, state: "idle", level: 0 };
    if (this.voiceUnavailable) return;
    let t = 0;
    this.setupTimers.push(
      setInterval(() => { t += 1; this.voice = { ...this.voice, level: Math.round((0.15 + 0.35 * Math.abs(Math.sin(t / 4))) * 100) / 100 }; }, 200),
      setInterval(() => { const on = this.words.filter((w) => w.enabled); if (on.length) this.wake(on[this.wakeCount % on.length].phrase); }, 6000));
  }
  private setupTimers: ReturnType<typeof setInterval>[] = [];
  private stopSetupDemo(): void { this.setupTimers.splice(0).forEach(clearInterval); }
  private setupFromUrl(): void {
    if (typeof location === "undefined") return;
    const q = new URLSearchParams(location.search);
    if (!q.has("mock") || !q.has("setup")) return;
    this.voiceUnavailable = q.has("novoice");
    this.firstStart();
    this.setupDemo();
    this.claudeChecking = true;                         // die erste Claude-Prüfung dauert ein paar Sekunden
    this.setupTimers.push(setTimeout(() => { this.claudeChecking = false; }, 8000));
  }
  private setupStatus(): Record<string, unknown> {
    return { ok: true, kill: this.kill,
      steps: SETUP_IDS.map((s) => (s === "claude" && this.claudeChecking
        ? { step: s, title: SETUP_TITLES[s], status: "open", detail: "Wird geprüft" }
        : { step: s, title: SETUP_TITLES[s], status: this.setupSteps[s], detail: "" })),
      first_start: SETUP_IDS.some((s) => this.setupSteps[s] === "open"),
      restricted: SETUP_IDS.filter((s) => this.setupSteps[s] === "skipped").map((s) => `${SETUP_TITLES[s]}: ${SETUP_SKIPPED[s]}`) };
  }
  private voiceReply(): Record<string, unknown> {
    if (this.voiceUnavailable) return { ok: true, active: false, state: "idle", level: 0, wake_count: 0, wake_last: "", tts: "off" };
    if (this.noWakeCount) return { ok: true, ...this.voice };                 // älterer Dienst: ohne wake_count/wake_last und ohne tts
    return { ok: true, ...this.voice, wake_count: this.wakeCount, wake_last: this.wakeLast,
      ...(this.tts === null ? {} : { tts: this.voice.active ? this.tts : "off" }),    // wie statefile.read: ohne Dienst „off“
      ...(this.voice.active && this.serviceName !== null ? { rufname: this.serviceName } : {}) };   // Rufname des laufenden Dienstes
  }
  private levelResult(): Record<string, unknown> {
    if (this.levelOverride) return { ...this.levelOverride };
    if (this.voiceUnavailable) return { ok: true, state: "unavailable", seconds_left: 0, suggestion: null };
    if (this.levelStart === null) return { ok: true, state: "idle", seconds_left: 0, suggestion: null };
    const t = (this.now() - this.levelStart) / 1000;
    if (t < 3) return { ok: true, state: "quiet", seconds_left: Math.ceil(3 - t), suggestion: null };
    if (t < 9) return { ok: true, state: "speak", seconds_left: Math.ceil(9 - t), suggestion: null };
    return { ok: true, state: "done", seconds_left: 0, suggestion: { speech_level: 240, barge_in_level: 320 } };
  }
  /** Antwort auf die Setup-Typen; undefined = kein Setup-Typ. Schreibende brauchen confirm: true und lehnen bei Notaus mit „kill“ ab. */
  private setupReply(msg: Record<string, unknown>): unknown {
    const type = String(msg.type);
    const writes = ["setup.skip", "setup.reopen", "setup.done", "audio.set", "voice.level_test", "voice.level_apply", "wake.set"];
    if (writes.includes(type)) {
      if (msg.confirm !== true) return { ok: false, error: "confirm_required" };
      if (this.kill) return { ok: false, error: "kill" };
    }
    const step = typeof msg.step === "string" && (SETUP_IDS as readonly string[]).includes(msg.step) ? msg.step : null;
    switch (type) {
      case "setup.status": return this.setupStatus();
      case "setup.skip": case "setup.reopen": case "setup.done":
        if (!step) return { ok: false, error: "bad_step" };
        if (type === "setup.done" && !["audio_voice", "wake_words", "safety"].includes(step)) return { ok: false, error: "not_allowed" };
        this.setupSteps[step] = type === "setup.skip" ? "skipped" : type === "setup.done" ? "done" : "open";
        return this.setupStatus();
      case "setup.checks":
        if (this.checksReply) return { ...this.checksReply };
        return { ok: true, checks: this.claudeChecking
          ? [...this.checks.filter((c) => !c.id.startsWith("claude")), { id: "claude_checking", label: "Claude Code wird geprüft", ok: false, hint: "" }]
          : this.checks };
      case "audio.devices": return this.devices ? { ok: true, ...this.devices } : { ok: false, error: "unavailable" };
      case "audio.get": return { ok: true, ...this.audio };
      case "audio.set":
        if (typeof msg.mic !== "string" || typeof msg.out !== "string") return { ok: false, error: "bad_device" };
        this.audio = { mic: msg.mic, out: msg.out };
        return { ok: true, ...this.audio, restart_needed: true };
      case "voice.level_test":
        if (this.voiceUnavailable || this.levelUnavailable) return { ok: false, error: "unavailable" };
        this.levelStart = this.now();
        return { ok: true };
      case "voice.level_result": return this.levelResult();
      case "voice.level_apply": {
        const a = msg.speech_level, b = msg.barge_in_level;
        if (typeof a !== "number" || typeof b !== "number" || a < 50 || a > 5000 || b < 100 || b > 20000) return { ok: false, error: "bad_level" };
        this.levels = { speech_level: a, barge_in_level: b };
        if (this.levelApplyLive) {                      // wie mit laufendem Sprachprozess: gilt sofort, live auf die Grenzen begrenzt
          const fit = (k: "speech_level" | "barge_in_level", x: number) => Math.max(this.tuningBounds[k][0], Math.min(this.tuningBounds[k][1], x));
          this.tuningFile = { ...this.tuningFile, speech_level: a, barge_in_level: b };
          this.tuningValues = { ...this.tuningValues, speech_level: fit("speech_level", a), barge_in_level: fit("barge_in_level", b) };
          this.tuningStep = 0; this.tuningSource = "ui"; this.tuningVersion += 1;
          const clamped = this.tuningValues.speech_level !== a || this.tuningValues.barge_in_level !== b;
          return { ok: true, ...this.levels, restart_needed: false, ...(clamped ? { live_clamped: true } : {}) };
        }
        return { ok: true, ...this.levels, restart_needed: true };
      }
      case "wake.get": return { ok: true, words: this.words, max: 12 };
      case "wake.set": {
        const w = Array.isArray(msg.words) ? msg.words as { phrase?: unknown; enabled?: unknown }[] : [];
        const ok = w.length >= 1 && w.length <= 12 && w.every((x) => typeof x.phrase === "string" && /^[a-zäöüß]+( [a-zäöüß]+){0,3}$/.test(x.phrase)
          && x.phrase.length >= 3 && x.phrase.length <= 40 && typeof x.enabled === "boolean")
          && new Set(w.map((x) => x.phrase)).size === w.length && w.some((x) => x.enabled === true);
        if (!ok) return { ok: false, error: "bad_words" };
        this.words = w.map((x) => ({ phrase: x.phrase as string, enabled: x.enabled as boolean }));
        return { ok: true, words: this.words, max: 12, restart_needed: true };
      }
      default: return undefined;
    }
  }
  // ===== Ende E3 =====

  // ===== Mikrofon-Schwellen zur Laufzeit (voice.tuning.*), genau wie das Backend (api/voice_api.py, voice/tuning.py; routine/
  // mic-tuning): Grenzen als {min, max} plus Stufe, `version`, Pegel als Rohwerte 0 bis 32767; set/reset/save antworten mit dem
  // ganzen Stand, save zusätzlich mit `backup`. Fehler in derselben Reihenfolge: bad_request, confirm_required, kill, unavailable,
  // invalid bzw. broken_file/not_saved. =====
  /** Läuft der Sprachdienst für die Schwellen? Im Browser zeigt `?mock&mic=aus` den deaktivierten Kasten. */
  tuningActive = true;
  tuningFile: TuningValues = { speech_level: 200, barge_in_level: 250, barge_in_ms: 240, end_silence_seconds: 2.5 };
  tuningValues: TuningValues = { ...this.tuningFile };
  tuningBounds: TuningBounds = { speech_level: [80, 600], barge_in_level: [150, 1500], barge_in_ms: [160, 400], end_silence_seconds: [0.6, 3.0] };
  tuningStep = 0;
  tuningSource: "ui" | "voice" | "file" = "file";
  tuningVersion = 0;
  /** wakewords.toml fehlerhaft: ohne Sprachdienst sind values/file_values null, „Merken“ lehnt mit broken_file ab (`?mock&mic=kaputt`). */
  tuningFileBroken = false;
  /** Es gibt noch keine wakewords.toml: „Merken“ legt keine Sicherung an (backup: false). */
  tuningNoFile = false;
  /** Tests: zwischen Speichern und Antwort wird schon wieder per Stimme verstellt (die Antwort zeigt einen neueren Stand). */
  tuningNewerOnSave = false;
  /** Tests: das nächste set/reset/save genau so ablehnen (danach wieder normal). */
  tuningFail: "invalid" | "kill" | "unavailable" | "bad_request" | "confirm_required" | "broken_file" | "not_saved" | null = null;
  tuningSaves = 0;                                      // wie oft „Merken“ die Datei geschrieben hätte
  /** Wie die Sprachsteuerung („Mikrofon empfindlicher“): Stufe -2 bis 2, Faktor 1,4 je Stufe auf Sprechen und Unterbrechen,
   *  begrenzt und auf 0,1 gerundet, Grundlage sind die Dateiwerte. */
  voiceTune(step: number): void {
    this.tuningStep = Math.max(-2, Math.min(2, Math.round(step)));
    const stepped = (k: "speech_level" | "barge_in_level") => {     // wie LiveTuning._stepped: nie in die falsche Richtung
      const [lo, hi] = this.tuningBounds[k];
      const base = this.tuningFile[k], s = this.tuningStep;
      if (s === 0) return base;
      const value = Math.max(lo, Math.min(hi, base / 1.4 ** s));
      return Math.round((s > 0 ? Math.min(base, value) : Math.max(base, value)) * 10) / 10;
    };
    this.tuningValues = { ...this.tuningValues, speech_level: stepped("speech_level"), barge_in_level: stepped("barge_in_level") };
    this.tuningSource = "voice";
    this.tuningVersion += 1;
  }
  /** Simulierter Pegel (Rohwerte): ruhiger Raum um 40, beim Sprechen bis etwa 2.000, Spitze gut doppelt so hoch, abhängig von `now`. */
  private tuningLevel(): { rms: number; peak: number } {
    const t = this.now() / 1000;
    const speech = Math.max(0, Math.sin(t * 0.9)) ** 2;
    const rms = Math.round((40 + 1960 * speech * (0.7 + 0.3 * Math.abs(Math.sin(t * 7.3)))) * 10) / 10;
    return { rms, peak: Math.min(32767, Math.round(rms * (2.1 + 0.4 * Math.abs(Math.sin(t * 3.1))) * 10) / 10) };
  }
  private tuningState(): Record<string, unknown> {
    const bounds = { ...Object.fromEntries(Object.entries(this.tuningBounds).map(([k, [min, max]]) => [k, { min, max }])), step: { min: -2, max: 2 } };
    if (!this.tuningActive) {                           // wie ohne Sprachprozess: Werte aus der Datei (oder null), Pegel 0
      const file = this.tuningFileBroken ? null : { ...this.tuningFile };
      return { active: false, values: file, file_values: file ? { ...file } : null, bounds, step: 0, rms: 0, peak: 0,
        last_source: "file", version: 0 };
    }
    return { active: true, values: { ...this.tuningValues }, file_values: { ...this.tuningFile }, bounds, step: this.tuningStep,
      ...this.tuningLevel(), last_source: this.tuningSource, version: this.tuningVersion };
  }
  private tuningReply(msg: Record<string, unknown>): unknown {
    const type = String(msg.type);
    if (type === "voice.tuning.get") return { ok: true, ...this.tuningState() };
    if (!["voice.tuning.set", "voice.tuning.reset", "voice.tuning.save"].includes(type)) return { ok: false, error: "unknown_type" };
    let patch: Record<string, number> = {};
    if (type === "voice.tuning.set") {                  // Form zuerst: ein nicht leeres Objekt mit bekannten Namen und Zahlen
      const v = msg.values as Record<string, unknown> | null;
      const ok = !!v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length > 0
        && Object.entries(v).every(([k, x]) => Object.hasOwn(this.tuningBounds, k) && typeof x === "number" && Number.isFinite(x));
      if (!ok) return { ok: false, error: "bad_request" };
      patch = v as Record<string, number>;
    }
    if (msg.confirm !== true) return { ok: false, error: "confirm_required" };
    if (this.tuningFail) { const error = this.tuningFail; this.tuningFail = null; return { ok: false, error }; }
    if (this.kill) return { ok: false, error: "kill" };
    if (!this.tuningActive) return { ok: false, error: "unavailable" };
    if (type === "voice.tuning.reset") {
      this.tuningValues = { ...this.tuningFile }; this.tuningStep = 0; this.tuningSource = "ui"; this.tuningVersion += 1;
      return { ok: true, ...this.tuningState() };
    }
    if (type === "voice.tuning.save") {
      if (this.tuningFileBroken) return { ok: false, error: "broken_file" };
      const backup = !this.tuningNoFile;
      this.tuningFile = { ...this.tuningValues }; this.tuningNoFile = false; this.tuningSaves += 1;
      this.tuningStep = 0; this.tuningSource = "ui"; this.tuningVersion += 1;
      if (this.tuningNewerOnSave) { this.tuningNewerOnSave = false; this.voiceTune(1); }   // gleich danach per Stimme verstellt
      return { ok: true, ...this.tuningState(), backup };
    }
    const inside = Object.entries(patch).every(([k, x]) => {
      const [lo, hi] = this.tuningBounds[k as keyof TuningBounds];
      return x >= lo && x <= hi && (k !== "barge_in_ms" || Number.isInteger(x));
    });
    if (!inside) return { ok: false, error: "invalid" };
    this.tuningValues = { ...this.tuningValues, ...(patch as Partial<TuningValues>) };
    this.tuningSource = "ui";
    this.tuningVersion += 1;
    return { ok: true, ...this.tuningState() };
  }
  private tuningFromUrl(): void {
    if (typeof location === "undefined") return;
    const q = new URLSearchParams(location.search);
    if (!q.has("mock")) return;
    if (q.get("mic") === "aus") this.tuningActive = false;
    if (q.get("mic") === "kaputt") { this.tuningActive = false; this.tuningFileBroken = true; }
    if (q.get("mic") === "stimme") this.voiceTune(1);
  }
  // ===== Ende Mikrofon-Schwellen =====

  // ===== Rufname (name.get/check/set/reset) nach dem Vertrag, mit den Namensregeln in einfacher Form: ein Wort, nur ASCII-
  // Buchstaben, 3 bis 12, ein paar gesperrte Wörter. Zum Namen gehören „hey/hallo/hi <name>“ und der Name allein (bei kurzen
  // Namen bis 4 Buchstaben aus, Warnung „short“). Wörter des alten Namens fallen weg (auch Kürzel wie „kush“), der Rest bleibt. =====
  /** Gespeicherter Name (wakewords.toml). */
  rufname = "kushim";
  /** Name, den der laufende Sprachdienst geladen hat (voice.state.rufname); null = älterer Dienst ohne das Feld. */
  serviceName: string | null = "kushim";
  /** false: älterer Dienst, name.* antwortet mit unknown_type. */
  nameSupported = true;
  /** Tests: eine Antwort je Typ genau so (etwa kaputt); bleibt, bis sie gelöscht wird. */
  nameOverride: Record<string, Record<string, unknown>> = {};
  /** Tests: das nächste name.set/reset genau so ablehnen (danach wieder normal). */
  nameFail: string | null = null;
  /** Gab es schon eine wakewords.toml (dann legt name.set eine Sicherung an)? */
  nameBackup = true;
  nameSaves = 0;
  private static NAME_BLOCKED = ["stopp", "stop", "notaus", "system", "claude", "abbrechen", "hilfe", "ende"];
  /** Fehlercode für einen Namen oder null, wenn er erlaubt ist. */
  nameRule(raw: unknown): string | null {
    if (typeof raw !== "string") return "bad_chars";
    const n = raw.trim();
    if (/\s/.test(n)) return "one_word";
    if (!/^[A-Za-z]*$/.test(n)) return "bad_chars";
    if (n.length < 3) return "too_short";
    if (n.length > 12) return "too_long";
    if (MockSocket.NAME_BLOCKED.includes(n.toLowerCase())) return "blocked";
    return null;
  }
  private namePlan(raw: string): { name: string; add: { phrase: string; enabled: boolean }[]; remove: string[]; keep: string[]; short: boolean;
    words: { phrase: string; enabled: boolean }[] } {
    const name = raw.trim(), low = name.toLowerCase(), old = this.rufname.toLowerCase();
    const short = low.length <= 4;
    const fresh = [`hey ${low}`, `hallo ${low}`, `hi ${low}`, low].map((phrase) => ({ phrase, enabled: phrase !== low || !short }));
    const ofOld = (p: string) => p.split(" ").some((t) => t === old || (t.length >= 4 && old.startsWith(t)));
    const remove = this.words.filter((w) => ofOld(w.phrase) && !fresh.some((f) => f.phrase === w.phrase)).map((w) => w.phrase);
    const kept = this.words.filter((w) => !remove.includes(w.phrase));
    const add = fresh.filter((f) => !kept.some((w) => w.phrase === f.phrase));
    return { name, add, remove, keep: kept.map((w) => w.phrase), short, words: [...kept, ...add] };
  }
  private nameHint(): string { return this.words.find((w) => w.enabled)?.phrase ?? `hey ${this.rufname.toLowerCase()}`; }
  /** Wie name.set ohne Prüfung (Vorführung und Tests): Name und Wake Words übernehmen. */
  applyName(raw: string): void {
    const p = this.namePlan(raw);
    this.rufname = p.name;
    this.words = p.words;
  }
  private nameReply(msg: Record<string, unknown>): unknown {
    const type = String(msg.type);
    if (this.nameOverride[type]) return { ...this.nameOverride[type] };
    if (type === "name.get") return { ok: true, name: this.rufname, default: this.rufname.toLowerCase() === "kushim", hint: this.nameHint() };
    if (type === "name.check") {                        // nur lesen
      const bad = this.nameRule(msg.name);
      if (bad) return { ok: false, error: bad };
      const p = this.namePlan(msg.name as string);
      if (p.words.length > 12) return { ok: false, error: "too_many_words" };
      return { ok: true, name: p.name, add: p.add, remove: p.remove, keep: p.keep, warn: p.short ? ["short"] : [] };
    }
    if (type !== "name.set" && type !== "name.reset") return { ok: false, error: "unknown_type" };
    if (msg.confirm !== true) return { ok: false, error: "confirm_required" };
    if (this.kill) return { ok: false, error: "kill" };
    const raw = type === "name.reset" ? "kushim" : msg.name;
    const bad = type === "name.reset" ? null : this.nameRule(raw);
    if (bad) return { ok: false, error: bad };
    const p = this.namePlan(raw as string);
    if (p.words.length > 12) return { ok: false, error: "too_many_words" };
    if (this.nameFail) { const error = this.nameFail; this.nameFail = null; return { ok: false, error }; }
    this.rufname = p.name; this.words = p.words; this.nameSaves += 1;
    const backup = this.nameBackup;
    this.nameBackup = true;
    return { ok: true, name: this.rufname, hint: this.nameHint(), words: this.words.map((w) => ({ ...w })), restart_needed: true, backup };
  }
  private nameFromUrl(): void {
    if (typeof location === "undefined") return;
    const q = new URLSearchParams(location.search);
    const n = q.get("name");
    if (!q.has("mock") || n === null || this.nameRule(n) !== null) return;
    this.applyName(n);
    this.serviceName = q.has("alt") ? "kushim" : this.rufname;   // alt: gespeichert ist der neue Name, der Dienst läuft noch mit kushim
    this.voice = { ...this.voice, active: true };
  }
  // ===== Ende Rufname =====

  /** Stimm-Chip im Browser: `?mock&tts=…` setzt den Zustand der Sprachausgabe bei laufendem Sprachdienst; `alt` = Feld fehlt.
   *  Bei failed/off zusätzlich ein Gespräch, dessen Antwort nur als Text kam (Vermerk „nicht gesprochen“), und eines davor,
   *  das noch gesprochen wurde. Beispieldaten, nur im Mock. */
  private ttsFromUrl(): void {
    if (typeof location === "undefined") return;
    const q = new URLSearchParams(location.search);
    const pick = q.get("tts");
    if (!q.has("mock") || pick === null) return;
    if (pick === "alt") this.tts = null;
    else if (pick === "loading" || pick === "ready" || pick === "cpu" || pick === "failed" || pick === "off") this.tts = pick;
    else return;
    this.voice = { active: true, state: "idle", level: 0 };
    if (pick === "failed" || pick === "off") this.entries.push(...unspokenDemo());
  }

  /** Agenten im Browser (Beispieldaten, nur im Mock): `laeuft` zwei laufende, `fehler` einer endet nach 4 s mit Fehler und einer
   *  läuft weiter, `viele` fünf laufende und 20 beendete, `alt` ein Dienst ohne agents.get. Immer mit laufendem Sprachdienst. */
  private agentsFromUrl(): void {
    if (typeof location === "undefined") return;
    const q = new URLSearchParams(location.search);
    const pick = q.get("agenten");
    if (!q.has("mock") || pick === null) return;
    this.voice = { active: true, state: "idle", level: 0 };
    const now = Date.now() / 1000;
    if (pick === "alt") { this.agentsSupported = false; return; }
    if (pick === "laeuft" || pick === "fehler") {
      this.agentStart({ id: "a1", aufgabe: "Tests im Ordner ui ausführen und Fehler zusammenfassen", typ: "test-manager", modell: "opus", start_ts: now - 75 });
      this.agentStart({ id: "a2", aufgabe: "Quellen zu Koffein und Schlaf suchen", typ: "Explore", modell: "sonnet", start_ts: now - 12 });
    }
    if (pick === "fehler") this.agentTimers.push(setTimeout(() => this.agentChange("a2", { status: "fehler" }), 4000));
    if (pick === "viele") {
      const typen = ["general-purpose", "Explore", "test-manager", "auditor"];
      for (let i = 1; i <= 20; i++) {
        const start = now - 3600 + i * 120;
        this.agentStart({ id: `alt${i}`, aufgabe: `Teilaufgabe ${i}: Dateien prüfen und kurz berichten`, typ: typen[i % 4],
          modell: i % 3 === 0 ? "sonnet" : "opus", start_ts: start, status: i % 7 === 0 ? "fehler" : i % 9 === 0 ? "abgebrochen" : "fertig",
          ende_ts: start + 40 + i * 3 });
      }
      for (let i = 1; i <= 5; i++) {
        this.agentStart({ id: `neu${i}`, aufgabe: `Paralleler Agent ${i}: Abschnitt ${i} des Plans umsetzen`, typ: typen[i % 4],
          modell: i % 2 ? "opus" : "sonnet", start_ts: now - i * 37 });
      }
    }
  }

  /** Vorführung im Browser (`?mock&demo`): erst ein reines Gespräch (Kern bleibt groß), dann zeigt „Claude“ der Reihe nach
   *  Rechnung, Markt, Recherche und Systemzustand. Nur Mock, Beispieldaten. */
  demo(): void {
    const turn = (at: number, heard: string, reply: string, view?: Record<string, unknown>) => {
      const steps: [string, number][] = [["listening", 0.6], ["thinking", 0], ["speaking", 0.7], ["idle", 0]];
      let id = 0;
      steps.forEach(([state, level], i) => setTimeout(() => {
        this.voice = { active: true, state, level };
        if (state === "thinking") id = this.hear(`Hey kushim, ${heard}`, heard);                   // Zeile „Du“ sofort: wartet
        if (state === "thinking") setTimeout(() => this.change(id, { status: "sent", sent_ts: Date.now() / 1000 }), 800);
        if (state === "speaking") {
          this.change(id, { reply, outcome: "spoken" });
          if (view) this.show(view);
        }
      }, at + i * 2500));
    };
    turn(2000, "Wie wird das Wetter morgen?", "Morgen 11 Grad, ab Nachmittag leichter Regen.");
    // Zwei Agenten von Claude: starten während des ersten Gesprächs, werden nach einigen Sekunden fertig
    this.agentTimers.push(
      setTimeout(() => this.agentStart({ id: "demo-a1", aufgabe: "Wetterdienste vergleichen", typ: "Explore", modell: "sonnet" }), 4000),
      setTimeout(() => this.agentStart({ id: "demo-a2", aufgabe: "Kalender für morgen prüfen", typ: "general-purpose", modell: "opus" }), 5500),
      setTimeout(() => this.agentChange("demo-a1", { status: "fertig" }), 12000),
      setTimeout(() => this.agentChange("demo-a2", { status: "fertig" }), 17000));
    setTimeout(() => this.hear("Hey kushim.", "", "wake_only"), 10500);                            // verworfen: nur Weckwort
    setTimeout(() => this.hear("Hey kushim, abbrechen", "abbrechen", "cancelled"), 11500);         // verworfen: Abbruch
    turn(13000, "Löse x² minus 5x plus 6 gleich 0.", "Die Lösungen sind 2 und 3.", DEMO_VIEWS[0]);
    turn(24000, "Wie steht der DAX?", "Der DAX liegt bei 19.420 Punkten.", DEMO_VIEWS[1]);
    turn(35000, "Was weiß man über Koffein und Schlaf?", "Ich habe drei Quellen zusammengefasst.", DEMO_VIEWS[2]);
    turn(46000, "Wie ist die Systemauslastung?", "Ich zeige dir den Systemzustand.", DEMO_VIEWS[3]);
    turn(57000, "Mach die Tests grün und plane meinen Dienstag.", "Ich arbeite den Plan ab.", {
      ...DEMO_VIEWS[4], bausteine: [...(DEMO_VIEWS[4].bausteine as unknown[]),
        { typ: "countdown", titel: "Tee zieht", ende: new Date(Date.now() + 4 * 60000).toISOString() }] });
    turn(68000, "Was schreibt Anna, und antworte ihr.", "Hier die Mail und mein Entwurf.", DEMO_VIEWS[5]);
    turn(79000, "Lies mir rechnen.py und gib mir eine Übersicht.", "Zwei Funktionen, neu ist die Prüfung auf leere Eingaben.", DEMO_VIEWS[6]);
    turn(90000, "Zeig mir das Regal in 3D, vorher und nachher.", "Hier ist das Regal, der neue Boden ist hervorgehoben.", DEMO_VIEWS[7]);
    turn(101000, "Zeichne den Grundriss vom Wohnzimmer.", "Hier ist der Grundriss mit Maßen.", DEMO_VIEWS[8]);
    turn(112000, "Bahn oder Auto nach Hamburg?", "Hier der Vergleich.", DEMO_VIEWS[9]);
    turn(123000, "Wie ging die Geschichte des Buchdrucks?", "Hier die wichtigsten Daten.", DEMO_VIEWS[10]);
    turn(134000, "Übersetze mir ein paar Sätze ins Arabische.", "Hier sind die Sätze.", DEMO_VIEWS[11]);
    turn(145000, "Ich will Hauptstädte üben.", "Hier sind Karten und ein kurzes Quiz.", DEMO_VIEWS[12]);
    turn(156000, "Wie backe ich Pfannkuchen?", "Hier die Anleitung Schritt für Schritt.", DEMO_VIEWS[13]);
    turn(167000, "Wie läuft eine Bestellung ab?", "Hier der Ablauf.", DEMO_VIEWS[14]);
    turn(178000, "Zeig mir den Aufbau der Firma.", "Hier das Organigramm.", DEMO_VIEWS[15]);
    turn(189000, "Sammle Ideen für den Urlaub.", "Hier die Mindmap.", DEMO_VIEWS[16]);
    turn(200000, "Zeig mir, wie ein Pendel schwingt.", "Hier ein Pendel mit einem Meter Länge.", DEMO_VIEWS[17]);
    turn(211000, "Wie fliegt ein schräg geworfener Ball?", "Hier der Wurf unter 45 Grad.", DEMO_VIEWS[18]);
    turn(222000, "Wie bewegen sich Teilchen in einem Gas?", "Hier ein Gas mit 60 Teilchen.", DEMO_VIEWS[19]);
    turn(233000, "Wie sieht ein Wassermolekül aus?", "Hier Wasser, gewinkelt mit zwei Bindungen.", TEILCHEN_DEMOS[0]);
    turn(244000, "Zeig mir Ethanol.", "Hier Ethanol; die Bindungen sind aus den Abständen berechnet.", TEILCHEN_DEMOS[1]);
    turn(255000, "Wie ist ein Natriumatom aufgebaut?", "Hier das Schalenmodell von Natrium.", TEILCHEN_DEMOS[2]);
    turn(266000, "Wie sieht ein 2p-Orbital aus?", "Hier das 2p_z-Orbital als Wolke.", TEILCHEN_DEMOS[3]);
    // P5b-Simulationen über ihre id (die Liste wächst an anderer Stelle mit)
    const sim = (id: string) => DEMO_VIEWS.find((v) => v.id === id);
    turn(277000, "Zeig mir ein Doppelpendel.", "Hier ein Doppelpendel, das chaotisch schwingt.", sim("doppelpendel"));
    turn(288000, "Wie entsteht eine stehende Welle?", "Hier zwei Wellen, die gegeneinander laufen.", sim("welle"));
    turn(299000, "Was passiert, wenn sich Planeten gegenseitig anziehen?", "Hier drei Planeten, die sich gegenseitig stören.", sim("anziehung"));
    // P7: eigene Simulationen (geprüfte Ansichten aus der Python-Prüfung), zuletzt dieselbe Ansicht mit stärkerer Dämpfung
    const eigen = "Dafür gibt es kein eingebautes Modell. Hier eine eigene Simulation, nicht geprüft und keine Messung.";
    turn(310000, "Simuliere ein Pendel mit Reibung.", eigen, EIGEN_DEMOS[0]);
    turn(321000, "Wie hängen Räuber und Beute zusammen?", eigen, EIGEN_DEMOS[1]);
    turn(332000, "Zeig mir das Lorenz-System.", eigen, EIGEN_DEMOS[2]);
    turn(343000, "Wie hängt eine Kette aus Federn durch?", eigen, EIGEN_DEMOS[3]);
    turn(354000, "Mach die Reibung beim Pendel stärker.", "Ich habe die Dämpfung auf 0,5 gesetzt.", EIGEN_GEAENDERT);
  }

  send(data: string): void {
    const msg = JSON.parse(data) as { type?: string; token?: string };
    this.sent.push(msg);
    let reply: unknown;
    if (msg.token !== this.token) reply = { ok: false, error: "unauthorized" };
    else if (msg.type === "safety.status") reply = { ok: true, kill: this.kill };
    else if (msg.type === "voice.state") reply = this.voiceReply();                                         // E3: mit wake_count/wake_last
    else if (msg.type && SETUP_TYPES.has(msg.type)) reply = this.setupReply(msg as Record<string, unknown>);   // E3
    else if (msg.type?.startsWith("voice.tuning.")) reply = this.tuningReply(msg as Record<string, unknown>);  // Mikrofon-Schwellen
    else if (msg.type?.startsWith("name.") && this.nameSupported) reply = this.nameReply(msg as Record<string, unknown>);   // Rufname
    else if (msg.type === "transcript.get") {
      const since = (msg as { since?: number }).since ?? 0;
      const entries = this.entries.filter((e) => e.rev > since);                 // since ist eine rev, keine id
      reply = { ok: true, entries, last: Math.max(since, ...entries.map((e) => e.rev)) };
    }
    else if (msg.type === "safety.overview") reply = { ok: true, ...this.overview, kill: this.kill };
    else if (msg.type === "memory.search") {
      const q = ((msg as { query?: string }).query ?? "").toLowerCase();
      reply = { ok: true, facts: this.facts.filter((f) => !this.deleted.includes(f.id) && f.text.toLowerCase().includes(q)) };
    }
    else if (msg.type === "memory.update") {
      const m = msg as { id?: number; text?: string; kind?: string; confirm?: boolean };
      const f = this.facts.find((x) => x.id === m.id);
      if (m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else if (!f) reply = { ok: false, error: "not_found" };
      else { f.text = m.text ?? f.text; f.kind = m.kind ?? f.kind; f.source = "user"; reply = { ok: true, updated: m.id }; }
    }
    else if (msg.type === "memory.delete") {
      const m = msg as { id?: number; confirm?: boolean };
      if (m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else { this.deleted.push(m.id ?? -1); reply = { ok: true, deleted: m.id }; }
    }
    else if (msg.type === "system.stats" && this.system) reply = { ok: true, ...this.system };
    else if (msg.type === "usage.get" && this.usage) reply = { ok: true, ...this.usage };
    else if (msg.type === "stage.get") {
      const since = (msg as { since?: number }).since ?? 0;
      reply = { ok: true, items: this.kill ? [] : this.stage.filter((v) => (v.seq as number) > since), last: this.stageSeq };
    }
    else if (msg.type === "agents.get" && this.agentsSupported) {                    // älterer Dienst: unknown_type (unten)
      const since = (msg as { since?: number }).since ?? 0;
      const agents = this.agents.filter((a) => a.rev > since);                      // since ist eine rev
      const laufend = this.agents.filter((a) => a.status === "laeuft").slice(0, 50).map((a) => a.id);
      reply = { ok: true, lauf: this.agentLauf, agents, last: this.agentRev, laufend };   // last: höchste rev jetzt (0 leer), nicht since
    }
    else if (msg.type === "dashboard.get") reply = { ok: true, ...this.dash };
    else if (msg.type === "claude.folder_list") reply = { ok: true, folders: this.folders.map((n) => ({ name: n, path: `C:/proj/${n}` })) };
    else if (msg.type === "claude.folder_propose") {
      const m = msg as { name?: string; path?: string };
      if (m.path === "C:/Windows") reply = { ok: true, allowed: false, reason: "Dieser Ordner liegt in einem geschützten Bereich (System, AppData, .ssh, .claude)." };
      else { this.folderProposal = { name: m.name ?? "", path: m.path ?? "" }; reply = { ok: true, allowed: true, proposal: "f1", name: m.name, preview: `Claude darf in «${m.path}» arbeiten (Name «${m.name}»)`, expires_in: 120 }; }
    }
    else if (msg.type === "claude.folder_confirm") {
      const m = msg as { proposal?: string; confirm?: boolean };
      if (m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else if (m.proposal !== "f1" || !this.folderProposal) reply = { ok: false, error: "unknown_proposal" };
      else { this.folders.push(this.folderProposal.name); this.folderProposal = null; reply = { ok: true, folders: this.folders.map((n) => ({ name: n, path: "x" })) }; }
    }
    else if (msg.type === "claude.folder_deny") { this.folderProposal = null; reply = { ok: true, denied: true }; }
    else if (msg.type === "claude.folder_remove") {
      const n = (msg as { name?: string }).name ?? "";
      this.folders = this.folders.filter((x) => x !== n);
      reply = { ok: true, folders: this.folders.map((x) => ({ name: x, path: "x" })) };
    }
    else if (msg.type === "feedback.add") {
      const m = msg as { entry?: number; rating?: number };
      if (!this.entries.some((e) => e.id === m.entry && e.reply)) reply = { ok: false, error: "not_found" };   // wie das Backend: nur mit Antwort
      else if (this.rated.has(m.entry ?? -1)) reply = { ok: false, error: "already_rated" };
      else { this.rated.add(m.entry ?? -1); this.ratings.push({ entry: m.entry ?? -1, rating: m.rating ?? 0 }); reply = { ok: true, rated: m.entry, rating: m.rating }; }
    }
    else if (msg.type === "approvals.get") reply = { ok: true, pending: this.pending };
    else if (msg.type === "approvals.decide") {
      const m = msg as { request_id?: string; digest?: string; approve?: boolean; confirm?: boolean };
      const p = this.pending.find((x) => x.request_id === m.request_id);
      if (this.kill) reply = { ok: false, error: "kill" };
      else if (!p) reply = { ok: false, error: "none" };
      else if (m.digest !== p.digest) reply = { ok: false, error: "stale" };
      else if (m.approve && m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else { this.pending = this.pending.filter((x) => x !== p); reply = { ok: true, result: m.approve ? "allow" : "deny" }; }
    }
    else if (msg.type === "werkstatt.get") {
      if (this.kill) this.auftraege = this.auftraege.filter((x) => x.status !== "offen");    // wie das Backend: Notaus verwirft offene
      reply = { ok: true, auftraege: this.kill ? [] : this.auftraege.map((x) => ({ ...x, abnahme: [...x.abnahme] })) };
    }
    else if (msg.type === "werkstatt.decide") {
      const m = msg as { id?: unknown; hash?: unknown; entscheidung?: unknown; confirm?: unknown };
      const x = this.auftraege.find((o) => o.id === m.id);
      if (typeof m.id !== "string" || typeof m.hash !== "string" || (m.entscheidung !== "annehmen" && m.entscheidung !== "ablehnen")) reply = { ok: false, error: "bad_request" };
      else if (!/^[a-z0-9]{8,16}$/.test(m.id)) reply = { ok: false, error: "bad_id" };
      else if (m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else if (this.kill) reply = { ok: false, error: "kill" };
      else if (!x) reply = { ok: false, error: "none" };
      else if (x.status !== "offen") reply = { ok: false, error: "already" };
      else if (m.hash !== x.hash) reply = { ok: false, error: "stale" };
      else if (m.entscheidung === "ablehnen") { this.auftraege = this.auftraege.filter((o) => o !== x); reply = { ok: true, status: "abgelehnt", id: x.id }; }
      else {
        x.status = "angenommen"; this.accepted.push({ ...x });
        const start = this.werkstattStart.gestartet ? { gestartet: true } : { gestartet: false, fehler: this.werkstattStart.fehler ?? "intern" };
        if (start.gestartet) this.laeufe[x.id] = laufDemo({ phase: "plan" });
        reply = { ok: true, status: "angenommen", id: x.id, start };
      }
    }
    else if (msg.type === "werkstatt.status" || msg.type === "werkstatt.abbrechen") {
      const m = msg as { id?: unknown; confirm?: unknown };
      const lauf = typeof m.id === "string" ? this.laeufe[m.id] : undefined;
      if (typeof m.id !== "string") reply = { ok: false, error: "bad_request" };
      else if (!/^[a-z0-9]{8,16}$/.test(m.id)) reply = { ok: false, error: "bad_id" };
      else if (msg.type === "werkstatt.status") reply = lauf ? { ok: true, ...laufWire(m.id, lauf) } : { ok: true, vorhanden: false, laeuft: false };
      else if (m.confirm !== true) reply = { ok: false, error: "confirm_required" };
      else {                                                // wie launch.abbrechen: immer erlaubt, auch bei Notaus
        this.abbrueche.push(m.id);
        if (lauf && !["gemergt", "abgebrochen", "fehler"].includes(lauf.phase)) Object.assign(lauf, { phase: "abgebrochen", grund: "nutzer", aktualisiert: Date.now() / 1000 });
        reply = { ok: true, abgebrochen: lauf !== undefined };
      }
    }
    else if (msg.type === "safety.kill") {                  // wie das Backend: Werkstätten abbrechen, nicht gestartete verfallen
      this.kill = true;
      for (const l of Object.values(this.laeufe)) if (!["gemergt", "abgebrochen", "fehler"].includes(l.phase)) Object.assign(l, { phase: "abgebrochen", grund: "notaus" });
      this.auftraege = this.auftraege.filter((x) => x.status !== "angenommen" || this.laeufe[x.id] !== undefined);
      reply = { ok: true, kill: true };
    }
    else if (msg.type === "safety.resume") reply = { ok: true, kill: (this.kill = false) };
    else reply = { ok: false, error: "unknown_type" };
    queueMicrotask(() => this.onmessage?.({ data: JSON.stringify(reply) }));
  }

  close(): void { this.stopSetupDemo(); this.agentTimers.splice(0).forEach(clearTimeout); queueMicrotask(() => this.onclose?.()); }   // E3: Vorführungs-Intervalle aufräumen
}

/** P7 Stufe 2: ein Vorschlag wie `werkstatt.get` ihn liefert (alle Felder). */
export interface MockAuftrag {
  id: string; titel: string; ziel: string; art: "rezept" | "simulation" | "baustein" | "ansicht" | "sonstiges";
  abnahme: string[]; hash: string; status: "offen" | "angenommen";
}

/** Stand einer Werkstatt im Mock (wie status.json, Zeiten in Unix-Sekunden). */
export interface MockLauf {
  phase: "plan" | "bauen" | "tests" | "testmanager" | "sicherheit" | "vorschau" | "bereit" | "gemergt" | "abgebrochen" | "fehler";
  grund: "" | "notaus" | "nutzer" | "fenster" | "werkstatt";
  gestartet: number; aktualisiert: number; bestanden: number; fehlgeschlagen: number;
}

export function laufDemo(p: { phase?: MockLauf["phase"]; bestanden?: number; fehlgeschlagen?: number; seit?: number; alter?: number } = {}): MockLauf {
  const now = Date.now() / 1000;
  return { phase: p.phase ?? "plan", grund: "", gestartet: now - (p.seit ?? 0), aktualisiert: now - (p.alter ?? 0),
    bestanden: p.bestanden ?? 0, fehlgeschlagen: p.fehlgeschlagen ?? 0 };
}

/** Antwort wie `werkstatt.status` (src/kushim/werkstatt/lauf_api.py). */
function laufWire(id: string, l: MockLauf): Record<string, unknown> {
  const now = Date.now() / 1000;
  return { vorhanden: true, laeuft: !["gemergt", "abgebrochen", "fehler"].includes(l.phase), phase: l.phase, grund: l.grund,
    anzeige: l.phase, branch: `werkstatt/${id}`, gestartet: l.gestartet, aktualisiert: l.aktualisiert,
    alter_s: Math.max(0, now - l.aktualisiert), tests: { bestanden: l.bestanden, fehlgeschlagen: l.fehlgeschlagen } };
}

/** Beispiel-Vorschlag (erfundener Text, nur im Mock; der Hash ist ein fester Platzhalter, im Backend ist es SHA-256 des Textes). */
export function auftragDemo(p: Partial<MockAuftrag> = {}): MockAuftrag {
  return {
    id: "a1b2c3d4e5f6", titel: "Simulation: Doppelstern mit Massenübertrag", art: "simulation",
    ziel: "kushim soll zwei Sterne zeigen, die einander umkreisen, während Masse vom größeren auf den kleineren Stern fließt. "
      + "Weder ein eingebautes Modell noch sim_eigen deckt den Massenübertrag ab. Neues Rezept unter src/kushim/stage/rezepte/ "
      + "und eine passende Darstellung in ui/src/components/stage/.",
    abnahme: ["Die Simulation startet im Fenster und läuft 30 s ohne Abbruch",
      "Die Gesamtmasse bleibt auf 1 % genau erhalten (Anzeige als Kennwert)",
      "Neue Tests in tests/test_rezept_doppelstern.py sind grün, alle bestehenden Tests bleiben grün"],
    hash: "e".repeat(64), status: "offen", ...p,
  };
}

/** Beispiel für den Vermerk „nicht gesprochen“ (vollständig wie transcript.get): eine Antwort mit Stimme, dann eine, deren zwei
 *  Sätze nur als Text kamen. Erfundene Beispieldaten, nur im Mock. */
export function unspokenDemo(now = Date.now() / 1000): MockEntry[] {
  return [
    transcriptEntry({ id: 1, ts: now - 90, heard: "Wie spät ist es?", raw: "Hey kushim, wie spät ist es?", reply: "Es ist zehn nach drei." }),
    transcriptEntry({ id: 2, ts: now - 30, heard: "Wie wird das Wetter morgen?", raw: "Hey kushim, wie wird das Wetter morgen?",
      reply: "Morgen 11 Grad. Ab Nachmittag leichter Regen.", unspoken: 2 }),
  ];
}

/** E2b: Beispiel für `usage.get` (erfundene Werte, nur im Mock), vollständig wie vom Backend: frisch (vor 2 min), veraltet
 *  (vor 3 h, stale) oder nicht verfügbar (keine Statuszeile). Die Fensterbefehle (set_compact usw.) gibt es im Browser nicht:
 *  `windowCommand` tut ohne Tauri nichts, dort schaltet nur die CSS-Klasse. */
export function usageDemo(kind: "frisch" | "alt" | "keine"): Record<string, unknown> {
  const now = Math.floor(Date.now() / 1000);
  if (kind === "keine") {
    return { available: false, model: "", context_pct: null, five_h_pct: null, seven_d_pct: null, cost_usd: null, stand: 0, stale: false };
  }
  if (kind === "alt") {
    return { available: true, model: "Opus", context_pct: 87, five_h_pct: 64, seven_d_pct: null, cost_usd: null, stand: now - 3 * 3600, stale: true };
  }
  return { available: true, model: "Opus", context_pct: 42, five_h_pct: 30, seven_d_pct: 12, cost_usd: null, stand: now - 120, stale: false };
}
// ===== E3 Setup-Assistent (Mock): Schritte, Titel und Folgen des Überspringens wie setup/status.py (plus claude, folder) =====
const SETUP_IDS = ["system", "claude", "audio_voice", "wake_words", "folder", "safety"] as const;
const SETUP_TYPES = new Set(["setup.status", "setup.skip", "setup.reopen", "setup.done", "setup.checks", "audio.devices", "audio.get",
  "audio.set", "voice.level_test", "voice.level_result", "voice.level_apply", "wake.get", "wake.set"]);
const SETUP_TITLES: Record<string, string> = { system: "Systemcheck und Vault", claude: "Claude Code", audio_voice: "Mikrofon und Lautsprecher",
  wake_words: "Wake Words", folder: "Arbeitsordner", safety: "Sicherheit und Notaus" };
const SETUP_SKIPPED: Record<string, string> = {
  system: "Kein Gedächtnis. Notaus und Sicherheitsregeln gelten weiter.",
  claude: "Ohne Claude Code bekommt kushim keine Antworten.",
  audio_voice: "Es gelten die Windows-Standardgeräte und die Standard-Pegel.",
  wake_words: "Es gelten die Standard-Wörter aus der Vorlage.",
  folder: "Claude arbeitet nur in Ordnern, die schon freigegeben sind.",
  safety: "Der Notaus wirkt trotzdem.",
};
// ===== Ende E3 =====

/** Beispiel-Ansichten für die Vorführung (erfundene Beispielwerte, nur im Mock). */
export const DEMO_VIEWS: Record<string, unknown>[] = [
  { id: "mathe-1", art: "rechnung", titel: "Quadratische Gleichung", bausteine: [
    { typ: "formel", tex: "x^2 - 5x + 6 = 0" },
    { typ: "schritte", schritte: [
      { text: "Mitternachtsformel mit a = 1, b = -5, c = 6", tex: "x_{1,2} = \\frac{5 \\pm \\sqrt{25 - 24}}{2}" },
      { text: "Wurzel ausrechnen", tex: "x_{1,2} = \\frac{5 \\pm 1}{2}" },
      { text: "Beide Lösungen", tex: "x_1 = 3,\\quad x_2 = 2" } ] },
    { typ: "ergebnis", tex: "x \\in \\{2,\\, 3\\}" } ] },
  { id: "dax", art: "markt", titel: "DAX heute (Beispielwerte)", stand: "12.11.2026 14:05", bausteine: [
    { typ: "kennzahlen", werte: [
      { name: "DAX", wert: 19420.5, einheit: "Pkt", aenderung: "+0,8 %", richtung: "auf" },
      { name: "MDAX", wert: 26110, einheit: "Pkt", aenderung: "-0,3 %", richtung: "ab" },
      { name: "Euro in Dollar", wert: 1.0721, aenderung: "±0,0 %", richtung: "gleich" } ] },
    { typ: "diagramm", form: "linie", x_titel: "Uhrzeit", y_titel: "Punkte", reihen: [
      { name: "DAX", punkte: [["09:00", 19260], ["10:00", 19310], ["11:00", 19280], ["12:00", 19350], ["13:00", 19390], ["14:00", 19420.5]] } ] },
    { typ: "tabelle", spalten: ["Titel", "Kurs", "Änderung"], zeilen: [["SAP", 231.4, "+1,9 %"], ["Siemens", 188, "+0,6 %"], ["BASF", 44.1, "-1,2 %"]] } ] },
  { id: "koffein", art: "recherche", titel: "Koffein und Schlaf", bausteine: [
    { typ: "text", absaetze: ["Kurz: Koffein am Nachmittag kann den Schlaf verkürzen; wie stark, ist von Mensch zu Mensch verschieden."] },
    { typ: "aussagen", aussagen: [
      { text: "Koffein wirkt mehrere Stunden nach.", quellen: [1, 2] },
      { text: "Später Konsum verkürzt bei vielen die Schlafdauer.", quellen: [1, 3] } ] },
    { typ: "widerspruch", aussagen: [{ text: "Wie viele Stunden Abstand nötig sind, geben die Quellen unterschiedlich an.", quellen: [2, 3] }] },
    { typ: "quellen", quellen: [
      { nr: 1, titel: "Übersichtsarbeit (Beispiel)", adresse: "beispiel.org/schlaf" },
      { nr: 2, titel: "Ratgeber (Beispiel)", adresse: "beispiel.org/koffein" },
      { nr: 3, titel: "Studie (Beispiel)" } ] } ] },
  { id: "system", art: "antwort", titel: "Systemzustand", bausteine: [{ typ: "systemzustand" }] },
  { id: "auftrag", art: "auftrag", titel: "Tests grün machen (Beispiel)", bausteine: [
    { typ: "fortschritt", hinweis: "Zwei Tests sind noch rot.", schritte: [
      { text: "Tests laufen lassen", zustand: "fertig" }, { text: "Ursache im Schema finden", zustand: "fertig" },
      { text: "Fehler beheben", zustand: "laeuft" }, { text: "Alte Ausgabe löschen", zustand: "fehler" },
      { text: "Committen", zustand: "offen" } ] },
    { typ: "zeitplan", tag: "Dienstag, 17. November", termine: [
      { von: "09:00", bis: "10:00", titel: "Team-Runde", ort: "Büro" }, { von: "09:30", bis: "11:00", titel: "Zahnarzt", ort: "" },
      { von: "13:00", bis: "14:30", titel: "Projektplanung", ort: "Video" } ] },
    { typ: "aufgaben", punkte: [{ text: "Milch kaufen", erledigt: true }, { text: "Paket abholen", erledigt: false }] } ] },
  { id: "mail", art: "mail", titel: "Mail von Anna (Beispiel)", bausteine: [
    { typ: "mail", von: "Anna Beispiel <anna@beispiel.org>", an: "", betreff: "Treffen am Dienstag", datum: "12.11.2026 09:14",
      zusammenfassung: "Anna fragt, ob das Treffen am Dienstag um 13 Uhr passt.",
      absaetze: ["Hallo,", "passt dir Dienstag um 13 Uhr für die Projektplanung? Ich würde den Raum buchen.", "Viele Grüße, Anna"] },
    { typ: "mail-entwurf", an: "anna@beispiel.org", cc: "", betreff: "Re: Treffen am Dienstag",
      absaetze: ["Hallo Anna,", "Dienstag um 13 Uhr passt. Bitte buch den Raum.", "Viele Grüße"] } ] },
  { id: "datei", art: "dokument", titel: "Übersicht: rechnen.py (Beispiel)", bausteine: [
    { typ: "text", absaetze: ["Die Datei hat zwei Funktionen: eine rechnet, eine formatiert. Neu gegenüber gestern ist nur die Prüfung auf leere Eingaben."] },
    { typ: "dokument", name: "src/rechnen.py", ausschnitt: "Zeilen 1 bis 12", gliederung: ["rechne(a, b)", "formatiere(wert)"], zeilen: [
      "def rechne(a, b):", "    if a is None or b is None:", "        return 0", "    return max(a, b)", "",
      "def formatiere(wert):", "    return f\"{wert:.2f}\"", "", "if __name__ == \"__main__\":", "    print(formatiere(rechne(2, 3)))" ] },
    { typ: "aenderung", name: "src/rechnen.py", zusammenfassung: "Leere Eingaben liefern jetzt 0 statt eines Fehlers.", bloecke: [
      { kopf: "rechne", zeilen: [
        { art: "gleich", text: "def rechne(a, b):" }, { art: "neu", text: "    if a is None or b is None:" },
        { art: "neu", text: "        return 0" }, { art: "weg", text: "    return a + b" }, { art: "neu", text: "    return max(a, b)" } ] } ] } ] },
  { id: "regal", art: "modell", titel: "Regal, vorher und nachher (Beispiel)", bausteine: [
    { typ: "szene3d", einheit: "cm", hervorheben: ["Boden 4", "Boden 3"], beschriftungen: [{ objekt: "Boden 4", text: "neu: oberster Boden" }, { objekt: "Rückwand", text: "neu: stabilisiert" }], szenen: [
      { name: "vorher", objekte: [
        { form: "box", name: "Seite links", masse: [2, 180, 30], position: [-39, 90, 0], drehung: [0, 0, 0], farbe: "text" },
        { form: "box", name: "Seite rechts", masse: [2, 180, 30], position: [39, 90, 0], drehung: [0, 0, 0], farbe: "text" },
        { form: "box", name: "Boden 1", masse: [76, 2, 30], position: [0, 2, 0], drehung: [0, 0, 0], farbe: "amber" },
        { form: "box", name: "Boden 2", masse: [76, 2, 30], position: [0, 60, 0], drehung: [0, 0, 0], farbe: "amber" },
        { form: "box", name: "Boden 3", masse: [76, 2, 30], position: [0, 118, 0], drehung: [0, 0, 0], farbe: "amber" } ] },
      { name: "nachher", objekte: [
        { form: "box", name: "Seite links", masse: [2, 180, 30], position: [-39, 90, 0], drehung: [0, 0, 0], farbe: "text" },
        { form: "box", name: "Seite rechts", masse: [2, 180, 30], position: [39, 90, 0], drehung: [0, 0, 0], farbe: "text" },
        { form: "box", name: "Boden 1", masse: [76, 2, 30], position: [0, 2, 0], drehung: [0, 0, 0], farbe: "amber" },
        { form: "box", name: "Boden 2", masse: [76, 2, 30], position: [0, 60, 0], drehung: [0, 0, 0], farbe: "amber" },
        { form: "box", name: "Boden 3", masse: [76, 2, 30], position: [0, 130, 0], drehung: [0, 0, 0], farbe: "amber" },
        { form: "box", name: "Boden 4", masse: [76, 2, 30], position: [0, 178, 0], drehung: [0, 0, 0], farbe: "arc" },
        { form: "box", name: "Rückwand", masse: [76, 176, 1], position: [0, 90, -15], drehung: [0, 0, 0], farbe: "gedaempft" } ] } ] } ] },
  { id: "grundriss", art: "plan", titel: "Grundriss Wohnzimmer (Beispiel)", bausteine: [
    { typ: "plan2d", einheit: "cm", ebenen: ["Wände", "Möbel", "Maße"], elemente: [
      { art: "rechteck", ebene: "Wände", x: 0, y: 0, b: 500, h: 400 },
      { art: "linie", ebene: "Wände", von: [200, 0], bis: [200, 120] },
      { art: "bogen", ebene: "Wände", x: 200, y: 0, r: 90, von: 0, bis: 90 },
      { art: "rechteck", ebene: "Möbel", x: 30, y: 250, b: 200, h: 90 },
      { art: "kreis", ebene: "Möbel", x: 380, y: 200, r: 55 },
      { art: "text", ebene: "Möbel", x: 60, y: 285, text: "Sofa" },
      { art: "text", ebene: "Möbel", x: 345, y: 195, text: "Tisch" },
      { art: "mass", ebene: "Maße", von: [0, -30], bis: [500, -30] },
      { art: "mass", ebene: "Maße", von: [530, 0], bis: [530, 400], text: "4 m (Wunsch)" } ] } ] },
  // P6a: Vergleich, Zeitstrahl, Gegenüberstellung, Lernkarten, Quiz, Anleitung (vollständig wie nach der Backend-Prüfung)
  { id: "vergleich", art: "antwort", titel: "Bahn oder Auto nach Hamburg (Beispiel)", bausteine: [
    { typ: "vergleich", optionen: ["Bahn", "Auto", "Fernbus"], kriterien: [
      { name: "Fahrzeit", werte: ["3:40 h", "4:50 h", "6:10 h"] },
      { name: "Kosten in Euro", werte: [59.9, 92, 24.99] },
      { name: "Arbeiten unterwegs", werte: ["gut", "nein", "eingeschränkt"] } ],
      vorteile: [["schnell", "arbeiten möglich"], ["flexibel vor Ort"], ["günstig"]],
      nachteile: [["Verspätungen möglich"], ["Stau", "Parkplatzsuche"], []],
      fazit: "Für eine Tagesreise allein ist die Bahn am bequemsten." } ] },
  { id: "zeitstrahl", art: "recherche", titel: "Geschichte des Buchdrucks (Beispiel)", bausteine: [
    { typ: "zeitstrahl", einheit: "Jahren nach Christus", ereignisse: [
      { zeit: "um 1450", titel: "Gutenberg druckt mit beweglichen Lettern", text: "In Mainz entsteht ein Verfahren mit Metall-Lettern." },
      { zeit: "1455", titel: "Gutenberg-Bibel fertig", text: "" },
      { zeit: "1501", titel: "Ende der Inkunabelzeit", text: "Frühdrucke bis 1500 heißen Inkunabeln." },
      { zeit: "1811", titel: "Schnellpresse von Koenig", text: "Dampfbetrieben, viel schneller als die Handpresse." } ] } ] },
  { id: "uebersetzung", art: "antwort", titel: "Sätze für die Reise (Beispiel)", bausteine: [
    { typ: "gegenueber", sprachen: ["Deutsch", "Arabisch"], paare: [
      { original: "Guten Morgen", uebersetzung: "صباح الخير" },
      { original: "Danke", uebersetzung: "شكرا" },
      { original: "Wo ist der Bahnhof?", uebersetzung: "أين محطة القطار؟" } ] } ] },
  { id: "lernen", art: "lernen", titel: "Hauptstädte üben (Beispiel)", bausteine: [
    { typ: "lernkarten", karten: [
      { frage: "Hauptstadt von Portugal?", antwort: "Lissabon" },
      { frage: "Hauptstadt von Kanada?", antwort: "Ottawa" },
      { frage: "Hauptstadt von Australien?", antwort: "Canberra" } ] },
    { typ: "quiz", fragen: [
      { frage: "Welche Stadt ist die Hauptstadt der Schweiz?", optionen: ["Zürich", "Bern", "Genf"], richtig: 1,
        erklaerung: "Bern ist Bundesstadt und Sitz der Regierung." },
      { frage: "Welcher Fluss fließt durch Wien?", optionen: ["Donau", "Rhein", "Elbe", "Moldau"], richtig: 0, erklaerung: "" } ] } ] },
  { id: "anleitung", art: "lernen", titel: "Pfannkuchen backen (Beispiel)", bausteine: [
    { typ: "anleitung", aktuell: 0, schritte: [
      { titel: "Zutaten bereitstellen", text: "250 g Mehl, 3 Eier, 500 ml Milch, eine Prise Salz.", sekunden: 0 },
      { titel: "Teig rühren", text: "Alles glatt rühren, bis keine Klümpchen mehr da sind.", sekunden: 0 },
      { titel: "Teig ruhen lassen", text: "Den Teig abgedeckt ruhen lassen.", sekunden: 300 },
      { titel: "Ausbacken", text: "Wenig Fett in die Pfanne, je Seite etwa eine Minute.", sekunden: 60 } ] } ] },
  // P6b: Diagramme (Ablauf mit Entscheidung und Rückweg, Organigramm, Mindmap), vollständig wie nach der Backend-Prüfung
  { id: "ablauf", art: "netz", titel: "Bestellung bearbeiten (Beispiel)", bausteine: [
    { typ: "netz", form: "ablauf", knoten: [
      { id: "s", text: "Bestellung eingegangen", art: "start" },
      { id: "p", text: "Ware auf Lager?", art: "entscheidung" },
      { id: "v", text: "Ware versenden", art: "schritt" },
      { id: "n", text: "Ware nachbestellen", art: "schritt" },
      { id: "w", text: "Lieferung abwarten", art: "" },
      { id: "r", text: "Rechnung schicken", art: "schritt" },
      { id: "e", text: "Fertig", art: "ende" } ],
    kanten: [
      { von: "s", bis: "p", text: "" }, { von: "p", bis: "v", text: "ja" }, { von: "p", bis: "n", text: "nein" },
      { von: "n", bis: "w", text: "" }, { von: "w", bis: "p", text: "erneut prüfen" },
      { von: "v", bis: "r", text: "" }, { von: "r", bis: "e", text: "" } ] } ] },
  { id: "organigramm", art: "netz", titel: "Aufbau der Firma (Beispiel)", bausteine: [
    { typ: "netz", form: "baum", knoten: [
      { id: "gf", text: "Geschäftsführung", art: "" }, { id: "ve", text: "Vertrieb", art: "" }, { id: "en", text: "Entwicklung", art: "" },
      { id: "vw", text: "Verwaltung", art: "" }, { id: "in", text: "Innendienst", art: "" }, { id: "au", text: "Außendienst", art: "" },
      { id: "so", text: "Software", art: "" }, { id: "hw", text: "Hardware", art: "" }, { id: "te", text: "Test und Qualität", art: "" },
      { id: "pe", text: "Personal", art: "" }, { id: "bu", text: "Buchhaltung", art: "" } ],
    kanten: [
      { von: "gf", bis: "ve", text: "" }, { von: "gf", bis: "en", text: "" }, { von: "gf", bis: "vw", text: "" },
      { von: "ve", bis: "in", text: "" }, { von: "ve", bis: "au", text: "" },
      { von: "en", bis: "so", text: "" }, { von: "en", bis: "hw", text: "" }, { von: "en", bis: "te", text: "" },
      { von: "vw", bis: "pe", text: "" }, { von: "vw", bis: "bu", text: "" } ] } ] },
  { id: "mindmap", art: "netz", titel: "Urlaub planen (Beispiel)", bausteine: [
    { typ: "netz", form: "mindmap", knoten: [
      { id: "u", text: "Urlaub planen", art: "" },
      { id: "z", text: "Reiseziel", art: "" }, { id: "z1", text: "Strand", art: "" }, { id: "z2", text: "Berge", art: "" },
      { id: "b", text: "Budget", art: "" }, { id: "b1", text: "Flug", art: "" }, { id: "b2", text: "Unterkunft", art: "" },
      { id: "p", text: "Packliste", art: "" }, { id: "p1", text: "Kleidung", art: "" }, { id: "p2", text: "Ausweis und Karten", art: "" },
      { id: "t", text: "Termine", art: "" }, { id: "t1", text: "Urlaubsantrag", art: "" } ],
    kanten: [
      { von: "u", bis: "z", text: "" }, { von: "z", bis: "z1", text: "" }, { von: "z", bis: "z2", text: "" },
      { von: "u", bis: "b", text: "" }, { von: "b", bis: "b1", text: "" }, { von: "b", bis: "b2", text: "" },
      { von: "u", bis: "p", text: "" }, { von: "p", bis: "p1", text: "" }, { von: "p", bis: "p2", text: "" },
      { von: "u", bis: "t", text: "" }, { von: "t", bis: "t1", text: "" } ] } ] },
  // P5a: Simulationen (Pendel, Wurf, Gas), genau wie nach der Backend-Prüfung: alle Felder mit Standardwerten, stand "" und schliessen false
  { id: "pendel", art: "simulation", titel: "Pendel, 1 m (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "pendel", parameter: { laenge: 1, winkel: 30, anfangsgeschwindigkeit: 0, daempfung: 0, g: 9.81 },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "Ein Fadenpendel ohne Reibung, losgelassen bei 30 Grad." } ] },
  { id: "wurf", art: "simulation", titel: "Schräger Wurf (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "wurf", parameter: { geschwindigkeit: 20, winkel: 45, hoehe: 1.5, g: 9.81, luftwiderstand: 0 },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "Ein Ball, aus 1,5 m Höhe mit 20 m/s unter 45 Grad geworfen, ohne Luftwiderstand." } ] },
  { id: "gas", art: "simulation", titel: "Gas im Kasten (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "gas",
      parameter: { anzahl: 60, kasten: [100, 60], radius: 1.5, geschwindigkeit: 0.5, schwerkraft: 0, stoesse: true, startwert: 7 },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "60 gleich schnelle Teilchen stoßen sich; die Geschwindigkeiten verteilen sich mit der Zeit." } ] },
  // P5b: Doppelpendel, stehende Welle, Umlauf mit Anziehung; genau wie nach der Backend-Prüfung (routine/p5b-schema, validate(view) == view)
  { id: "doppelpendel", art: "simulation", titel: "Doppelpendel (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "doppelpendel",
      parameter: { laenge1: 1, laenge2: 1, masse1: 1, masse2: 1, winkel1: 120, winkel2: -10, g: 9.81, daempfung: 0 },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "Zwei gleich lange Arme mit gleichen Massen, oben bei 120 Grad und unten bei -10 Grad losgelassen, ohne Reibung." } ] },
  { id: "welle", art: "simulation", titel: "Stehende Welle (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "welle",
      parameter: { wellen: [
        { amplitude: 1, wellenlaenge: 2, frequenz: 0.5, phase: 0, richtung: "rechts" },
        { amplitude: 1, wellenlaenge: 2, frequenz: 0.5, phase: 0, richtung: "links" } ], bereich: 0 },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "Zwei gleiche Wellen laufen gegeneinander. Zusammen entsteht eine stehende Welle: Manche Stellen bewegen sich nie." } ] },
  { id: "anziehung", art: "simulation", titel: "Drei Planeten, die sich anziehen (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "simulation", modell: "umlauf",
      parameter: { zentralmasse: 1, koerper: [
        { name: "Innen", abstand: 1, exzentrizitaet: 0, phase: 0, masse: 0.001, farbe: "arc" },
        { name: "Mitte", abstand: 1.6, exzentrizitaet: 0.05, phase: 120, masse: 0.003, farbe: "amber" },
        { name: "Außen", abstand: 2.5, exzentrizitaet: 0.1, phase: 240, masse: 0.001, farbe: "ok" } ], anziehung: true },
      laufzeit: 30, tempo: 0, spur: true, beschreibung: "Ein sonnenähnlicher Stern in der Mitte und drei Planeten mit einigen Jupitermassen. Die Planeten stören ihre Bahnen gegenseitig." } ] },
];

/** P5b: Teilchen (Wasser mit Bindungen, Ethanol ohne Bindungen, Natrium-Atom, Orbital 2p_z), genau wie nach der Backend-Prüfung:
 *  alle Felder mit Standardwerten, stand "" und schliessen false. Eigene Liste, damit die Zählung der übrigen Beispiele gleich bleibt;
 *  die Vorführung zeigt sie nach den übrigen Beispielen. Lagen in Ångström. */
export const TEILCHEN_DEMOS: Record<string, unknown>[] = [
  { id: "wasser", art: "teilchen", titel: "Wasser (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "teilchen", form: "molekuel", name: "Wasser", atome: [
      { element: "O", position: [0, 0, 0.1173] },
      { element: "H", position: [0, 0.7572, -0.4692] },
      { element: "H", position: [0, -0.7572, -0.4692] } ],
      bindungen: [{ von: 0, bis: 1, ordnung: 1 }, { von: 0, bis: 2, ordnung: 1 }],
      beschriftungen: [{ atom: 0, text: "Sauerstoff, leicht negativ" }], darstellung: "kugel-stab" } ] },
  { id: "ethanol", art: "teilchen", titel: "Ethanol (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "teilchen", form: "molekuel", name: "Ethanol", atome: [
      { element: "C", position: [1.1879, -0.3829, 0] },
      { element: "C", position: [0, 0.5526, 0] },
      { element: "O", position: [-1.1867, -0.2472, 0] },
      { element: "H", position: [2.0939, 0.2191, 0] },
      { element: "H", position: [1.1757, -1.0213, 0.8812] },
      { element: "H", position: [1.1757, -1.0213, -0.8812] },
      { element: "H", position: [0.0258, 1.1997, 0.8794] },
      { element: "H", position: [0.0258, 1.1997, -0.8794] },
      { element: "H", position: [-1.9447, 0.3544, 0] } ],
      bindungen: [], beschriftungen: [], darstellung: "kugel-stab" } ] },
  { id: "natrium", art: "teilchen", titel: "Natrium-Atom (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "teilchen", form: "atom", element: "Na", neutronen: 12, ladung: 0, schalen: [2, 8, 1] } ] },
  { id: "orbital-2pz", art: "teilchen", titel: "Orbital 2p_z (Beispiel)", stand: "", schliessen: false, bausteine: [
    { typ: "teilchen", form: "orbital", orbital: "2p_z", punkte: 2500, startwert: 1 } ] },
];

/** P7: eigene Simulationen (Pendel mit Reibung, Räuber und Beute, Lorenz, Federkette), genau wie nach der Backend-Prüfung. Die Datei
 *  `fixtures/eigen_ansichten.json` ist mit `schema.validate` erzeugt; `tests/test_ui_eigen_fixture.py` prüft, dass die zweite
 *  Prüfung sie unverändert lässt. Eigene Liste, damit die Zählung der übrigen Beispiele gleich bleibt. */
export const EIGEN_DEMOS: Record<string, unknown>[] = EIGEN_FIXTURE.ansichten as Record<string, unknown>[];
/** Dieselbe Ansicht wie `eigen-pendel` (gleiche id), nur mit Dämpfung d 0,5 statt 0,2: zeigt „d: 0,2 → 0,5“. */
export const EIGEN_GEAENDERT: Record<string, unknown> = EIGEN_FIXTURE.geaendert as Record<string, unknown>;
