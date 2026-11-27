import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ACCEPTED_TEXT, ABBRECHEN_FRAGE, AuftragCard, ENDE_TEXT, LAUF_POLL_MS, parseLaufStatus, startFehlerText, WerkstattLauf,
  type LaufApi } from "./components/AuftragCard";
import { ARM_MS } from "./components/PermissionBar";
import { ApiClient } from "./lib/api";
import { STATE_VIEW } from "./lib/avatarState";
import { auftragDemo, laufDemo, MockSocket } from "./lib/mock";

// Werkstatt nach dem Annehmen (P7 Stufe 2, Verdrahtung 2026-11-25): Ergebnis des Starts, Stand über werkstatt.status (nur
// solange die Karte sichtbar ist), „Auftrag abbrechen“ mit Bestätigung, getrennt vom NOTAUS.

const { invoke } = vi.hoisted(() => ({ invoke: vi.fn(async (_cmd: string, _args?: unknown) => undefined) }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const TOKEN = "t".repeat(43);
const A = auftragDemo();
const ID = A.id;
const NOW = 1_800_000_000_000;              // feste Uhr (ms)

const wire = (p: Record<string, unknown> = {}) => ({
  ok: true, vorhanden: true, laeuft: true, phase: "tests", grund: "", anzeige: "<b>frei erfunden</b>", branch: `werkstatt/${ID}`,
  gestartet: NOW / 1000 - 7 * 60, aktualisiert: NOW / 1000 - 4, alter_s: 4, tests: { bestanden: 412, fehlgeschlagen: 0 }, ...p,
});

function fakeApi(antwort: unknown = wire(), abbrechen: boolean | null = true) {
  const status = vi.fn(async (_id: string) => antwort);
  const stop = vi.fn(async (_id: string) => abbrechen);
  const api: LaufApi = { status, abbrechen: stop };
  return { api, status, stop };
}

const setHidden = (hidden: boolean) =>
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });

beforeEach(() => { invoke.mockReset(); invoke.mockImplementation(async () => undefined); });
afterEach(() => { cleanup(); setHidden(false); vi.restoreAllMocks(); vi.useRealTimers(); window.history.replaceState({}, "", "/"); });

describe("Stand der Werkstatt", () => {
  it("der alte Platzhalter ist weg", () => {
    expect(ACCEPTED_TEXT).toBe("angenommen");
    render(<AuftragCard auftrag={{ ...A, status: "angenommen" }} more={0} onDecide={() => {}} />);
    expect(document.body.textContent).not.toContain("kommt im nächsten Schritt");
    expect(screen.getByRole("status")).toHaveTextContent("Status: angenommen");
  });

  it("parseLaufStatus nimmt nur die feste Form für genau diese Werkstatt", () => {
    expect(parseLaufStatus(wire(), ID)).toEqual({ vorhanden: true, laeuft: true, phase: "tests", grund: "", branch: `werkstatt/${ID}`,
      gestartet: NOW / 1000 - 420, alter_s: 4, tests: { bestanden: 412, fehlgeschlagen: 0 } });
    expect(parseLaufStatus({ ok: true, vorhanden: false, laeuft: false }, ID)).toEqual({ vorhanden: false, laeuft: false });
    const bad: unknown[] = [null, "x", { vorhanden: "ja", laeuft: true }, wire({ branch: "werkstatt/anderer01" }), wire({ branch: "master" }),
      wire({ phase: "fertig" }), wire({ grund: "Claude sagt ok" }), wire({ tests: { bestanden: -1, fehlgeschlagen: 0 } }),
      wire({ tests: { bestanden: 1.5, fehlgeschlagen: 0 } }), wire({ tests: null }), wire({ gestartet: "gestern" }), wire({ alter_s: -3 })];
    for (const b of bad) expect(parseLaufStatus(b, ID)).toBeNull();
  });

  it("zeigt Phase, Zeit, Branch und Testzahlen laut Werkstatt, als Text und ohne das Feld anzeige", async () => {
    const { api, status } = fakeApi();
    render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    const box = await screen.findByLabelText("Werkstatt");
    await within(box).findByText("testet");
    expect(status).toHaveBeenCalledWith(ID);
    expect(within(box).getByText("seit 7 min, zuletzt vor 4 s")).toBeInTheDocument();
    expect(within(box).getByText(`werkstatt/${ID}`)).toBeInTheDocument();
    expect(within(box).getByText("Tests laut Werkstatt")).toBeInTheDocument();
    expect(within(box).getByText("412 bestanden, 0 fehlgeschlagen")).toBeInTheDocument();
    expect(box.textContent).not.toContain("frei erfunden");
    expect(box.querySelector("b")).toBeNull();
  });

  it("fragt alle 2 s, nicht bei verdecktem Fenster und nicht mehr nach dem Ausblenden", async () => {
    vi.useFakeTimers();
    const { api, status } = fakeApi();
    const { unmount } = render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    await act(async () => { await Promise.resolve(); });
    expect(status).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS); });
    expect(status).toHaveBeenCalledTimes(2);
    setHidden(true);
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS * 3); });
    expect(status).toHaveBeenCalledTimes(2);                                        // verdeckt: keine Abfragen
    setHidden(false);
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(status).toHaveBeenCalledTimes(3);                                        // wieder sichtbar: sofort
    unmount();
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS * 5); });
    expect(status).toHaveBeenCalledTimes(3);
  });

  it("hört nach einer Endphase auf zu fragen", async () => {
    vi.useFakeTimers();
    const { api, status } = fakeApi(wire({ phase: "gemergt", laeuft: false }));
    render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    await act(async () => { await Promise.resolve(); });
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS * 4); });
    expect(status).toHaveBeenCalledTimes(1);
    expect(screen.getByText("gemergt")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Auftrag abbrechen" })).toBeNull();
  });

  it("Fehlstart: klarer Text, keine Abfrage, kein Abbrechen", async () => {
    const { api, status } = fakeApi();
    render(<WerkstattLauf id={ID} start={{ gestartet: false, fehler: "settings" }} api={api} />);
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Die Werkstatt wurde nicht gestartet: die Sperrregeln der Werkstatt (.claude/werkstatt-settings.json) fehlen oder sind unvollständig. Der Auftrag ist angenommen und gespeichert, es läuft aber nichts.");
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(status).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Auftrag abbrechen" })).toBeNull();
    expect(startFehlerText("<script>")).toContain("ein interner Fehler");            // unbekannter Code: nie als Text übernommen
    expect(startFehlerText("constructor")).toContain("ein interner Fehler");
  });

  it("Auftrag abbrechen nur nach Bestätigung; Fokus zuerst auf „Nein“", async () => {
    const { api, stop } = fakeApi();
    render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    fireEvent.click(await screen.findByRole("button", { name: "Auftrag abbrechen" }));
    expect(stop).not.toHaveBeenCalled();
    expect(screen.getByText(ABBRECHEN_FRAGE)).toBeInTheDocument();
    const nein = screen.getByRole("button", { name: "Nein, weiterlaufen lassen" });
    await waitFor(() => expect(nein).toHaveFocus());
    fireEvent.keyDown(nein, { key: "Enter" });
    fireEvent.click(nein);
    expect(stop).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Auftrag abbrechen" }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Ja, abbrechen" })); });
    expect(stop).toHaveBeenCalledTimes(1);
    expect(stop).toHaveBeenCalledWith(ID);
    await screen.findByText("Abgebrochen. Das Werkstatt-Fenster wird beendet.");
  });

  it("Abbrechen ist nicht der NOTAUS", async () => {
    const { api } = fakeApi(wire(), null);
    render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    const knopf = await screen.findByRole("button", { name: "Auftrag abbrechen" });
    expect(knopf.textContent).not.toMatch(/notaus/i);
    expect(screen.getByText("Hält nur diese Werkstatt an. Für alles gilt der NOTAUS.")).toBeInTheDocument();
    fireEvent.click(knopf);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Ja, abbrechen" })); });
    await screen.findByText("Abbrechen hat nicht geklappt. Im Notfall: NOTAUS.");
  });
});

/* ----- in der App, mit dem Mock-Backend -------------------------------------------------------------------------------- */

function loaderWith(sock: { current?: MockSocket }, setup: (m: MockSocket) => void = () => {}) {
  return async () => ({
    client: new ApiClient({ port: 5000, token: TOKEN }, (u) => {
      sock.current = new MockSocket(u, TOKEN);
      setup(sock.current);
      return sock.current;
    }),
  });
}

async function start(sock: { current?: MockSocket }, setup?: (m: MockSocket) => void) {
  render(<App load={loaderWith(sock, setup)} />);
  await waitFor(() => expect(screen.getAllByText(STATE_VIEW.idle.label).length).toBeGreaterThan(0));
}
const sent = (m: MockSocket, type: string) => m.sent.filter((x) => (x as { type: string }).type === type) as Record<string, unknown>[];

async function annehmen(sock: { current?: MockSocket }) {
  await screen.findByRole("alertdialog", { name: "Entwicklungsauftrag" }, { timeout: 3000 });
  await waitFor(() => expect(screen.getByRole("button", { name: "Annehmen" })).toBeEnabled(), { timeout: ARM_MS + 3000 });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Annehmen" })); });
  await waitFor(() => expect(sent(sock.current!, "werkstatt.decide")).toHaveLength(1));
}

describe("Werkstatt in der App", () => {
  it("nach dem Annehmen: Stand über werkstatt.status, Abbrechen über werkstatt.abbrechen mit confirm, kein Notaus", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; });
    await annehmen(sock);
    await screen.findByText("Entwicklungsauftrag angenommen. Das Werkstatt-Fenster startet.");
    const box = await screen.findByLabelText("Werkstatt", {}, { timeout: 3000 });
    await within(box).findByText("plant", {}, { timeout: 3000 });
    expect(within(box).getByText(`werkstatt/${ID}`)).toBeInTheDocument();
    expect(sent(sock.current!, "werkstatt.status")[0]).toEqual({ type: "werkstatt.status", id: ID, token: TOKEN });
    fireEvent.click(within(box).getByRole("button", { name: "Auftrag abbrechen" }));
    expect(sent(sock.current!, "werkstatt.abbrechen")).toEqual([]);
    await act(async () => { fireEvent.click(within(box).getByRole("button", { name: "Ja, abbrechen" })); });
    await waitFor(() => expect(sent(sock.current!, "werkstatt.abbrechen")).toEqual([{ type: "werkstatt.abbrechen", id: ID, confirm: true, token: TOKEN }]));
    await within(box).findByText("abgebrochen (vom Nutzer)", {}, { timeout: 3000 });
    expect(sent(sock.current!, "safety.kill")).toEqual([]);
    expect(sock.current!.kill).toBe(false);
  });

  it("Fehlstart: klarer Text in der Karte und im Hinweis, keine Abfrage des Stands", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; m.werkstattStart = { gestartet: false, fehler: "claude_fehlt" }; });
    await annehmen(sock);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Die Werkstatt wurde nicht gestartet: Claude Code wurde nicht gefunden.");
    expect(screen.getByText(/^Entwicklungsauftrag angenommen\. Die Werkstatt wurde nicht gestartet/)).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
    expect(sent(sock.current!, "werkstatt.status")).toEqual([]);
  });

  it("ausgeblendete Karte fragt nicht mehr", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; });
    await annehmen(sock);
    await screen.findByLabelText("Werkstatt", {}, { timeout: 3000 });
    await waitFor(() => expect(sent(sock.current!, "werkstatt.status").length).toBeGreaterThan(0));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Ausblenden" })); });
    const n = sent(sock.current!, "werkstatt.status").length;
    await act(async () => { await new Promise((r) => setTimeout(r, LAUF_POLL_MS + 500)); });
    expect(sent(sock.current!, "werkstatt.status").length).toBe(n);
  });

  it("Mock-Variante ?mock&auftrag=lauf: angenommen, Werkstatt testet", async () => {
    window.history.replaceState({}, "", "/?mock&auftrag=lauf");
    const sock: { current?: MockSocket } = {};
    await start(sock);
    const box = await screen.findByLabelText("Werkstatt", {}, { timeout: 3000 });
    await within(box).findByText("testet", {}, { timeout: 3000 });
    expect(within(box).getByText("412 bestanden, 0 fehlgeschlagen")).toBeInTheDocument();
    expect(within(box).getByText(/^seit 7 min, zuletzt vor \d+ s$/)).toBeInTheDocument();
    expect(sock.current!.laeufe[ID]).toBeDefined();
  });

  it("Mock-Variante &werkstatt=startfehler und Notaus im Mock wie im Backend", async () => {
    window.history.replaceState({}, "", "/?mock&auftrag&werkstatt=startfehler");
    const m = new MockSocket("ws://x", TOKEN);
    expect(m.werkstattStart).toEqual({ gestartet: false, fehler: "settings" });
    m.laeufe = { [ID]: laufDemo({ phase: "bauen" }) };
    m.auftraege = [auftragDemo({ status: "angenommen" }), auftragDemo({ id: "b1b2c3d4e5f6", status: "angenommen" })];
    m.send(JSON.stringify({ token: TOKEN, type: "safety.kill" }));
    expect(m.laeufe[ID].phase).toBe("abgebrochen");
    expect(m.laeufe[ID].grund).toBe("notaus");
    expect(m.auftraege.map((x) => x.id)).toEqual([ID]);                              // nicht gestartet: verfallen
  });
});

/* ----- Nachprüfung 2026-11-27: Endphasen und ungültige Antworten ----------------------------------------------------- */

describe("Endphasen und ungültige Antworten", () => {
  for (const phase of ["gemergt", "fehler", "abgebrochen"] as const) {
    it(`in der Endphase ${phase}: kein „Auftrag abbrechen“, sondern „Fenster schließen“ (auch wenn noch läuft)`, async () => {
      const { api, stop } = fakeApi(wire({ phase, laeuft: true, grund: phase === "abgebrochen" ? "werkstatt" : "" }));
      render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
      await screen.findByText(ENDE_TEXT);
      expect(screen.queryByRole("button", { name: "Auftrag abbrechen" })).toBeNull();
      expect(screen.queryByText("Hält nur diese Werkstatt an. Für alles gilt der NOTAUS.")).toBeNull();
      await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Fenster schließen" })); });
      expect(stop).toHaveBeenCalledWith(ID);
      await screen.findByText("Das Werkstatt-Fenster wird geschlossen.");
    });
  }

  it("ist eine spätere Antwort ungültig, wird der alte Stand geleert: „Stand unbekannt“", async () => {
    vi.useFakeTimers();
    let antwort: unknown = wire();
    const status = vi.fn(async (_id: string) => antwort);
    const api: LaufApi = { status, abbrechen: vi.fn(async () => true) };
    render(<WerkstattLauf id={ID} start={{ gestartet: true }} api={api} now={() => NOW} />);
    await act(async () => { await Promise.resolve(); });
    expect(screen.getByText("testet")).toBeInTheDocument();
    antwort = wire({ branch: "werkstatt/fremd0001", phase: "bereit" });               // gefälschter oder kaputter Stand
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS); });
    expect(screen.queryByText("testet")).toBeNull();
    expect(screen.queryByText("bereit zum Merge")).toBeNull();
    expect(screen.queryByText("412 bestanden, 0 fehlgeschlagen")).toBeNull();
    expect(screen.getByText("Stand unbekannt (die letzte Antwort war ungültig).")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Auftrag abbrechen" })).toBeInTheDocument();   // Anhalten bleibt möglich
    antwort = null;                                                                   // Dienst nicht erreichbar
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS); });
    expect(screen.getByText("Stand unbekannt (die letzte Antwort war ungültig).")).toBeInTheDocument();
    antwort = wire({ phase: "sicherheit" });
    await act(async () => { vi.advanceTimersByTime(LAUF_POLL_MS); });
    expect(screen.getByText("Sicherheitsprüfung")).toBeInTheDocument();
    expect(screen.queryByText(/^Stand unbekannt/)).toBeNull();
  });
});
