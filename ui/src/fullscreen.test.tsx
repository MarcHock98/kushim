import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { ApiClient } from "./lib/api";
import { STATE_VIEW } from "./lib/avatarState";
import { MockSocket } from "./lib/mock";

// Vollbild des App-Fensters: Knopf im Kopf und F11. Nur in der App (Tauri), nur im großen Fenster; ins kleine Fenster aus dem
// Vollbild verlässt der Rustteil das Vollbild selbst (Plan in set_compact) und stellt es beim Zurück wieder her.

const { invoke } = vi.hoisted(() => ({ invoke: vi.fn(async (_cmd: string, _args?: unknown) => undefined as unknown) }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

const TOKEN = "t".repeat(43);
const POLLS = new Set(["safety.status", "voice.state", "approvals.get", "transcript.get", "safety.overview", "stage.get", "usage.get",
  "dashboard.get", "system.stats", "claude.folder_list", "memory.search", "setup.status", "setup.checks", "werkstatt.get", "agents.get",
  "name.get"]);                                          // Rufname beim Verbinden (nur lesen)

const tauri = (on: boolean) => {
  const w = window as unknown as Record<string, unknown>;
  if (on) w.__TAURI_INTERNALS__ = {}; else delete w.__TAURI_INTERNALS__;
};
const winCalls = () => invoke.mock.calls.map(([cmd, args]) => `${cmd}${(args as { on?: boolean } | undefined)?.on === undefined ? "" : `:${(args as { on: boolean }).on}`}`);
const fullCalls = () => winCalls().filter((c) => c.startsWith("set_fullscreen"));

beforeEach(() => { invoke.mockReset(); invoke.mockImplementation(async () => undefined); });
afterEach(() => { cleanup(); tauri(false); vi.restoreAllMocks(); });

async function start(sock: { current?: MockSocket } = {}) {
  render(<App load={async () => ({
    client: new ApiClient({ port: 5000, token: TOKEN }, (u) => { sock.current = new MockSocket(u, TOKEN); return sock.current; }),
  })} />);
  await waitFor(() => expect(screen.getAllByText(STATE_VIEW.idle.label).length).toBeGreaterThan(0));
  await waitFor(() => expect(winCalls()).toContain("is_fullscreen"));
  return sock;
}
/** Taste drücken; gibt zurück, ob die Seite die Standardwirkung unterdrückt hat. */
const press = async (init: KeyboardEventInit) => {
  let prevented = false;
  await act(async () => { prevented = !fireEvent.keyDown(window, init); });
  return prevented;
};
const fullButton = () => screen.getByRole("button", { name: /^Vollbild/ });
const actions = (m: MockSocket) => m.sent.map((x) => (x as { type: string }).type).filter((t) => !POLLS.has(t));

describe("Vollbild-Knopf im Kopf", () => {
  it("heißt „Vollbild“, schaltet per set_fullscreen um, heißt dann „Vollbild beenden“ mit aria-pressed; der Fokus bleibt", async () => {
    tauri(true);
    const sock = await start();
    const b = fullButton();
    expect(b).toHaveAccessibleName("Vollbild");
    expect(b).toHaveAttribute("aria-pressed", "false");
    expect(b).toHaveAttribute("title", "Vollbild (F11)");
    expect(b.querySelector("svg")).not.toBeNull();                                      // Symbol plus Wort
    b.focus();
    await act(async () => { fireEvent.click(b); });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true"]));
    expect(fullButton()).toHaveAccessibleName("Vollbild beenden");
    expect(fullButton()).toHaveAttribute("aria-pressed", "true");
    expect(fullButton()).toHaveAttribute("title", "Vollbild beenden (F11)");
    expect(fullButton()).toHaveFocus();
    await act(async () => { fireEvent.click(fullButton()); });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true", "set_fullscreen:false"]));
    expect(fullButton()).toHaveAccessibleName("Vollbild");
    expect(fullButton()).toHaveAttribute("aria-pressed", "false");
    expect(fullButton()).toHaveFocus();
    expect(actions(sock.current!)).toEqual([]);                                         // nichts ans Backend
  });

  it("steht neben „Klein“, vor NOTAUS", async () => {
    tauri(true);
    await start();
    const head = document.querySelector(".head")!;
    const names = [...head.querySelectorAll("button")].map((x) => x.textContent);
    expect(names.indexOf("Vollbild") + 1).toBe(names.indexOf("Klein"));
    expect(names[names.length - 1]).toContain("NOTAUS");
  });

  it("übernimmt beim Laden den Zustand des Fensters (Start mit --fullscreen oder F5 im Vollbild)", async () => {
    tauri(true);
    invoke.mockImplementation(async (cmd: string) => (cmd === "is_fullscreen" ? true : undefined));
    await start();
    await waitFor(() => expect(fullButton()).toHaveAccessibleName("Vollbild beenden"));
    expect(fullButton()).toHaveAttribute("aria-pressed", "true");
    await act(async () => { fireEvent.click(fullButton()); });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:false"]));
  });

  it("eine unbrauchbare Antwort auf is_fullscreen ändert nichts", async () => {
    tauri(true);
    invoke.mockImplementation(async (cmd: string) => (cmd === "is_fullscreen" ? "ja" : undefined));
    await start();
    expect(fullButton()).toHaveAccessibleName("Vollbild");
  });

  it("misslingt der Befehl, zeigt der Knopf wieder den alten Zustand", async () => {
    tauri(true);
    invoke.mockImplementation(async (cmd: string) => { if (cmd === "set_fullscreen") throw new Error("window"); return undefined; });
    await start();
    await act(async () => { fireEvent.click(fullButton()); });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true"]));
    await waitFor(() => expect(fullButton()).toHaveAccessibleName("Vollbild"));
    expect(fullButton()).toHaveAttribute("aria-pressed", "false");
  });
});

describe("F11", () => {
  it("schaltet um und unterdrückt die Standardwirkung; der Fokus bleibt, wo er war", async () => {
    tauri(true);
    const sock = await start();
    const nav = screen.getByRole("button", { name: "Übersicht" });
    nav.focus();
    expect(await press({ key: "F11" })).toBe(true);
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true"]));
    expect(fullButton()).toHaveAttribute("aria-pressed", "true");
    expect(nav).toHaveFocus();
    expect(await press({ key: "F11" })).toBe(true);
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true", "set_fullscreen:false"]));
    expect(nav).toHaveFocus();
    expect(actions(sock.current!)).toEqual([]);
  });

  it("mit Strg, Alt oder Meta nicht (bleibt dem Browser); gehaltene Taste schaltet nicht immer wieder", async () => {
    tauri(true);
    await start();
    for (const mod of [{ ctrlKey: true }, { altKey: true }, { metaKey: true }, { ctrlKey: true, shiftKey: true }]) {
      expect(await press({ key: "F11", ...mod })).toBe(false);
    }
    expect(fullCalls()).toEqual([]);
    expect(await press({ key: "F11", repeat: true })).toBe(true);
    expect(fullCalls()).toEqual([]);
    expect(fullButton()).toHaveAttribute("aria-pressed", "false");
  });

  it("Esc beendet das Vollbild nicht", async () => {
    tauri(true);
    await start();
    await press({ key: "F11" });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true"]));
    expect(await press({ key: "Escape" })).toBe(false);
    await act(async () => { fireEvent.keyDown(fullButton(), { key: "Escape" }); });
    expect(fullCalls()).toEqual(["set_fullscreen:true"]);
    expect(fullButton()).toHaveAccessibleName("Vollbild beenden");
  });
});

describe("Vollbild und kleines Fenster", () => {
  it("im kleinen Fenster ohne Wirkung: F11 tut nichts und bleibt dem Browser, der Knopf ist nicht zu sehen", async () => {
    tauri(true);
    await start();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Klein" })); });
    expect(screen.queryByRole("button", { name: /^Vollbild/ })).toBeNull();
    expect(await press({ key: "F11" })).toBe(false);
    expect(fullCalls()).toEqual([]);
  });

  it("„Klein“ aus dem Vollbild: nur set_compact (der Rustteil verlässt das Vollbild zuerst); „Groß“ stellt es wieder her", async () => {
    tauri(true);
    await start();
    await act(async () => { fireEvent.click(fullButton()); });
    await waitFor(() => expect(fullCalls()).toEqual(["set_fullscreen:true"]));
    invoke.mockClear();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Klein" })); });
    await waitFor(() => expect(winCalls()).toEqual(["set_compact:true"]));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Groß" })); });
    await waitFor(() => expect(winCalls()).toEqual(["set_compact:true", "set_compact:false"]));
    expect(fullButton()).toHaveAccessibleName("Vollbild beenden");                      // wie vorher: wieder im Vollbild
    expect(fullButton()).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Klein" })).toHaveFocus();
    await press({ key: "F11" });
    await waitFor(() => expect(winCalls()).toEqual(["set_compact:true", "set_compact:false", "set_fullscreen:false"]));
  });

  it("Strg+Umschalt+M aus dem Vollbild genauso; ohne Vollbild vorher bleibt es nach „Groß“ normal", async () => {
    tauri(true);
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    await start();
    await press({ key: "F11" });
    invoke.mockClear();
    await press({ key: "M", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(winCalls()).toEqual(["set_compact:true"]));
    await press({ key: "M", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(winCalls()).toEqual(["set_compact:true", "set_compact:false"]));
    expect(fullButton()).toHaveAttribute("aria-pressed", "true");
    await press({ key: "F11" });                                                        // Vollbild aus, dann klein und groß
    await press({ key: "M", ctrlKey: true, shiftKey: true });
    await press({ key: "M", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(winCalls().slice(2)).toEqual(["set_fullscreen:false", "set_compact:true", "set_compact:false"]));
    expect(fullButton()).toHaveAttribute("aria-pressed", "false");
  });
});

describe("ohne Tauri (Browser, Mock)", () => {
  it("kein Knopf, F11 ohne Wirkung und ohne Fehler, kein Fensterbefehl", async () => {
    const err = vi.spyOn(console, "error");
    render(<App load={async () => ({
      client: new ApiClient({ port: 5000, token: TOKEN }, (u) => new MockSocket(u, TOKEN)),
    })} />);
    await waitFor(() => expect(screen.getAllByText(STATE_VIEW.idle.label).length).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: /^Vollbild/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Klein" })).toBeInTheDocument();
    expect(await press({ key: "F11" })).toBe(false);                                    // bleibt dem Browser
    expect(invoke).not.toHaveBeenCalled();
    expect(err).not.toHaveBeenCalled();
  });
});
