import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import {
  AGENT_DONE_MS, AGENTS_IDLE_MS, AGENTS_POLL_MS, AgentCount, AgentLines, AgentsPanel, durationText, mergeAgents, parseAgent,
  useAgents, type Agent,
} from "./components/Agents";
import { ApiClient, type ApiReply } from "./lib/api";
import { STATE_VIEW } from "./lib/avatarState";
import { agentEntry, MockSocket, type MockAgent } from "./lib/mock";

// Agenten-Übersicht (agents.get): Zeilen auf dem Startbild, Kasten in der Übersicht, Zähler im kleinen Fenster, älterer Dienst,
// Sicherheit (nur Text, keine Wirkung, Abfrage ruht verdeckt).

const { invoke } = vi.hoisted(() => ({ invoke: vi.fn(async (_cmd: string, _args?: unknown) => undefined) }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const TOKEN = "t".repeat(43);
const POLLS = new Set(["safety.status", "voice.state", "approvals.get", "transcript.get", "safety.overview", "stage.get", "usage.get",
  "dashboard.get", "system.stats", "claude.folder_list", "memory.search", "setup.status", "setup.checks", "werkstatt.get", "agents.get",
  "name.get"]);                                          // Rufname beim Verbinden (nur lesen)

const setHidden = (on: boolean) => Object.defineProperty(document, "hidden", { configurable: true, get: () => on });

afterEach(() => {
  cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); invoke.mockReset();
  delete (document as unknown as Record<string, unknown>).hidden;
});

/** Ein Agent in der geprüften Form (wie aus agents.get). */
const agent = (p: Partial<MockAgent> & { id: string }): Agent => parseAgent(agentEntry({ start_ts: Date.now() / 1000, ...p }))!;

describe("parseAgent und mergeAgents", () => {
  it("nimmt die Felder des Vertrags; ohne id oder rev fällt der Eintrag weg; fremder Status heißt „unbekannt“", () => {
    const a = parseAgent({ id: "x1", rev: 3, aufgabe: "Tests", typ: "Explore", modell: "opus", status: "fertig", start_ts: 100, ende_ts: 160 });
    expect(a).toEqual({ id: "x1", rev: 3, aufgabe: "Tests", typ: "Explore", modell: "opus", status: "fertig", start_ts: 100, ende_ts: 160 });
    for (const bad of [null, 1, "x", {}, { id: "", rev: 1 }, { id: "a", rev: 0 }, { id: "a", rev: 1.5 }, { id: 5, rev: 1 }, { id: "a" }]) {
      expect(parseAgent(bad)).toBeNull();
    }
    expect(parseAgent({ id: "a", rev: 1, status: "LAEUFT" })!.status).toBe("unbekannt");
    expect(parseAgent({ id: "a", rev: 1, status: "laeuft", start_ts: "jetzt", ende_ts: -1 })).toMatchObject({ start_ts: null, ende_ts: null });
  });

  it("entfernt Steuer- und Richtungszeichen und begrenzt die Länge", () => {
    const a = parseAgent({ id: "a\u0000b", rev: 1, aufgabe: `Zeile\neins‮zwei\u0007${"x".repeat(500)}`, typ: "t​y", modell: "m".repeat(99), status: "laeuft" })!;
    expect(a.id).toBe("ab");
    expect(a.aufgabe.startsWith("Zeile einszwei")).toBe(true);
    expect(Array.from(a.aufgabe)).toHaveLength(200);
    expect(a.typ).toBe("ty");
    expect(a.modell).toHaveLength(40);
  });

  it("ersetzt nach id nur mit höherer rev, verdoppelt nie und liefert ohne Änderung dieselbe Liste", () => {
    const old = [agent({ id: "a", rev: 1 })];
    const same = mergeAgents(old, [agent({ id: "a", rev: 1, aufgabe: "anders" })]);
    expect(same).toBe(old);
    const next = mergeAgents(old, [agent({ id: "a", rev: 2, status: "fertig", ende_ts: Date.now() / 1000 })]);
    expect(next).toHaveLength(1);
    expect(next[0].status).toBe("fertig");
    expect(mergeAgents(next, [agent({ id: "a", rev: 1 })])).toBe(next);                 // ältere rev zählt nicht
  });

  it("Dauer als m:ss, beendet bis zum Ende, ohne Startzeit „unbekannt“", () => {
    expect(durationText({ start_ts: 100, ende_ts: null, status: "laeuft" }, 175_900)).toBe("1:15");
    expect(durationText({ start_ts: 100, ende_ts: 109, status: "fertig" }, 999_999_000)).toBe("0:09");
    expect(durationText({ start_ts: 100, ende_ts: null, status: "laeuft" }, (100 + 3725) * 1000)).toBe("62:05");
    expect(durationText({ start_ts: null, ende_ts: null, status: "laeuft" }, 0)).toBe("unbekannt");
    expect(durationText({ start_ts: 100, ende_ts: null, status: "fertig" }, 0)).toBe("unbekannt");
  });
});

describe("Startbild: Zeilen je laufendem Agent", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(2026, 10, 28, 14, 0, 0)); });
  const lines = () => Array.from(document.querySelectorAll(".agent-line"));
  const live = () => screen.getByRole("status");

  it("je laufendem Agent eine Zeile mit Aufgabe, Modell und Dauer; die Dauer zählt jede Sekunde", () => {
    const now = Date.now() / 1000;
    render(<AgentLines agents={[agent({ id: "a", rev: 1, aufgabe: "Tests ausführen", modell: "opus", start_ts: now - 75 })]} />);
    expect(lines()).toHaveLength(1);
    expect(lines()[0].textContent).toBe("Tests ausführenopus · 1:15");
    expect(lines()[0].querySelector("svg")).not.toBeNull();
    expect(screen.getByText("Agenten")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1000); });
    expect(lines()[0].textContent).toContain("1:16");
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(lines()[0].textContent).toContain("2:16");
  });

  it("ein beendeter zeigt drei Sekunden „fertig“ bzw. „Fehler“ und verschwindet dann", () => {
    const a = agent({ id: "a", rev: 1, aufgabe: "Suchen" });
    const b = agent({ id: "b", rev: 1, aufgabe: "Prüfen" });
    const { rerender } = render(<AgentLines agents={[a, b]} />);
    rerender(<AgentLines agents={[{ ...a, rev: 2, status: "fertig", ende_ts: Date.now() / 1000 }, { ...b, rev: 2, status: "fehler", ende_ts: Date.now() / 1000 }]} />);
    expect(lines().map((l) => l.textContent)).toEqual(expect.arrayContaining(["Suchenfertig", "PrüfenFehler"]));
    expect(lines().every((l) => l.className.includes("is-ended"))).toBe(true);
    act(() => { vi.advanceTimersByTime(AGENT_DONE_MS - 10); });
    expect(lines()).toHaveLength(2);
    act(() => { vi.advanceTimersByTime(10); });
    expect(lines()).toHaveLength(0);
    expect(document.querySelector(".agent-lines-head")).toBeNull();
  });

  it("schon beendet beim ersten Blick (nie laufend gesehen): keine Zeile", () => {
    render(<AgentLines agents={[agent({ id: "a", rev: 4, status: "fertig", ende_ts: Date.now() / 1000 })]} />);
    expect(lines()).toHaveLength(0);
  });

  it("höchstens drei Zeilen, darunter „+ n weitere“; die Überschrift zählt die laufenden", () => {
    const now = Date.now() / 1000;
    render(<AgentLines agents={[1, 2, 3, 4, 5].map((i) => agent({ id: `a${i}`, rev: 1, aufgabe: `Aufgabe ${i}`, start_ts: now - i }))} />);
    expect(lines()).toHaveLength(3);
    expect(lines().map((l) => l.querySelector(".agent-line-task")!.textContent)).toEqual(["Aufgabe 1", "Aufgabe 2", "Aufgabe 3"]);
    expect(screen.getByText("+ 2 weitere")).toBeInTheDocument();
    expect(document.querySelector(".agent-lines-count")!.textContent).toBe("5");
  });

  it("ohne Agenten nichts (nur die leere Ansage-Region)", () => {
    render(<AgentLines agents={[]} />);
    expect(lines()).toHaveLength(0);
    expect(screen.queryByText("Agenten")).toBeNull();
    expect(live().textContent).toBe("");
    expect(document.querySelector(".agent-lines")!.className).toBe("agent-lines is-empty");
  });

  it("angesagt wird nur die Zahl: die Ansage ändert sich nicht mit der Dauer", () => {
    const a = agent({ id: "a", rev: 1 });
    const { rerender } = render(<AgentLines agents={[a]} />);
    expect(live().textContent).toBe("1 Agent läuft");
    const node = live().firstChild;
    act(() => { vi.advanceTimersByTime(5000); });
    expect(live().textContent).toBe("1 Agent läuft");
    expect(live().firstChild).toBe(node);
    rerender(<AgentLines agents={[a, agent({ id: "b", rev: 1 })]} />);
    expect(live().textContent).toBe("2 Agenten laufen");
    expect(document.querySelectorAll("[aria-live]")).toHaveLength(1);
  });

  it("räumt Intervalle und Zeitgeber beim Abbau auf", () => {
    const { unmount } = render(<AgentLines agents={[agent({ id: "a", rev: 1 })]} />);
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("Übersicht: Kasten „Agenten“", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(2026, 10, 28, 14, 0, 0)); });
  const items = () => within(screen.getByRole("list", { name: "Agenten" })).getAllByRole("listitem");

  it("neueste zuerst, mit Statuswort und Symbol, Aufgabe, Typ, Modell, Startzeit und Dauer", () => {
    const t = Date.now() / 1000;
    const list = mergeAgents([], [
      agent({ id: "a", rev: 1, aufgabe: "Erster", typ: "Explore", modell: "sonnet", status: "fertig", start_ts: t - 300, ende_ts: t - 250 }),
      agent({ id: "b", rev: 2, aufgabe: "Zweiter", status: "fehler", start_ts: t - 200, ende_ts: t - 195 }),
      agent({ id: "c", rev: 3, aufgabe: "Dritter", status: "abgebrochen", start_ts: t - 100, ende_ts: t - 40 }),
      agent({ id: "d", rev: 4, aufgabe: "Vierter", typ: "test-manager", modell: "opus", start_ts: t - 65 }),
    ]);
    render(<AgentsPanel agents={list} />);
    expect(items().map((li) => li.querySelector(".agent-task")!.textContent)).toEqual(["Vierter", "Dritter", "Zweiter", "Erster"]);
    expect(items().map((li) => li.querySelector(".agent-chip")!.textContent)).toEqual(["läuft", "abgebrochen", "Fehler", "fertig"]);
    expect(items().every((li) => li.querySelector(".agent-chip svg") !== null)).toBe(true);
    expect(items()[0].querySelector(".agent-meta")!.textContent).toBe("test-manager · opus · Start 13:58:55 · Dauer 1:05");
    expect(items()[3].querySelector(".agent-meta")!.textContent).toBe("Explore · sonnet · Start 13:55:00 · Dauer 0:50");
    expect(screen.getByText("1 laufen · 4 gesamt")).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1000); });
    expect(items()[0].querySelector(".agent-meta")!.textContent).toContain("Dauer 1:06");
  });

  it("leer: „Noch keine Agenten in dieser Sitzung.“", () => {
    render(<AgentsPanel agents={[]} />);
    expect(screen.getByText("Noch keine Agenten in dieser Sitzung.")).toBeInTheDocument();
    expect(screen.getByText("0 gesamt")).toBeInTheDocument();
  });

  it("höchstens 20 Einträge", () => {
    const t = Date.now() / 1000;
    const list = mergeAgents([], Array.from({ length: 30 }, (_, i) => agent({ id: `a${i}`, rev: i + 1, status: "fertig", start_ts: t - 1000 + i, ende_ts: t })));
    render(<AgentsPanel agents={list} />);
    expect(items()).toHaveLength(20);
    expect(items()[0].querySelector(".agent-task")!.textContent).toBe("ohne Beschreibung");
    expect(screen.getByText("30 gesamt")).toBeInTheDocument();
  });
});

describe("Kleines Fenster: Zähler", () => {
  it("„2 Agenten“ mit den Aufgaben im title; einer: „1 Agent“; ohne laufende nichts", () => {
    const a = agent({ id: "a", rev: 1, aufgabe: "Suchen" });
    const b = agent({ id: "b", rev: 1, aufgabe: "Prüfen" });
    const { rerender, container } = render(<AgentCount agents={[a, b, agent({ id: "c", rev: 1, status: "fertig" })]} />);
    expect(container.textContent).toBe("2 Agenten");
    expect(container.firstElementChild).toHaveAttribute("title", "2 Agenten laufen: Suchen, Prüfen");
    rerender(<AgentCount agents={[a]} />);
    expect(container.textContent).toBe("1 Agent");
    rerender(<AgentCount agents={[{ ...a, status: "fertig" }]} />);
    expect(container.textContent).toBe("");
  });
});

describe("Abfrage (useAgents)", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  function fakeClient(reply: () => ApiReply) {
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>) => reply());
    return { call, ref: { current: { call } as unknown as ApiClient } };
  }

  it("alle 1,5 s, solange Agenten laufen, sonst alle 5 s; since ist die höchste rev", async () => {
    let agents: unknown[] = [];
    let last = 0;                                                     // höchste rev des Dienstes (Vertrag: unabhängig von since)
    const c = fakeClient(() => ({ ok: true, agents, last }));
    renderHook(() => useAgents(c.ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(c.call).toHaveBeenCalledTimes(1);
    expect(c.call).toHaveBeenLastCalledWith("agents.get", { since: 0 });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS - 1); });
    expect(c.call).toHaveBeenCalledTimes(1);
    agents = [agentEntry({ id: "a", rev: 7 })];
    last = 7;
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(c.call).toHaveBeenCalledTimes(2);
    agents = [];
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(c.call).toHaveBeenCalledTimes(3);
    expect(c.call).toHaveBeenLastCalledWith("agents.get", { since: 7 });
  });

  it("meldet der Dienst einen kleineren Zähler (neu gestartet), holt die Oberfläche alles neu statt alte Stände zu behalten", async () => {
    const A = "a".repeat(16), B = "b".repeat(16);
    let restarted = false;
    const call = vi.fn(async (_type: string, data?: Record<string, unknown>): Promise<ApiReply> => {
      if (!restarted) return { ok: true, lauf: A, agents: [agentEntry({ id: "alt", rev: 9 })], last: 9, laufend: ["alt"] };
      const all = [agentEntry({ id: "1", rev: 1 })];                 // nach dem Neustart: ein neuer Eintrag mit rev 1
      return { ok: true, lauf: B, agents: all.filter((a) => a.rev > (data?.since as number)), last: 1, laufend: ["1"] };
    });
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(result.current.agents.map((a) => a.id)).toEqual(["alt"]);
    restarted = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });     // Zeitgeber 0 gilt im falschen Takt als 1 ms
    expect(call.mock.calls.map(([, d]) => d)).toEqual([{ since: 0 }, { since: 9 }, { since: 0 }]);
    expect(result.current.agents.map((a) => [a.id, a.status])).toEqual([["1", "laeuft"]]);
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(call).toHaveBeenLastCalledWith("agents.get", { since: 1 });
  });

  it("anderer lauf bei gleich großem oder größerem Zähler: Antwort verwerfen, mit since 0 alles neu holen", async () => {
    const A = "a".repeat(16), B = "b".repeat(16);
    const all = [agentEntry({ id: "n1", rev: 1, start_ts: 100 }), agentEntry({ id: "n10", rev: 10, start_ts: 200 })];
    let restarted = false;
    const call = vi.fn(async (_type: string, data?: Record<string, unknown>): Promise<ApiReply> => {
      if (!restarted) return { ok: true, lauf: A, agents: [agentEntry({ id: "alt", rev: 9 })], last: 9, laufend: ["alt"] };
      return { ok: true, lauf: B, agents: all.filter((a) => a.rev > (data?.since as number)), last: 10, laufend: ["n1", "n10"] };
    });
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    restarted = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(result.current.agents).toEqual([]);                          // n10 aus der Antwort zu since 9 wird nicht übernommen
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(call.mock.calls.map(([, d]) => d)).toEqual([{ since: 0 }, { since: 9 }, { since: 0 }]);
    expect(result.current.agents.map((a) => a.id)).toEqual(["n10", "n1"]);
  });

  it("lauf wechselt, während eine Abfrage offen ist: keine zweite Abfrage dazwischen, danach genau eine mit since 0", async () => {
    const A = "a".repeat(16), B = "b".repeat(16);
    let resolve: (r: ApiReply) => void = () => {};
    let n = 0;
    const call = vi.fn((_type: string, data?: Record<string, unknown>): Promise<ApiReply> => {
      n += 1;
      if (n === 1) return Promise.resolve({ ok: true, lauf: A, agents: [agentEntry({ id: "alt", rev: 9 })], last: 9, laufend: ["alt"] });
      if (n === 2) return new Promise<ApiReply>((r) => { resolve = r; });           // bleibt offen, der Dienst startet dabei neu
      return Promise.resolve({ ok: true, lauf: B, agents: data?.since === 0 ? [agentEntry({ id: "neu", rev: 1 })] : [], last: 1, laufend: ["neu"] });
    });
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS * 4); });
    expect(call).toHaveBeenCalledTimes(2);                              // offen: kein Nachschieben
    expect(result.current.agents.map((a) => a.id)).toEqual(["alt"]);
    await act(async () => {
      resolve({ ok: true, lauf: B, agents: [agentEntry({ id: "neu", rev: 12 })], last: 12, laufend: ["neu"] });
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(call.mock.calls.map(([, d]) => d)).toEqual([{ since: 0 }, { since: 9 }, { since: 0 }]);
    expect(result.current.agents.map((a) => [a.id, a.rev])).toEqual([["neu", 1]]);
  });

  it("kein Dauerfeuer: nach dem Zurücksetzen genau eine sofortige Abfrage, auch wenn deren Antwort wieder einen neuen lauf trägt", async () => {
    let n = 0;
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>): Promise<ApiReply> => {
      n += 1;                                                           // jede Antwort ein anderer lauf (ständig neu gestartet)
      return { ok: true, lauf: n.toString(16).padStart(16, "0"), agents: [agentEntry({ id: `x${n}`, rev: 5, status: "fertig", ende_ts: 1 })], last: 5, laufend: [] };
    });
    const ref = { current: { call } as unknown as ApiClient };
    renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(call).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(call.mock.calls.map(([, d]) => d)).toEqual([{ since: 0 }, { since: 5 }, { since: 0 }]);   // die mit since 0 gilt
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS - 10); });
    expect(call).toHaveBeenCalledTimes(3);
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 4); });
    expect(call.mock.calls.length).toBeLessThanOrEqual(3 + 8);          // je normaler Abfrage höchstens eine sofortige
  });

  it("gleicher lauf, ein laufender fehlt in laufend: Status „unbekannt“ mit Ende jetzt; verschwindet nach der Frist vom Startbild", async () => {
    vi.setSystemTime(new Date(2026, 10, 28, 14, 0, 0));
    const L = "c".repeat(16);
    let laufend = ["a", "b"];
    const call = vi.fn(async (_type: string, data?: Record<string, unknown>): Promise<ApiReply> => ({
      ok: true, lauf: L, last: 2, laufend,
      agents: data?.since === 0 ? [agentEntry({ id: "a", rev: 1, aufgabe: "Eins" }), agentEntry({ id: "b", rev: 2, aufgabe: "Zwei" })] : [],
    }));
    const ref = { current: { call } as unknown as ApiClient };
    let seen: Agent[] = [];
    function Host() { const { agents } = useAgents(ref, true); seen = agents; return <AgentLines agents={agents} />; }
    render(<Host />);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    const texts = () => Array.from(document.querySelectorAll(".agent-line")).map((l) => l.querySelector(".agent-line-task")!.textContent + "|" + l.querySelector(".agent-line-meta")!.textContent);
    expect(texts()).toHaveLength(2);
    laufend = ["b"];                                                    // a ist im Dienst verschwunden, ohne neuen Stand
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    const a = seen.find((x) => x.id === "a")!;
    expect(a.status).toBe("unbekannt");
    expect(a.rev).toBe(1);
    expect(a.ende_ts).toBe(Date.now() / 1000);
    expect(seen.find((x) => x.id === "b")!.status).toBe("laeuft");
    expect(texts()).toContain("Eins|unbekannt");
    expect(screen.getByRole("status").textContent).toBe("1 Agent läuft");
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENT_DONE_MS); });
    expect(texts()).toEqual([expect.stringMatching(/^Zwei\|opus · /)]);
    expect(call.mock.calls.every(([, d], i) => i === 0 || (d as { since: number }).since === 2)).toBe(true);   // kein Zurücksetzen
  });

  it("laufend fehlt oder ist kaputt (älterer Dienst): laufende bleiben laufend; lauf fehlt: kein Zurücksetzen", async () => {
    const replies: unknown[] = [
      { ok: true, agents: [agentEntry({ id: "a", rev: 3 })], last: 3 },
      { ok: true, agents: [], last: 3 },
      { ok: true, agents: [], last: 3, laufend: "a" },
      { ok: true, agents: [], last: 3, laufend: [1, 2] },
      { ok: true, agents: [], last: 3, laufend: ["a", null] },
      { ok: true, lauf: 7, agents: [], last: 3, laufend: { a: 1 } },
      { ok: true, lauf: "", agents: [], last: 3 },
    ];
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>) => (replies.shift() ?? { ok: true, agents: [], last: 3 }) as ApiReply);
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    for (let i = 0; i < 7; i++) await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(call.mock.calls.map(([, d]) => (d as { since: number }).since)).toEqual([0, 3, 3, 3, 3, 3, 3, 3]);
    expect(result.current.agents.map((a) => [a.id, a.status])).toEqual([["a", "laeuft"]]);
  });

  it("gekürzte laufend-Liste (50 ids): nichts wird als „unbekannt“ geschlossen", async () => {
    const L = "d".repeat(16);
    const ids = Array.from({ length: 50 }, (_, i) => `x${i}`);
    let first = true;
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>): Promise<ApiReply> => {
      const agents = first ? [agentEntry({ id: "a", rev: 60 })] : [];
      first = false;
      return { ok: true, lauf: L, agents, last: 60, laufend: ids };
    });
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(result.current.agents.map((a) => a.status)).toEqual(["laeuft"]);
  });

  it("ruht bei verdecktem Fenster und fragt wieder, sobald es sichtbar ist", async () => {
    setHidden(true);
    const c = fakeClient(() => ({ ok: true, agents: [], last: 0 }));
    renderHook(() => useAgents(c.ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 4); });
    expect(c.call).not.toHaveBeenCalled();
    setHidden(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS); });
    expect(c.call).toHaveBeenCalledTimes(1);
  });

  it("ohne Freigabe (kein Sprachdienst) keine Abfrage; beim Abbau keine Zeitgeber übrig", async () => {
    const c = fakeClient(() => ({ ok: true, agents: [], last: 0 }));
    const { rerender, unmount } = renderHook(({ on }) => useAgents(c.ref, on), { initialProps: { on: false } });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 3); });
    expect(c.call).not.toHaveBeenCalled();
    rerender({ on: true });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(c.call).toHaveBeenCalledTimes(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("älterer Dienst (unknown_type): supported false, keine weitere Abfrage", async () => {
    const c = fakeClient(() => ({ ok: false, error: "unknown_type" }));
    const { result } = renderHook(() => useAgents(c.ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 5); });
    expect(c.call).toHaveBeenCalledTimes(1);
    expect(result.current.supported).toBe(false);
    expect(result.current.agents).toEqual([]);
  });

  it("andere Fehler (offline, timeout) beenden die Abfrage nicht", async () => {
    const c = fakeClient(() => ({ ok: false, error: "timeout" }));
    const { result } = renderHook(() => useAgents(c.ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 2); });
    expect(c.call).toHaveBeenCalledTimes(3);
    expect(result.current.supported).toBe(true);
  });
});

// ----- In der App (echte Zeitgeber, Mock-Backend) -----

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
const talking = (more: (m: MockSocket) => void = () => {}) => (m: MockSocket) => { m.voice = { active: true, state: "idle", level: 0 }; more(m); };
const sentOf = (m: MockSocket, type: string) => m.sent.filter((x) => (x as { type: string }).type === type);
const stageLines = () => Array.from(document.querySelectorAll(".stage .agent-line"));

describe("Agenten in der App", () => {
  it("Startbild: Zeilen unter der Statuszeile, Update per rev ersetzt statt zu verdoppeln, „fertig“ verschwindet", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => {
      m.agentStart({ id: "a1", aufgabe: "Tests ausführen", modell: "opus", start_ts: Date.now() / 1000 - 5 });
      m.agentStart({ id: "a2", aufgabe: "Quellen suchen", modell: "sonnet" });
    }));
    await waitFor(() => expect(stageLines()).toHaveLength(2));
    const stage = document.querySelector(".stage-core")!;
    expect(stage.querySelector(".line")!.compareDocumentPosition(stage.querySelector(".agent-lines")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    act(() => { sock.current!.agentChange("a1", { status: "fertig" }); });
    await waitFor(() => expect(stageLines().map((l) => l.textContent)).toContain("Tests ausführenfertig"), { timeout: 4000 });
    expect(stageLines()).toHaveLength(2);
    await waitFor(() => expect(stageLines()).toHaveLength(1), { timeout: AGENT_DONE_MS + 3000 });
    expect(stageLines()[0].textContent).toContain("Quellen suchen");
  }, 15_000);

  it("Übersicht: Kasten mit Zähler; ein neuer Stand ersetzt die Zeile", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => { m.agentStart({ id: "a1", aufgabe: "Tests ausführen", typ: "test-manager" }); }));
    await waitFor(() => expect(sentOf(sock.current!, "agents.get").length).toBeGreaterThan(0));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übersicht" })); });
    const box = () => screen.getByRole("region", { name: "Agenten" });
    await waitFor(() => expect(within(box()).getByText("Tests ausführen")).toBeInTheDocument());
    expect(within(box()).getByText("1 laufen · 1 gesamt")).toBeInTheDocument();
    act(() => { sock.current!.agentChange("a1", { status: "fehler" }); });
    await waitFor(() => expect(within(box()).getByText("Fehler")).toBeInTheDocument(), { timeout: 4000 });
    expect(within(box()).getAllByRole("listitem")).toHaveLength(1);
    expect(within(box()).getByText("1 gesamt")).toBeInTheDocument();
  });

  it("Neustart des Sprachdienstes (Mock): alte Zeilen verschwinden, nur der neue Agent steht da", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => {
      m.agentStart({ id: "a1", aufgabe: "Alt eins" });
      m.agentStart({ id: "a2", aufgabe: "Alt zwei" });
      m.agentChange("a2", { aufgabe: "Alt zwei" });
    }));
    await waitFor(() => expect(stageLines()).toHaveLength(2));
    act(() => { sock.current!.agentRestart(); sock.current!.agentStart({ id: "b1", aufgabe: "Neu" }); });
    await waitFor(() => expect(stageLines().map((l) => l.querySelector(".agent-line-task")!.textContent)).toEqual(["Neu"]), { timeout: 4000 });
    const gets = sentOf(sock.current!, "agents.get").map((m) => (m as { since: number }).since);
    expect(gets.slice(-2)).toEqual([3, 0]);
  }, 10_000);

  it("Übersicht ohne Agenten: leerer Zustand", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking());
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übersicht" })); });
    await waitFor(() => expect(screen.getByText("Noch keine Agenten in dieser Sitzung.")).toBeInTheDocument());
  });

  it("kleines Fenster: nur der Zähler „2 Agenten“", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => { m.agentStart({ id: "a1", aufgabe: "Eins" }); m.agentStart({ id: "a2", aufgabe: "Zwei" }); }));
    await waitFor(() => expect(stageLines()).toHaveLength(2));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Klein" })); });
    const small = screen.getByRole("region", { name: "Kleines Fenster" });
    const count = within(small).getByText("2 Agenten");
    expect(count).toHaveAttribute("title", expect.stringMatching(/^2 Agenten laufen: (Eins, Zwei|Zwei, Eins)$/));
    expect(small.querySelector(".agent-line")).toBeNull();
  });

  it("älterer Dienst ohne agents.get: keine Anzeige, keine Fehlermeldung, die Abfrage endet", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => { m.agentsSupported = false; }));
    await waitFor(() => expect(sentOf(sock.current!, "agents.get")).toHaveLength(1));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übersicht" })); });
    await waitFor(() => expect(sentOf(sock.current!, "voice.state").length).toBeGreaterThan(15), { timeout: 8000 });
    expect(sentOf(sock.current!, "agents.get")).toHaveLength(1);
    expect(screen.queryByRole("region", { name: "Agenten" })).toBeNull();
    expect(screen.queryByText(/Agent/)).toBeNull();
    expect(document.querySelector(".agent-lines")).toBeNull();
    expect(document.querySelector(".toast")!.textContent).toBe("");
  });

  it("ohne Sprachdienst keine Abfrage und keine Zeilen", async () => {
    const sock: { current?: MockSocket } = {};
    await start(sock, (m) => { m.agentStart({ id: "a1", aufgabe: "Eins" }); });
    await waitFor(() => expect(sentOf(sock.current!, "voice.state").length).toBeGreaterThan(5), { timeout: 4000 });
    expect(sentOf(sock.current!, "agents.get")).toHaveLength(0);
    expect(stageLines()).toHaveLength(0);
  });

  it("Sicherheit: HTML und Steuerzeichen nur als Text, id nie in id/class/style; keine Wirkung, gesendet wird nur agents.get", async () => {
    const fetchSpy = vi.fn();
    const wsSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    vi.stubGlobal("WebSocket", wsSpy);
    const store = [vi.spyOn(Storage.prototype, "setItem"), vi.spyOn(Storage.prototype, "getItem"), vi.spyOn(Storage.prototype, "removeItem")];
    const evil = `<img src=x onerror="alert(1)">‮<b>fett</b>\u0000`;
    const sock: { current?: MockSocket } = {};
    await start(sock, talking((m) => {
      m.agentStart({ id: `zz"><script>x</script>`, aufgabe: evil, typ: "<i>typ</i>", modell: "url(#a)" });
    }));
    await waitFor(() => expect(stageLines()).toHaveLength(1));
    const line = stageLines()[0];
    expect(line.querySelector(".agent-line-task")!.textContent).toBe(`<img src=x onerror="alert(1)"><b>fett</b>`);
    expect(document.querySelector("img[src='x'], script, b, i")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Übersicht" })); });
    await waitFor(() => expect(screen.getByRole("region", { name: "Agenten" })).toBeInTheDocument());
    expect(within(screen.getByRole("region", { name: "Agenten" })).getByText(/<i>typ<\/i> · url\(#a\)/)).toBeInTheDocument();
    for (const el of Array.from(document.querySelectorAll("*"))) {
      for (const at of ["id", "class", "style"]) expect(el.getAttribute(at) ?? "").not.toMatch(/zz|script|url\(#a\)/);
    }
    // Tastatur und Klicks auf die Bausteine: nichts wird gesendet
    const before = JSON.stringify(sock.current!.sent.filter((x) => !POLLS.has((x as { type: string }).type)));
    const box = screen.getByRole("region", { name: "Agenten" });
    await act(async () => {
      for (const li of Array.from(box.querySelectorAll("li, .agent-chip"))) { fireEvent.click(li); fireEvent.keyDown(li, { key: "Enter" }); }
    });
    expect(JSON.stringify(sock.current!.sent.filter((x) => !POLLS.has((x as { type: string }).type)))).toBe(before);
    expect(before).toBe("[]");
    // agents.get trägt nur since (und den Typ, das Token)
    for (const m of sentOf(sock.current!, "agents.get")) expect(Object.keys(m as object).sort()).toEqual(["since", "token", "type"]);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(wsSpy).not.toHaveBeenCalled();
    for (const s of store) expect(s).not.toHaveBeenCalled();
  });
});


// ----- Ergänzt vom Test-Manager: Abbau, kaputte Antworten, viele und alte Einträge, Fehlerzustände, Zeitgeber -----

describe("Abfrage (useAgents): Grenzen", () => {
  beforeEach(() => { vi.useFakeTimers(); });

  it("Abbau während einer offenen Abfrage: keine neue Abfrage, kein Zeitgeber, kein neuer Zustand", async () => {
    let resolve: (r: ApiReply) => void = () => {};
    const call = vi.fn((_type: string, _data?: Record<string, unknown>) => new Promise<ApiReply>((r) => { resolve = r; }));
    const ref = { current: { call } as unknown as ApiClient };
    const { result, unmount } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(call).toHaveBeenCalledTimes(1);
    unmount();
    await act(async () => {
      resolve({ ok: true, agents: [agentEntry({ id: "a", rev: 1 })], last: 1 });
      await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 3);
    });
    expect(call).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
    expect(result.current.agents).toEqual([]);
  });

  it("wird die Abfrage abgeschaltet (Sprachdienst weg), endet sie ohne Zeitgeber und beginnt beim Einschalten wieder", async () => {
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>): Promise<ApiReply> => ({ ok: true, agents: [], last: 0 }));
    const ref = { current: { call } as unknown as ApiClient };
    const { rerender } = renderHook(({ on }) => useAgents(ref, on), { initialProps: { on: true } });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(call).toHaveBeenCalledTimes(1);
    rerender({ on: false });
    expect(vi.getTimerCount()).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 4); });
    expect(call).toHaveBeenCalledTimes(1);
    rerender({ on: true });
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(call).toHaveBeenCalledTimes(2);
  });

  it("kaputte Antworten ändern nichts: keine Einträge, since bleibt, die Abfrage läuft weiter", async () => {
    const replies: (ApiReply | undefined)[] = [
      { ok: true, agents: "viele", last: 5 } as unknown as ApiReply,
      { ok: true, agents: [null, "x", { id: "", rev: 1 }, { id: "a", rev: -1 }, { id: "b", rev: 1.5 }], last: "9" } as unknown as ApiReply,
      { ok: true } as ApiReply,
      { ok: true, agents: [], last: Number.NaN } as unknown as ApiReply,
      undefined,
    ];
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>) => replies.shift() ?? ({ ok: true, agents: [], last: 0 } as ApiReply));
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_IDLE_MS * 5 + 10); });
    expect(call.mock.calls.length).toBeGreaterThanOrEqual(6);
    expect(call.mock.calls.every(([, d]) => (d as { since: number }).since === 0)).toBe(true);
    expect(result.current.agents).toEqual([]);
    expect(result.current.supported).toBe(true);
  });

  it("since sinkt nie: die höchste rev aus Einträgen und last zählt", async () => {
    const replies: ApiReply[] = [
      { ok: true, agents: [agentEntry({ id: "a", rev: 7 })], last: 3 },
      { ok: true, agents: [], last: 12 },
      { ok: true, agents: [agentEntry({ id: "a", rev: 4, status: "fertig" })], last: 12 },   // last ist die höchste rev des Dienstes
    ];
    const call = vi.fn(async (_type: string, _data?: Record<string, unknown>) => replies.shift() ?? ({ ok: true, agents: [], last: 12 } as ApiReply));
    const ref = { current: { call } as unknown as ApiClient };
    const { result } = renderHook(() => useAgents(ref, true));
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    await act(async () => { await vi.advanceTimersByTimeAsync(AGENTS_POLL_MS); });
    expect(call.mock.calls.map(([, d]) => (d as { since: number }).since)).toEqual([0, 7, 12, 12]);
    expect(result.current.agents.map((a) => [a.id, a.rev, a.status])).toEqual([["a", 7, "laeuft"]]);   // ältere rev ersetzt nicht
  });
});

describe("Viele, alte und fehlerhafte Einträge", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date(2026, 10, 28, 14, 0, 0)); });

  it("mergeAgents: über 100 fallen nur die ältesten beendeten weg, laufende nie", () => {
    const t = Date.now() / 1000;
    const running = Array.from({ length: 30 }, (_, i) => agent({ id: `r${i}`, rev: i + 1, start_ts: t - 9000 + i }));
    const done = Array.from({ length: 90 }, (_, i) => agent({ id: `d${i}`, rev: 100 + i, status: "fertig", start_ts: t - 5000 + i, ende_ts: t - 4000 }));
    const list = mergeAgents([], [...running, ...done]);
    expect(list).toHaveLength(100);
    expect(list.filter((a) => a.status === "laeuft")).toHaveLength(30);
    const kept = new Set(list.map((a) => a.id));
    expect(Array.from({ length: 20 }, (_, i) => kept.has(`d${i}`)).every((x) => !x)).toBe(true);   // die 20 ältesten beendeten
    expect(kept.has("d20") && kept.has("d89")).toBe(true);
    expect(list.map((a) => a.start_ts)).toEqual([...list.map((a) => a.start_ts)].sort((x, y) => (y ?? 0) - (x ?? 0)));
  });

  it("Übersicht mit nur alten Einträgen: feste Dauer, kein Takt; unbekannter Status und fehlende Zeiten als Wort", () => {
    const t = Date.now() / 1000 - 86_400;
    const list = mergeAgents([], [
      agent({ id: "a", rev: 1, aufgabe: "Gestern", status: "fertig", start_ts: t, ende_ts: t + 125 }),
      parseAgent({ id: "b", rev: 2, aufgabe: "", typ: "", modell: "", status: "verschollen", start_ts: null, ende_ts: null })!,
    ]);
    render(<AgentsPanel agents={list} />);
    const items = within(screen.getByRole("list", { name: "Agenten" })).getAllByRole("listitem");
    expect(items[0].querySelector(".agent-meta")!.textContent).toContain("Dauer 2:05");
    expect(items[1].querySelector(".agent-chip")!.textContent).toBe("unbekannt");
    expect(items[1].querySelector(".agent-chip svg")).not.toBeNull();
    expect(items[1].querySelector(".agent-task")!.textContent).toBe("ohne Beschreibung");
    expect(items[1].querySelector(".agent-meta")!.textContent).toBe("Typ unbekannt · Modell unbekannt · Start unbekannt · Dauer unbekannt");
    expect(screen.getByText("2 gesamt")).toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
    act(() => { vi.advanceTimersByTime(3_600_000); });
    expect(items[0].querySelector(".agent-meta")!.textContent).toContain("Dauer 2:05");
  });

  it("Startbild: „abgebrochen“ und unbekannter Status nach einem laufenden zeigen das Wort und verschwinden nach der Frist", () => {
    const a = agent({ id: "a", rev: 1, aufgabe: "Eins" });
    const b = agent({ id: "b", rev: 1, aufgabe: "Zwei" });
    const { rerender } = render(<AgentLines agents={[a, b]} />);
    const ended = [{ ...a, rev: 2, status: "abgebrochen" as const, ende_ts: Date.now() / 1000 }, { ...b, rev: 2, status: "unbekannt" as const }];
    rerender(<AgentLines agents={ended} />);
    const texts = () => Array.from(document.querySelectorAll(".agent-line")).map((l) => l.textContent);
    expect(texts()).toEqual(expect.arrayContaining(["Einsabgebrochen", "Zweiunbekannt"]));
    expect(screen.getByRole("status").textContent).toBe("");
    act(() => { vi.advanceTimersByTime(AGENT_DONE_MS / 2); });
    rerender(<AgentLines agents={ended.map((x) => ({ ...x, rev: 3 }))} />);              // neuer Stand verlängert die Frist nicht
    act(() => { vi.advanceTimersByTime(AGENT_DONE_MS / 2); });
    expect(texts()).toEqual([]);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("Startbild: nur alte, nie laufend gesehene Einträge: keine Zeile und kein Zeitgeber", () => {
    const t = Date.now() / 1000;
    render(<AgentLines agents={[1, 2, 3].map((i) => agent({ id: `x${i}`, rev: i, status: i === 2 ? "fehler" : "fertig", start_ts: t - 600, ende_ts: t - 500 }))} />);
    expect(document.querySelectorAll(".agent-line")).toHaveLength(0);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("leere und sehr lange Aufgaben: Ersatztext, Länge begrenzt, Zeile bleibt eine Zeile", () => {
    const long = parseAgent(agentEntry({ id: "l", rev: 1, aufgabe: "Wort ".repeat(400) + "\n\n" + "x".repeat(400) }))!;
    const empty = parseAgent(agentEntry({ id: "e", rev: 1, aufgabe: "\u0000​‮" }))!;
    expect(Array.from(long.aufgabe).length).toBeLessThanOrEqual(200);
    expect(long.aufgabe).not.toMatch(/[\n\r\t]/);
    expect(empty.aufgabe).toBe("");
    render(<AgentLines agents={[long, empty]} />);
    const tasks = Array.from(document.querySelectorAll(".agent-line-task")).map((x) => x.textContent);
    expect(tasks).toContain("ohne Beschreibung");
    expect(tasks).toContain(long.aufgabe);
  });

  it("kleines Fenster mit vielen laufenden: nur der Zähler, title höchstens 500 Zeichen", () => {
    const many = Array.from({ length: 40 }, (_, i) => agent({ id: `m${i}`, rev: i + 1, aufgabe: `Sehr lange Teilaufgabe Nummer ${i} `.repeat(4) }));
    const { container } = render(<AgentCount agents={[...many, agent({ id: "leer", rev: 99, aufgabe: "" })]} />);
    expect(container.textContent).toBe("41 Agenten");
    const title = container.firstElementChild!.getAttribute("title")!;
    expect(title.length).toBeLessThanOrEqual(500);
    expect(title.startsWith("41 Agenten laufen: ")).toBe(true);
    expect(container.querySelectorAll("li, .agent-line")).toHaveLength(0);
  });

  it("Dauer: nie negativ (Uhr des Rechners hinter der Startzeit), beendet ohne Ende „unbekannt“", () => {
    expect(durationText({ start_ts: 1000, ende_ts: null, status: "laeuft" }, 900_000)).toBe("0:00");
    expect(durationText({ start_ts: 1000, ende_ts: 990, status: "fertig" }, 0)).toBe("0:00");
    expect(durationText({ start_ts: 1000, ende_ts: null, status: "abgebrochen" }, 2_000_000)).toBe("unbekannt");
  });
});
