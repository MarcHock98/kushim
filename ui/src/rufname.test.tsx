import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import {
  CHECK_DELAY_MS, HEAR_NO_NAME, HEAR_NO_VOICE, hearOld, LOADING, LOCKED, NameBlock, NameBox, nameError, OFFLINE, OLD_SERVICE, parseCheck,
  RESET_DONE, RESTART_NOTE, SAME, SAVED, UNREADABLE,
} from "./components/NameSetting";
import { SetupHost } from "./components/SetupWizard";
import { ApiClient, type ApiReply } from "./lib/api";
import { idleLabel, STATE_VIEW, stateLabel } from "./lib/avatarState";
import { MockSocket, transcriptEntry } from "./lib/mock";
import { cleanName, DEFAULT_HINT, parseNameGet, parseNameSet, RufnameContext, useRufnameState, type Rufname } from "./lib/rufname";

/** Rufname: Mock nach dem Vertrag, Namensblock (Einrichtung und Kasten in der Sicherheit), die vier Stellen mit dem Namen. */

const TOKEN = "t".repeat(43);
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); history.replaceState(null, "", "/"); });

type Sock = { current?: MockSocket };
type Msg = Record<string, unknown> & { type: string };
const sent = (s: Sock, type?: string) => (s.current!.sent as Msg[]).filter((m) => !type || m.type === type);
const click = async (el: HTMLElement) => { await act(async () => { fireEvent.click(el); }); };
const type = async (el: HTMLElement, value: string) => { await act(async () => { fireEvent.change(el, { target: { value } }); }); };
const voiceOn = (m: MockSocket) => { m.voice = { active: true, state: "idle", level: 0 }; };
const nova = (m: MockSocket) => { m.applyName("Nova"); m.serviceName = "Nova"; voiceOn(m); };
const NOVA_IDLE = idleLabel("hey nova");

/** Ein Client je Mock (der Mock meldet „offen“ nur einmal, gleich nach dem Anlegen). */
const clients = new WeakMap<MockSocket, Promise<ApiClient>>();
async function call(m: MockSocket, t: string, data: Record<string, unknown> = {}): Promise<Record<string, unknown>> {
  if (!clients.has(m)) {
    const c = new ApiClient({ port: 5000, token: TOKEN }, () => m);
    clients.set(m, c.connect().then(() => c));
  }
  const r: ApiReply = await (await clients.get(m)!).call(t, data);
  return r as Record<string, unknown>;
}

/* ----- Bausteine ohne Fenster ----- */

describe("Rufname: Texte und Prüfung der Antworten", () => {
  it("jeder Fehlercode hat einen festen deutschen Satz", () => {
    const want: Record<string, string> = {
      bad_chars: "Nur die Buchstaben A bis Z, ohne Umlaute, Ziffern und Zeichen.",
      too_short: "Zu kurz: mindestens 3 Buchstaben.",
      too_long: "Zu lang: höchstens 12 Buchstaben.",
      one_word: "Nur ein Wort, ohne Leerzeichen.",
      blocked: "Dieser Name ist gesperrt, weil er wie ein Befehl klingt. Wähle einen anderen.",
      too_many_words: "Mit diesem Namen wären es zu viele Wake Words. Entferne erst eigene Wörter (Einrichtung, Name und Wake Words).",
      confirm_required: "Die Bestätigung fehlte. Nichts wurde geändert. Versuch es noch einmal.",
      kill: "Notaus ist aktiv. Nichts wurde geändert.",
      broken_file: "wakewords.toml ist fehlerhaft und wurde nicht überschrieben. Prüfe die Datei, dann versuch es noch einmal.",
      not_saved: "Speichern hat nicht geklappt: wakewords.toml ließ sich nicht schreiben. Nichts wurde geändert.",
      offline: OFFLINE, timeout: OFFLINE, unknown_type: OLD_SERVICE,
      "<b>was</b>": "Das hat nicht geklappt. Nichts wurde geändert.",
    };
    for (const [code, text] of Object.entries(want)) expect(nameError(code), code).toBe(text);
    expect(OFFLINE).toBe("Keine Verbindung zu kushim. Nichts wurde geändert.");
    expect(SAVED).toBe("Gespeichert. Gilt ab dem nächsten Start von kushim.");
  });

  it("Ruhetext: Standard unverändert, sonst mit dem Wake Word; andere Zustände bleiben", () => {
    expect(STATE_VIEW.idle.label).toBe("Bereit. Sag „hey kushim“.");
    expect(stateLabel("idle", DEFAULT_HINT)).toBe(STATE_VIEW.idle.label);
    expect(stateLabel("idle", "hey nova")).toBe("Bereit. Sag „hey nova“.");
    for (const s of ["listening", "thinking", "speaking", "asking", "alarm", "halted", "offline"] as const) {
      expect(stateLabel(s, "hey nova")).toBe(STATE_VIEW[s].label);
    }
  });

  it("Namen aus Antworten: nur Text, Steuer- und Richtungszeichen fallen weg, Länge begrenzt, kein Text: null", () => {
    expect(cleanName("No‮va\n")).toBe("Nova");
    expect(cleanName("<b>Nova</b>")).toBe("<b>Nova</b>");
    expect(cleanName("x".repeat(100))).toHaveLength(24);
    for (const bad of [null, 3, {}, "", "  ", "​"]) expect(cleanName(bad)).toBeNull();
    expect(parseNameGet({ ok: true, name: 7 })).toBeNull();
    expect(parseNameGet({ ok: false, error: "x" })).toBeNull();
    expect(parseNameGet({ ok: true, name: "Nova", default: false })).toEqual({ saved: "Nova", isDefault: false, hint: "hey nova", words: null });
    expect(parseNameSet({ ok: true, words: [{ phrase: "hi nova", enabled: true }, { phrase: "nova", enabled: false }, null] }, "Nova"))
      .toEqual({ saved: "Nova", isDefault: false, hint: "hi nova", words: ["hi nova"] });
  });

  it("name.check: Vorschau prüfen, kaputte Einträge fallen weg, Fehler als fester Text", () => {
    const r = parseCheck({ ok: true, add: [{ phrase: "hey nova", enabled: true }, { phrase: 5, enabled: true }, "x", { phrase: "nova", enabled: "ja" }],
      remove: ["kushim", 3, null], keep: "jarvis", warn: ["short"] });
    expect(r).toEqual({ ok: true, plan: { add: [{ phrase: "hey nova", enabled: true }, { phrase: "nova", enabled: false }], remove: ["kushim"], keep: [], short: true } });
    expect(parseCheck({ ok: false, error: "blocked" })).toEqual({ ok: false, why: nameError("blocked") });
  });
});

describe("Mock nach dem Vertrag", () => {
  it("name.get, name.check (nur lesen) mit Vorschau, name.set mit confirm, name.reset, voice.state.rufname", async () => {
    const m = new MockSocket("ws://127.0.0.1:5000", TOKEN);
    m.words = [...m.words, { phrase: "jarvis", enabled: true }];
    expect(await call(m, "name.get")).toEqual({ ok: true, name: "kushim", default: true, hint: "hey kushim" });
    expect(await call(m, "name.check", { name: "Nova" })).toEqual({ ok: true, name: "Nova",
      add: [{ phrase: "hey nova", enabled: true }, { phrase: "hallo nova", enabled: true }, { phrase: "hi nova", enabled: true }, { phrase: "nova", enabled: false }],
      remove: ["hey kushim", "kushim", "kush", "hallo kush", "hi kushim", "kushi"], keep: ["jarvis"], warn: ["short"] });
    expect(m.rufname).toBe("kushim");                                                     // check ändert nichts
    expect((await call(m, "name.check", { name: "Athena" })).warn).toEqual([]);
    for (const [name, error] of [["No va", "one_word"], ["Nö", "bad_chars"], ["N0va", "bad_chars"], ["ab", "too_short"],
      ["abcdefghijklm", "too_long"], ["Stopp", "blocked"], ["notaus", "blocked"], ["System", "blocked"], ["claude", "blocked"]]) {
      expect(await call(m, "name.check", { name }), name).toEqual({ ok: false, error });
    }
    expect(await call(m, "name.set", { name: "Nova" })).toEqual({ ok: false, error: "confirm_required" });
    const set = await call(m, "name.set", { name: "Nova", confirm: true });
    expect(set).toMatchObject({ ok: true, name: "Nova", hint: "jarvis", restart_needed: true, backup: true });
    expect(set.words as unknown[]).toHaveLength(5);
    expect(await call(m, "name.get")).toEqual({ ok: true, name: "Nova", default: false, hint: "jarvis" });
    expect(await call(m, "voice.state")).not.toHaveProperty("rufname");                   // ohne laufenden Dienst kein Name
    voiceOn(m);
    expect(await call(m, "voice.state")).toMatchObject({ rufname: "kushim" });            // der Dienst hat noch den alten geladen
    m.kill = true;
    expect(await call(m, "name.reset", { confirm: true })).toEqual({ ok: false, error: "kill" });
    m.kill = false;
    expect(await call(m, "name.reset", { confirm: true })).toMatchObject({ ok: true, name: "kushim", hint: "jarvis" });
    m.nameSupported = false;
    expect(await call(m, "name.get")).toEqual({ ok: false, error: "unknown_type" });
  });

  it("zu viele Wake Words und abgelehnte Speicherung", async () => {
    const m = new MockSocket("ws://127.0.0.1:5000", TOKEN);
    m.words = ["eins", "zwei", "drei", "vier", "fuenf", "sechs", "sieben", "acht", "neun", "zehn"].map((phrase) => ({ phrase, enabled: true }));
    expect(await call(m, "name.check", { name: "Athena" })).toEqual({ ok: false, error: "too_many_words" });
    m.words = m.words.slice(0, 2);
    m.nameFail = "not_saved";
    expect(await call(m, "name.set", { name: "Athena", confirm: true })).toEqual({ ok: false, error: "not_saved" });
    expect(m.rufname).toBe("kushim");
  });

  it("?mock&name=Nova: Dienst läuft mit Nova; ?mock&name=Nova&alt: gespeichert Nova, Dienst noch mit kushim; Unbrauchbares bleibt kushim", async () => {
    history.replaceState(null, "", "/?mock&name=Nova");
    let m = new MockSocket("ws://127.0.0.1:5000", TOKEN);
    expect(await call(m, "name.get")).toEqual({ ok: true, name: "Nova", default: false, hint: "hey nova" });
    expect(await call(m, "voice.state")).toMatchObject({ active: true, rufname: "Nova" });
    history.replaceState(null, "", "/?mock&name=Nova&alt");
    m = new MockSocket("ws://127.0.0.1:5000", TOKEN);
    expect(await call(m, "name.get")).toMatchObject({ name: "Nova" });
    expect(await call(m, "voice.state")).toMatchObject({ active: true, rufname: "kushim" });
    history.replaceState(null, "", "/?mock&name=<b>x</b>");
    m = new MockSocket("ws://127.0.0.1:5000", TOKEN);
    expect(await call(m, "name.get")).toMatchObject({ name: "kushim" });
  });
});

/* ----- Kasten „Name“ allein (mit dem gemeinsamen Zustand) ----- */

async function box(prep?: (m: MockSocket) => void, opts: { kill?: boolean; connected?: boolean } = {}) {
  const sock: Sock = {};
  const client = new ApiClient({ port: 5000, token: TOKEN }, (u) => { sock.current = new MockSocket(u, TOKEN); prep?.(sock.current); return sock.current; });
  await client.connect();
  const ref = { current: client };
  function Wrap({ kill = opts.kill ?? false, connected = opts.connected ?? true }: { kill?: boolean; connected?: boolean }) {
    const rn = useRufnameState(ref, connected, null);
    return <RufnameContext.Provider value={rn}><NameBox client={ref} connected={connected} kill={kill} /></RufnameContext.Provider>;
  }
  const r = render(<Wrap />);
  return { sock, rerender: (p: { kill?: boolean; connected?: boolean }) => r.rerender(<Wrap {...p} />), unmount: r.unmount };
}
const field = () => screen.getByRole("textbox", { name: "Name" });
const saveBtn = () => screen.getByRole("button", { name: "Name übernehmen" });
const resetBtn = () => screen.getByRole("button", { name: "Zurück zu kushim" });

describe("Kasten „Name“: Prüfen beim Tippen (entprellt)", () => {
  it("erst nach der Pause ein name.check für den letzten Stand; „passt“ mit Vorschau als Marken", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const b = await box((m) => { m.words = [...m.words, { phrase: "jarvis", enabled: true }]; });
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    expect(screen.getByText("Aktuell: kushim (Wake Word: hey kushim)")).toBeInTheDocument();
    expect(saveBtn()).toBeDisabled();
    for (const v of ["N", "No", "Nov", "Nova"]) await type(field(), v);
    expect(screen.getByText("prüfe …")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS / 2); });
    expect(sent(b.sock, "name.check")).toHaveLength(0);                                   // noch in der Pause
    await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS); });
    expect(sent(b.sock, "name.check")).toEqual([expect.objectContaining({ type: "name.check", name: "Nova" })]);
    expect(await screen.findByText("passt")).toBeInTheDocument();
    const plan = document.querySelector(".name-plan")!;
    const row = (t: string) => within(plan as HTMLElement).getByText(t).nextElementSibling as HTMLElement;
    expect([...row("Kommen dazu").querySelectorAll("li")].map((li) => li.textContent))
      .toEqual(["hey nova", "hallo nova", "hi nova", "nova (aus: kurzer Name)"]);
    expect([...row("Fallen weg").querySelectorAll("li")].map((li) => li.textContent))
      .toEqual(["hey kushim", "kushim", "kush", "hallo kush", "hi kushim", "kushi"]);
    expect([...row("Bleiben").querySelectorAll("li")].map((li) => li.textContent)).toEqual(["jarvis"]);
    expect(saveBtn()).toBeEnabled();
    expect(sent(b.sock, "name.set")).toHaveLength(0);                                     // Tippen setzt nie den Namen
  });

  it("jeder Fehlercode aus name.check erscheint als fester Text, Übernehmen bleibt aus", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await box((m) => { m.nameOverride["name.check"] = { ok: false, error: "too_many_words" }; });
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    await type(field(), "Athena");
    await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS + 50); });
    expect(await screen.findByText(nameError("too_many_words"))).toBeInTheDocument();
    cleanup();
    const b = await box();
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    for (const [v, code] of [["Nö", "bad_chars"], ["ab", "too_short"], ["abcdefghijklm", "too_long"], ["No va", "one_word"], ["stopp", "blocked"]]) {
      await type(field(), v);
      await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS + 50); });
      expect(await screen.findByText(nameError(code)), code).toBeInTheDocument();
      expect(saveBtn()).toBeDisabled();
    }
    expect(screen.getByText("Dieser Name ist gesperrt, weil er wie ein Befehl klingt. Wähle einen anderen.")).toBeInTheDocument();
    await type(field(), "  ");                                                              // leer: keine Prüfung
    await type(field(), "KUSHIM");                                                          // derselbe Name: keine Prüfung
    expect(screen.getByText(SAME)).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS + 50); });
    expect(sent(b.sock, "name.check").map((m) => m.name)).toEqual(["Nö", "ab", "abcdefghijklm", "No va", "stopp"]);
  });

  it("Abbau mitten in der Pause: keine Prüfung mehr, kein Zeitgeber bleibt", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const b = await box();
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    await type(field(), "Nova");
    b.unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(CHECK_DELAY_MS * 3); });
    expect(sent(b.sock, "name.check")).toHaveLength(0);
  });
});

describe("Kasten „Name“: Übernehmen, Zurück, Zustände", () => {
  async function checked(b: { sock: Sock }, v: string) {
    await type(field(), v);
    await waitFor(() => expect(saveBtn()).toBeEnabled(), { timeout: 2000 });
    return b;
  }

  it("Übernehmen sendet name.set mit confirm, zeigt „Gespeichert …“ und den neuen Stand; Zurück zu kushim sendet name.reset", async () => {
    const b = await box();
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    expect(resetBtn()).toBeDisabled();                                                     // schon kushim
    await checked(b, "Nova");
    await click(saveBtn());
    expect(sent(b.sock, "name.set")).toEqual([expect.objectContaining({ name: "Nova", confirm: true })]);
    expect(await screen.findByText(`${SAVED} Die alte Datei liegt als Sicherung daneben.`)).toBeInTheDocument();
    expect(screen.getByText("Aktuell: Nova (Wake Words: hey nova, hallo nova, hi nova)")).toBeInTheDocument();
    expect(screen.getByText(RESTART_NOTE)).toBeInTheDocument();
    expect(field()).toHaveValue("Nova");
    expect(saveBtn()).toBeDisabled();
    expect(screen.getByText("eigener Name")).toBeInTheDocument();
    await click(resetBtn());
    expect(sent(b.sock, "name.reset")).toEqual([expect.objectContaining({ type: "name.reset", confirm: true })]);
    expect(await screen.findByText(`${RESET_DONE} Die alte Datei liegt als Sicherung daneben.`)).toBeInTheDocument();
    expect(field()).toHaveValue("kushim");
    expect(resetBtn()).toBeDisabled();
    expect(sent(b.sock, "name.get")).toHaveLength(1);                                     // nachgeführt aus der Antwort
  });

  it("abgelehnte Speicherung: fester Text, nichts geändert", async () => {
    for (const code of ["kill", "blocked", "broken_file", "not_saved", "confirm_required", "offline"]) {
      const b = await box((m) => { m.nameFail = code; });
      await waitFor(() => expect(field()).toHaveValue("kushim"));
      await checked(b, "Athena");
      await click(saveBtn());
      expect(await screen.findByText(nameError(code)), code).toBeInTheDocument();
      expect(screen.getByText("Aktuell: kushim (Wake Word: hey kushim)")).toBeInTheDocument();
      cleanup();
    }
  });

  it("Notaus: Feld und Knöpfe aus, mit Wort; nichts wird gesendet; aufgehoben geht es wieder", async () => {
    const b = await box((m) => { m.applyName("Nova"); }, { kill: true });
    await waitFor(() => expect(field()).toHaveValue("Nova"));
    expect(screen.getByText(LOCKED)).toBeInTheDocument();
    expect(screen.getByText("gesperrt")).toBeInTheDocument();
    expect(field()).toBeDisabled();
    expect(saveBtn()).toBeDisabled();
    expect(resetBtn()).toBeDisabled();
    expect(sent(b.sock).filter((m) => m.type !== "name.get")).toEqual([]);
    b.rerender({ kill: false });
    expect(field()).toBeEnabled();
    expect(resetBtn()).toBeEnabled();
  });

  it("offline: fester Satz, Feld aus", async () => {
    await box(undefined, { connected: false });
    expect(await screen.findByText(OFFLINE)).toBeInTheDocument();
    expect(screen.getByText("keine Verbindung")).toBeInTheDocument();
    expect(field()).toBeDisabled();
  });

  it("älterer Dienst (unknown_type): Hinweis für alte Dienste, es gilt kushim, Feld aus", async () => {
    const b = await box((m) => { m.nameSupported = false; });
    expect(await screen.findByText(OLD_SERVICE)).toBeInTheDocument();
    expect(screen.getByText("nicht verfügbar")).toBeInTheDocument();
    expect(field()).toHaveValue("kushim");
    expect(field()).toBeDisabled();
    expect(sent(b.sock, "name.get")).toHaveLength(1);
  });

  it("nicht lesbar: eigener Satz; Laden: „Lade den Namen …“", async () => {
    await box((m) => { m.nameOverride["name.get"] = { ok: false, error: "boom" }; });
    expect(await screen.findByText(UNREADABLE)).toBeInTheDocument();
    expect(field()).toBeDisabled();
    cleanup();
    const loading: Rufname = { phase: "loading", saved: "kushim", isDefault: true, hint: DEFAULT_HINT, words: null, service: null,
      shown: "kushim", shownHint: DEFAULT_HINT, applied: () => {} };
    render(<RufnameContext.Provider value={loading}><NameBlock call={async () => ({ ok: true })} locked={false} where="security" /></RufnameContext.Provider>);
    expect(screen.getByText(LOADING)).toBeInTheDocument();
    expect(screen.getByText("lädt")).toBeInTheDocument();
    expect(field()).toBeDisabled();
  });

  it("Tippen, Prüfen und Übernehmen speichern nichts im Browser und gehen nicht ins Netz", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const store = vi.spyOn(Storage.prototype, "setItem");
    const b = await box();
    await waitFor(() => expect(field()).toHaveValue("kushim"));
    await checked(b, "Nova");
    await click(saveBtn());
    await screen.findByText(/^Gespeichert\./);
    expect(new Set(sent(b.sock).map((m) => m.type))).toEqual(new Set(["name.get", "name.check", "name.set"]));
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(store).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

/* ----- Einrichtung: Schritt 4 „Name und Wake Words“ mit Hörtest ----- */

async function setup(prep?: (m: MockSocket) => void, word = "hey kushim"): Promise<Sock> {
  const sock: Sock = {};
  const client = new ApiClient({ port: 5000, token: TOKEN }, (u) => {
    sock.current = new MockSocket(u, TOKEN);
    sock.current.firstStart();
    prep?.(sock.current);
    return sock.current;
  });
  await client.connect();
  const ref = { current: client };
  function Wrap({ children }: { children: ReactNode }) {
    return <RufnameContext.Provider value={useRufnameState(ref, true, null)}>{children}</RufnameContext.Provider>;
  }
  render(<div className="app"><main className="view"><Wrap><SetupHost client={ref} connected kill={false} view="home" /></Wrap></main></div>);
  await screen.findByRole("heading", { name: "1. Systemcheck" }, { timeout: 3000 });
  await click(screen.getByRole("button", { name: /^Name und Wake Words, / }));
  await screen.findByRole("heading", { name: "4. Name und Wake Words" });
  await screen.findByText(word);                                                          // die Wörter-Liste darunter
  return sock;
}
const hearBtn = () => screen.getByRole("button", { name: "Hörtest starten" });

describe("Einrichtung: Name und Wake Words", () => {
  it("Namensblock oben, Wörter-Liste darunter; Übernehmen lädt die Liste neu; der Hörtest ist gesperrt, bis der Dienst neu startet", async () => {
    const s = await setup(voiceOn);
    const nameBlock = within(screen.getByRole("group", { name: "Name Standard" }));
    expect(nameBlock.getByText("So heiße ich für dich. Programm und Befehle heißen weiter kushim.")).toBeInTheDocument();
    expect(nameBlock.getByText("Gilt ab dem nächsten Start.")).toBeInTheDocument();
    expect(nameBlock.getByRole("button", { name: "Hörtest starten" })).toBeInTheDocument();
    await waitFor(() => expect(hearBtn()).toBeEnabled());                                  // Dienst und Speicher: kushim
    expect(screen.getByText("Sag jetzt: hey kushim")).toBeInTheDocument();
    await type(field(), "Nova");
    await waitFor(() => expect(saveBtn()).toBeEnabled(), { timeout: 2000 });
    await click(saveBtn());
    expect(sent(s, "name.set")).toEqual([expect.objectContaining({ name: "Nova", confirm: true })]);
    expect(await screen.findByText(`${SAVED} Die alte Datei liegt als Sicherung daneben.`)).toBeInTheDocument();
    expect(await screen.findByText("hey nova")).toBeInTheDocument();                       // Liste neu gelesen
    expect(screen.queryByText("hey kushim")).toBeNull();
    expect(sent(s, "wake.get")).toHaveLength(2);
    expect(await screen.findByText(hearOld("kushim"))).toBeInTheDocument();
    expect(hearOld("kushim")).toBe("Der Sprachdienst hört noch auf „kushim“. Starte kushim neu, dann geht der Test.");
    expect(hearBtn()).toBeDisabled();
    expect(screen.getByText("Sag jetzt: hey nova")).toBeInTheDocument();
    s.current!.serviceName = "Nova";                                                        // neu gestartet
    await waitFor(() => expect(hearBtn()).toBeEnabled());
    expect(screen.queryByText(hearOld("kushim"))).toBeNull();
  });

  it("Hörtest frei: nutzt den steigenden wake_count, sendet nur voice.state", async () => {
    const s = await setup(nova, "hey nova");
    await waitFor(() => expect(hearBtn()).toBeEnabled());
    const before = sent(s).filter((m) => m.type !== "voice.state").length;
    await click(hearBtn());
    expect(await screen.findByText("Sag jetzt: hey nova … 10")).toBeInTheDocument();
    s.current!.wake("hey nova");
    expect(await screen.findByText("erkannt: hey nova")).toBeInTheDocument();
    expect(sent(s).filter((m) => m.type !== "voice.state")).toHaveLength(before);
  });

  it("Hörtest: ohne Sprachdienst und ohne gemeldeten Namen gesperrt, mit Satz", async () => {
    await setup((m) => { m.voiceUnavailable = true; });
    expect(await screen.findByText(HEAR_NO_VOICE)).toBeInTheDocument();
    expect(hearBtn()).toBeDisabled();
    cleanup();
    await setup((m) => { voiceOn(m); m.serviceName = null; });
    expect(await screen.findByText(HEAR_NO_NAME)).toBeInTheDocument();
    expect(hearBtn()).toBeDisabled();
  });

  it("Notaus: Feld, Übernehmen und Hörtest aus; nichts Schreibendes", async () => {
    const s = await setup((m) => { m.kill = true; voiceOn(m); });
    await waitFor(() => expect(field()).toBeDisabled());
    expect(saveBtn()).toBeDisabled();
    expect(hearBtn()).toBeDisabled();
    expect(sent(s).filter((m) => ["name.check", "name.set", "name.reset"].includes(m.type))).toEqual([]);
  });
});

/* ----- Die vier Stellen mit dem Namen: Kopfzeile, Avatar, Verlauf, kleines Fenster ----- */

async function app(prep?: (m: MockSocket) => void): Promise<Sock> {
  const sock: Sock = {};
  const load = async () => ({ client: new ApiClient({ port: 5000, token: TOKEN }, (u) => { sock.current = new MockSocket(u, TOKEN); prep?.(sock.current); return sock.current; }) });
  render(<App load={load} />);
  await waitFor(() => expect(sock.current?.sent.some((m) => (m as Msg).type === "name.get")).toBe(true));
  return sock;
}
const brand = () => document.querySelector(".brand")!.textContent;
const line = () => document.querySelector(".stage .line")!.textContent;

async function fourPlaces(name: string, idle: string, hint: string, prep: (m: MockSocket) => void) {
  const s = await app(prep);
  await waitFor(() => expect(document.querySelector(".head .voice-chip")).not.toBeNull(), { timeout: 3000 });   // Sprachdienst gemeldet
  await waitFor(() => expect(brand()).toBe(name), { timeout: 3000 });
  await waitFor(() => expect(line()).toBe(idle), { timeout: 3000 });                       // Avatar: Ruhetext
  expect(document.querySelector(".head .status")!.textContent).toBe(idle);
  expect(document.querySelector(`[aria-label="${idle}"]`)).not.toBeNull();                  // Kern (Avatar) mit derselben Zeile
  await click(screen.getByRole("button", { name: "Übersicht" }));                           // Verlauf
  expect(await screen.findByText(`Noch nichts gesagt. Sag „${hint}“.`)).toBeInTheDocument();
  await click(screen.getByRole("button", { name: "Klein" }));                               // kleines Fenster
  const small = () => within(screen.getByRole("region", { name: "Kleines Fenster" }));
  expect(small().getByText(idle)).toBeInTheDocument();
  expect(small().getByText(`Noch nichts gesagt. Sag „${hint}“.`)).toBeInTheDocument();
  s.current!.entries = [transcriptEntry({ id: 1, heard: "Wie spät?", reply: "Zehn Uhr." })];
  expect(await small().findByText(`${name}: Zehn Uhr.`, {}, { timeout: 3000 })).toBeInTheDocument();
  await click(screen.getByRole("button", { name: "Groß" }));
  await waitFor(() => expect(document.querySelector(".bubble.bot .who")).not.toBeNull());
  expect(document.querySelector(".bubble.bot .who")!.textContent).toBe(name);              // Verlauf: Sprecher-Zeile
  return s;
}

describe("Der Name an vier Stellen", () => {
  it("Standard: kushim und „hey kushim“ wie bisher", async () => {
    await fourPlaces("kushim", STATE_VIEW.idle.label, "hey kushim", voiceOn);
  }, 15_000);

  it("Nova: Kopfzeile, Avatar, Verlauf und kleines Fenster mit Nova und „hey nova“; Befehle heißen weiter kushim", async () => {
    await fourPlaces("Nova", NOVA_IDLE, "hey nova", nova);
    expect(screen.queryByText(/hey kushim/)).toBeNull();
  }, 15_000);

  it("gespeichert Nova, der Dienst läuft noch mit kushim: angezeigt wird kushim; ohne laufenden Dienst der gespeicherte Name", async () => {
    await app((m) => { m.applyName("Nova"); voiceOn(m); });
    await waitFor(() => expect(line()).toBe(STATE_VIEW.idle.label), { timeout: 3000 });
    expect(brand()).toBe("kushim");
    cleanup();
    await app((m) => { m.applyName("Nova"); });
    await waitFor(() => expect(brand()).toBe("Nova"), { timeout: 3000 });
    expect(line()).toBe(NOVA_IDLE);
    expect(await screen.findByText("Der Sprachdienst läuft nicht. Starte ihn mit „kushim talk“.")).toBeInTheDocument();
  });

  it("nach Übernehmen im Kasten „Name“ (Sicherheit) steht ohne laufenden Dienst gleich der neue Name oben", async () => {
    const s = await app();
    await waitFor(() => expect(brand()).toBe("kushim"));
    await click(screen.getByRole("button", { name: "Sicherheit" }));
    const nameBox = within(await screen.findByRole("region", { name: "Name" }));
    await type(nameBox.getByRole("textbox", { name: "Name" }), "Athena");
    await waitFor(() => expect(nameBox.getByRole("button", { name: "Name übernehmen" })).toBeEnabled(), { timeout: 2000 });
    await click(nameBox.getByRole("button", { name: "Name übernehmen" }));
    await waitFor(() => expect(brand()).toBe("Athena"));
    expect(sent(s, "name.set")[0]).toMatchObject({ name: "Athena", confirm: true });
    expect(document.querySelector(".security button")).toBeNull();                         // der Sicherheitsstatus bleibt reine Anzeige
  });

  it("älterer Dienst: es gilt kushim", async () => {
    await app((m) => { m.nameSupported = false; voiceOn(m); m.serviceName = null; });
    await waitFor(() => expect(line()).toBe(STATE_VIEW.idle.label), { timeout: 3000 });
    expect(brand()).toBe("kushim");
  });

  it("Name mit Sonderzeichen aus einer kaputten Antwort erscheint nur als Text", async () => {
    await app((m) => { m.nameOverride["name.get"] = { ok: true, name: "<b>Nova</b>‮", default: false, hint: "<i>hey</i>" }; });
    await waitFor(() => expect(brand()).toBe("<b>Nova</b>"), { timeout: 3000 });
    expect(line()).toBe("Bereit. Sag „<i>hey</i>“.");
    expect(document.querySelector(".brand b, .line i, .head b, .head i")).toBeNull();
    cleanup();
    await app((m) => { voiceOn(m); m.serviceName = "<img src=x onerror=alert(1)>"; });
    await waitFor(() => expect(brand()).toBe("<img src=x onerror=alert"), { timeout: 3000 });
    expect(document.querySelectorAll("img[src='x'], script, [onerror]")).toHaveLength(0);
    expect(document.querySelector(".brand")!.children).toHaveLength(0);                      // nur ein Textknoten
    expect(line()).toBe("Bereit. Sag „hey <img src=x onerror=alert“.");
  });
});
