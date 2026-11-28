import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ACCEPTED_TEXT, AuftragCard, exactText, parseAuftrag, WERKSTATT_HINT, type Auftrag } from "./components/AuftragCard";
import { ARM_MS } from "./components/PermissionBar";
import { ApiClient } from "./lib/api";
import { STATE_VIEW } from "./lib/avatarState";
import { auftragDemo, MockSocket } from "./lib/mock";

// P7 Stufe 2 (docs/ui-p7-plan.md, Abschnitt 4): Karte „Entwicklungsauftrag“. Entschieden wird nur per Klick, nach 700 ms Sperre,
// Fokus auf Ablehnen, nie per Taste ohne Fokus, nie ohne Klick.

const { invoke } = vi.hoisted(() => ({ invoke: vi.fn(async (_cmd: string, _args?: unknown) => undefined) }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const TOKEN = "t".repeat(43);
const A: Auftrag = auftragDemo();

const tauri = (on: boolean) => {
  const w = window as unknown as Record<string, unknown>;
  if (on) w.__TAURI_INTERNALS__ = {}; else delete w.__TAURI_INTERNALS__;
};

beforeEach(() => { invoke.mockReset(); invoke.mockImplementation(async () => undefined); });
afterEach(() => { cleanup(); tauri(false); vi.restoreAllMocks(); vi.useRealTimers(); });

describe("Karte allein", () => {
  it("zeigt den genauen Text, die Art und den Hinweis als reinen Text", () => {
    const x = { ...A, titel: "<b>fett</b> & so", abnahme: ["<img src=x onerror=alert(1)>", "zwei"] };
    render(<AuftragCard auftrag={x} more={0} onDecide={() => {}} />);
    const card = screen.getByRole("alertdialog", { name: "Entwicklungsauftrag" });
    const pre = card.querySelector("pre#wa-text")!;
    expect(pre.textContent).toBe(exactText(x));
    expect(pre.textContent).toBe(`Titel: <b>fett</b> & so\nZiel: ${A.ziel}\nAbnahme:\n1. <img src=x onerror=alert(1)>\n2. zwei`);
    expect(card.querySelector("b, img")).toBeNull();                                  // nie als HTML
    expect(within(card).getByText("Simulation")).toBeInTheDocument();
    expect(within(card).getByText(/^Vorschlag von Claude \(über kushim\), Art:/)).toBeInTheDocument();   // nicht „von kushim“
    expect(card.textContent).not.toContain("sind gesperrt");
    expect(within(card).getByText(WERKSTATT_HINT)).toBeInTheDocument();
    expect(WERKSTATT_HINT).toBe("kushim baut das in einem eigenen, sichtbaren Werkstatt-Fenster. Geschützte Bereiche werden vor jeder Übernahme automatisch geprüft und dürfen nicht geändert werden.");
    expect(within(card).getByText("Annehmen geht nur hier per Klick, nie per Stimme.")).toBeInTheDocument();
  });

  it("700 ms Sperre: davor wirkt kein Klick, danach Fokus auf Ablehnen; ein Klick entscheidet genau einmal", () => {
    vi.useFakeTimers();
    const onDecide = vi.fn();
    render(<AuftragCard auftrag={A} more={0} onDecide={onDecide} />);
    const deny = screen.getByRole("button", { name: "Ablehnen" });
    const accept = screen.getByRole("button", { name: "Annehmen" });
    expect(deny).toBeDisabled();
    expect(accept).toBeDisabled();
    fireEvent.click(accept);
    fireEvent.keyDown(screen.getByRole("alertdialog"), { key: "Escape" });
    act(() => { vi.advanceTimersByTime(ARM_MS - 1); });
    expect(accept).toBeDisabled();
    fireEvent.click(accept);
    expect(onDecide).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersByTime(1); });
    expect(accept).toBeEnabled();
    expect(deny).toHaveFocus();                                                       // Standardfokus auf Ablehnen
    expect(accept).not.toHaveFocus();
    fireEvent.click(accept);
    fireEvent.click(accept);                                                          // Doppelklick: nur eine Entscheidung
    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith(A, true);
    expect(accept).toBeDisabled();
  });

  it("kein Annehmen per Enter, Leertaste oder Taste ohne Fokus; Esc lehnt nur ab", () => {
    vi.useFakeTimers();
    const onDecide = vi.fn();
    render(<AuftragCard auftrag={A} more={0} onDecide={onDecide} />);
    act(() => { vi.advanceTimersByTime(ARM_MS); });
    const card = screen.getByRole("alertdialog");
    for (const target of [document.body, card, card.querySelector("pre")!]) {
      for (const key of ["Enter", " ", "a", "j", "y"]) {
        fireEvent.keyDown(target, { key });
        fireEvent.keyUp(target, { key });
        fireEvent.keyPress(target, { key });
      }
    }
    fireEvent.keyDown(window, { key: "Enter" });
    expect(onDecide).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Annehmen" })).not.toHaveFocus();
    fireEvent.keyDown(card, { key: "Escape" });
    expect(onDecide).toHaveBeenCalledTimes(1);
    expect(onDecide).toHaveBeenCalledWith(A, false);
  });

  it("ein anderer Vorschlag (neuer Hash) sperrt die Knöpfe wieder 700 ms", () => {
    vi.useFakeTimers();
    const onDecide = vi.fn();
    const { rerender } = render(<AuftragCard auftrag={A} more={1} onDecide={onDecide} />);
    act(() => { vi.advanceTimersByTime(ARM_MS); });
    expect(screen.getByRole("button", { name: "Annehmen" })).toBeEnabled();
    expect(screen.getByText("Noch ein weiterer Vorschlag offen.")).toBeInTheDocument();
    rerender(<AuftragCard auftrag={{ ...A, hash: "f".repeat(64), ziel: "anders" }} more={2} onDecide={onDecide} />);
    expect(screen.getByRole("button", { name: "Annehmen" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Annehmen" }));
    expect(onDecide).not.toHaveBeenCalled();
    expect(screen.getByText("Noch 2 weitere Vorschläge offen.")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(ARM_MS); });
    expect(screen.getByRole("button", { name: "Annehmen" })).toBeEnabled();
  });

  it("nach dem Annehmen: Status statt Knöpfen, Ausblenden wirkt nur in der Anzeige", () => {
    const onDecide = vi.fn();
    const onHide = vi.fn();
    render(<AuftragCard auftrag={{ ...A, status: "angenommen" }} more={0} onDecide={onDecide} onHide={onHide} />);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent(`Status: ${ACCEPTED_TEXT}`);
    expect(ACCEPTED_TEXT).toBe("angenommen");                                        // Platzhalter entfernt (Werkstatt verdrahtet)
    expect(screen.queryByRole("button", { name: "Annehmen" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Ablehnen" })).toBeNull();
    fireEvent.keyDown(screen.getByRole("region"), { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Ausblenden" }));
    expect(onHide).toHaveBeenCalledTimes(1);
    expect(onDecide).not.toHaveBeenCalled();
  });

  it("parseAuftrag nimmt nur vollständige, saubere Einträge", () => {
    expect(parseAuftrag(A)).toEqual(A);
    const bad: unknown[] = [null, "x", { ...A, id: "../x" }, { ...A, id: "ABCDEFGH" }, { ...A, hash: "x" }, { ...A, art: "code" },
      { ...A, status: "fertig" }, { ...A, titel: "a".repeat(81) }, { ...A, ziel: "z".repeat(1201) }, { ...A, titel: "a‮b" },
      { ...A, ziel: "a\u0007b" }, { ...A, abnahme: [] }, { ...A, abnahme: Array(9).fill("p") }, { ...A, abnahme: ["p".repeat(201)] },
      { ...A, abnahme: [5] }, { ...A, titel: "  " }, { ...A, abnahme: "p" }];
    for (const b of bad) expect(parseAuftrag(b)).toBeNull();
    expect(parseAuftrag({ ...A, titel: "a".repeat(80), abnahme: Array(8).fill("p".repeat(200)) })).not.toBeNull();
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
const decides = (m: MockSocket) => m.sent.filter((x) => (x as { type: string }).type === "werkstatt.decide");
const armed = async () => { await waitFor(() => expect(screen.getByRole("button", { name: "Annehmen" })).toBeEnabled(), { timeout: 3000 }); };

describe("Karte in der App", () => {
  it("ohne Klick keine Wirkung: der Vorschlag bleibt offen, nichts wird entschieden", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; });
    const card = await screen.findByRole("alertdialog", { name: "Entwicklungsauftrag" }, { timeout: 3000 });
    expect(card.querySelector("pre")!.textContent).toBe(exactText(A));
    await armed();
    await act(async () => { await new Promise((r) => setTimeout(r, 1200)); });     // weitere Abfragen laufen
    fireEvent.keyDown(document.body, { key: "Enter" });
    expect(decides(sock.current!)).toEqual([]);
    expect(sock.current!.accepted).toEqual([]);
    expect(sock.current!.auftraege[0].status).toBe("offen");
    expect(screen.getByRole("button", { name: "Ablehnen" })).toHaveFocus();
  });

  it("Annehmen per Klick schickt id, Hash, Entscheidung und confirm und zeigt danach den Status", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; });
    await screen.findByRole("alertdialog", { name: "Entwicklungsauftrag" }, { timeout: 3000 });
    await armed();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Annehmen" })); });
    await waitFor(() => expect(decides(sock.current!)).toHaveLength(1));
    expect(decides(sock.current!)[0]).toEqual({ type: "werkstatt.decide", id: A.id, hash: A.hash, entscheidung: "annehmen", confirm: true, token: TOKEN });
    expect(sock.current!.accepted.map((x) => x.id)).toEqual([A.id]);
    await waitFor(() => expect(screen.getAllByText(`Status: ${ACCEPTED_TEXT}`).length).toBe(1));
    expect(screen.queryByRole("button", { name: "Annehmen" })).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Ausblenden" })); });
    expect(screen.queryByText(`Status: ${ACCEPTED_TEXT}`)).toBeNull();
    expect(decides(sock.current!)).toHaveLength(1);
  });

  it("Ablehnen verwirft den Vorschlag; der nächste kommt erst nach erneuter Sperre", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo(), auftragDemo({ id: "b1b2c3d4e5f6", titel: "Zweiter Vorschlag", hash: "c".repeat(64) })]; });
    await screen.findByText("Noch ein weiterer Vorschlag offen.", {}, { timeout: 3000 });
    await armed();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Ablehnen" })); });
    await waitFor(() => expect(screen.getByRole("alertdialog").querySelector("pre")!.textContent).toContain("Zweiter Vorschlag"));
    expect(screen.getByRole("button", { name: "Annehmen" })).toBeDisabled();       // neue Sperre für den nachrückenden
    expect(decides(sock.current!)).toEqual([{ type: "werkstatt.decide", id: A.id, hash: A.hash, entscheidung: "ablehnen", confirm: true, token: TOKEN }]);
    expect(sock.current!.auftraege.map((x) => x.id)).toEqual(["b1b2c3d4e5f6"]);
  });

  it("geänderter Text: das Backend sagt stale, nichts ist angenommen", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.auftraege = [auftragDemo()]; });
    await armed();
    sock.current!.auftraege[0].hash = "9".repeat(64);                               // ändert sich zwischen Anzeige und Klick
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Annehmen" })); });
    await screen.findByText("Der Vorschlag hat sich geändert. Bitte neu prüfen.");
    expect(sock.current!.accepted).toEqual([]);
  });

  it("eine Freigabe von Claude hat Vorrang; Notaus räumt die Karte ab", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => {
      m.auftraege = [auftragDemo()];
      m.pending = [{ request_id: "r1", tool_name: "Bash", description: "Tests", input_preview: "npm test", digest: "a".repeat(64),
        summary: "Claude möchte die Tests ausführen.", truncated: false }];
    });
    await screen.findByRole("alertdialog", { name: "Claude bittet um Freigabe" }, { timeout: 3000 });
    expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
    sock.current!.pending = [];
    await screen.findByRole("alertdialog", { name: "Entwicklungsauftrag" }, { timeout: 3000 });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "NOTAUS" })); });
    await waitFor(() => expect(screen.queryByRole("alertdialog", { name: "Entwicklungsauftrag" })).toBeNull());
    expect(decides(sock.current!)).toEqual([]);
  });
});

describe("Entwicklungsauftrag im kleinen Fenster", () => {
  it("Hinweis, Wachsen und Blinken wie bei Freigaben; dieselbe Karte mit Sperre; danach wieder klein", async () => {
    tauri(true);
    const sock: { current?: MockSocket } = {};
    await start(sock);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Klein" })); });
    const box = screen.getByRole("region", { name: "Kleines Fenster" });
    expect(box).toHaveAttribute("data-mode", "klein");
    sock.current!.auftraege = [auftragDemo()];
    const card = await screen.findByRole("alertdialog", { name: "Entwicklungsauftrag" }, { timeout: 3000 });
    expect(box).toContainElement(card);
    expect(document.querySelectorAll('[role="alertdialog"]')).toHaveLength(1);
    expect(box).toHaveAttribute("data-mode", "freigabe");
    expect(within(box).getByText("Neuer Entwicklungsauftrag. Bitte ansehen und per Klick entscheiden.")).toBeInTheDocument();
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("grow_for_approval", { on: true }));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("attention", {}));
    expect(within(card).getByRole("button", { name: "Annehmen" })).toBeDisabled();
    await waitFor(() => expect(within(card).getByRole("button", { name: "Ablehnen" })).toHaveFocus(), { timeout: 3000 });
    fireEvent.keyDown(document.body, { key: "Enter" });
    expect(decides(sock.current!)).toEqual([]);
    await act(async () => { fireEvent.click(within(card).getByRole("button", { name: "Ablehnen" })); });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("grow_for_approval", { on: false }));
    expect(box).toHaveAttribute("data-mode", "klein");
    expect(decides(sock.current!)).toHaveLength(1);
    const cmds = ["set_compact", "set_always_on_top", "grow_for_approval", "attention", "is_fullscreen"];
    expect(invoke.mock.calls.every(([cmd]) => cmds.includes(cmd))).toBe(true);
  });
});
