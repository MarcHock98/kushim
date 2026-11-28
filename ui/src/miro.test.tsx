import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { parseMiro } from "./components/SecurityPanel";
import { ApiClient } from "./lib/api";
import { STATE_VIEW } from "./lib/avatarState";
import { MockSocket } from "./lib/mock";

// Miro-Anzeige: Plakette „Miro an“ in der Kopfzeile und Zeile „Miro“ unter Sicherheit. Nur lesen (safety.overview, Feld miro).

const TOKEN = "t".repeat(43);
const INVALID = "Miro-Schalter ungültig (nur true oder false), Miro bleibt aus";
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function start(miro: unknown | "fehlt") {
  const sock: { current?: MockSocket } = {};
  const loader = async () => ({
    client: new ApiClient({ port: 5000, token: TOKEN }, (u) => {
      sock.current = new MockSocket(u, TOKEN);
      if (miro === "fehlt") delete sock.current.overview.miro;
      else sock.current.overview.miro = miro;
      return sock.current;
    }),
  });
  render(<App load={loader} />);
  await waitFor(() => screen.getAllByText(STATE_VIEW.idle.label));
  await waitFor(() => expect(sock.current!.sent.some((m) => (m as { type: string }).type === "safety.overview")).toBe(true));
  return sock;
}

async function security() {
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Sicherheit" })); });
  await waitFor(() => screen.getByLabelText("Sicherheitsstatus"));
  await waitFor(() => document.querySelector(".sec-list"));
}

const head = () => document.querySelector(".head") as HTMLElement;
const badge = () => head().querySelector(".miro-chip");
const miroRow = () => Array.from(document.querySelectorAll(".sec-row")).find((r) => r.querySelector(".sec-label")?.textContent === "Miro") ?? null;

describe("parseMiro", () => {
  it("nimmt nur aktiv als Wahrheitswert, Hinweis nur als Text, sonst null", () => {
    expect(parseMiro({ miro: { aktiv: true, hinweis: "" } })).toEqual({ aktiv: true, hinweis: "" });
    expect(parseMiro({ miro: { aktiv: false, hinweis: INVALID } })).toEqual({ aktiv: false, hinweis: INVALID });
    expect(parseMiro({ miro: { aktiv: false, hinweis: 3 } })).toEqual({ aktiv: false, hinweis: "" });
    expect(parseMiro({ miro: { aktiv: false, hinweis: "x".repeat(500) } })!.hinweis).toHaveLength(200);
    for (const bad of [undefined, null, "an", true, { aktiv: "true" }, { aktiv: 1 }, {}]) expect(parseMiro({ miro: bad })).toBeNull();
    expect(parseMiro(null)).toBeNull();
    expect(parseMiro({})).toBeNull();
  });
});

describe("Miro in der Kopfzeile", () => {
  it("aus (Standard im Mock): keine Plakette, Kopfzeile wie bisher", async () => {
    const m = new MockSocket("ws://x", TOKEN);
    expect(m.overview.miro).toEqual({ aktiv: false, hinweis: "" });
    m.close?.();
    await start({ aktiv: false, hinweis: "" });
    expect(badge()).toBeNull();
    expect(head().textContent).not.toMatch(/Miro/);
  });

  it("an: Plakette „Miro an“ als Wort neben dem Namen, vor NOTAUS, kein Bedienelement", async () => {
    await start({ aktiv: true, hinweis: "" });
    await waitFor(() => expect(badge()).not.toBeNull());
    expect(badge()!.textContent).toBe("Miro an");
    expect(badge()!.tagName).toBe("SPAN");
    expect(badge()!.getAttribute("tabindex")).toBeNull();
    expect(badge()!.getAttribute("title")).toBe("Miro an: Lesen ohne Rückfrage, Ändern nur mit Freigabe, Teilen gesperrt");
    const kids = Array.from(head().children);
    expect(kids.indexOf(head().querySelector(".brand")!)).toBeLessThan(kids.indexOf(badge()!));
    const kill = within(head()).getByRole("button", { name: "NOTAUS" });
    expect(kids.indexOf(badge()!)).toBeLessThan(kids.indexOf(kill));
  });

  it("ungültig, Feld fehlt oder kaputt: keine Plakette", async () => {
    for (const miro of [{ aktiv: false, hinweis: INVALID }, "fehlt", { aktiv: "true", hinweis: "" }]) {
      await start(miro);
      await new Promise((r) => setTimeout(r, 50));
      expect(badge()).toBeNull();
      cleanup();
    }
  });
});

describe("Miro unter Sicherheit", () => {
  it("aus: Zeile „Miro“ mit „aus“, ohne Hinweis", async () => {
    await start({ aktiv: false, hinweis: "" });
    await security();
    await waitFor(() => expect(miroRow()).not.toBeNull());
    expect(miroRow()!.querySelector(".sec-val")!.textContent!.trim()).toBe("aus");
    expect(miroRow()!.querySelector(".sec-note")).toBeNull();
    expect(miroRow()!.className).toContain("tone-ok");
  });

  it("an: Regeln als Wort und darunter klein die Anmeldung", async () => {
    await start({ aktiv: true, hinweis: "" });
    await security();
    await waitFor(() => expect(miroRow()).not.toBeNull());
    const val = miroRow()!.querySelector(".sec-val")!;
    expect(val.textContent).toContain("an: Lesen ohne Rückfrage, Ändern nur mit Freigabe, Teilen gesperrt");
    expect(val.querySelector(".sec-note")!.textContent).toBe("Anmeldung im Fenster kushim-Claude mit /mcp.");
  });

  it("ungültiger Eintrag: „aus“ und darunter der Hinweistext", async () => {
    await start({ aktiv: false, hinweis: INVALID });
    await security();
    await waitFor(() => expect(miroRow()).not.toBeNull());
    const val = miroRow()!.querySelector(".sec-val")!;
    expect(val.textContent!.replace(INVALID, "").trim()).toBe("aus");
    expect(val.querySelector(".sec-note")!.textContent).toBe(INVALID);
    expect(miroRow()!.className).toContain("tone-warn");
  });

  it("älterer Dienst ohne das Feld: keine Zeile, die übrigen bleiben", async () => {
    await start("fehlt");
    await security();
    expect(screen.getByText(/0 €, gesperrt/)).toBeInTheDocument();
    expect(miroRow()).toBeNull();
    expect(document.querySelector(".security")!.textContent).not.toMatch(/Miro/);
  });

  it("Hinweis nur als Text, nie in id/class/style; Klicks und Tasten senden nichts, kein Speicher, kein Netz", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    const store = [vi.spyOn(Storage.prototype, "setItem"), vi.spyOn(Storage.prototype, "getItem"), vi.spyOn(Storage.prototype, "removeItem")];
    const evil = `<img src=x onerror="alert(1)"><b>zz</b> url(#a)`;
    const sock = await start({ aktiv: false, hinweis: evil });
    await security();
    await waitFor(() => expect(miroRow()).not.toBeNull());
    expect(miroRow()!.querySelector(".sec-note")!.textContent).toBe(evil);
    expect(document.querySelector(".security img, .security b")).toBeNull();
    for (const el of Array.from(document.querySelectorAll("*"))) {
      for (const at of ["id", "class", "style"]) expect(el.getAttribute(at) ?? "").not.toMatch(/zz|url\(#a\)|onerror/);
    }
    expect(document.querySelector(".security button")).toBeNull();
    const effect = () => sock.current!.sent.map((x) => (x as { type: string }).type)
      .filter((t) => !/\.(get|state|status|overview|stats|checks|list|search)$/.test(t));
    const before = JSON.stringify(effect());
    await act(async () => {
      for (const el of [miroRow()!, ...Array.from(miroRow()!.querySelectorAll("*"))]) { fireEvent.click(el); fireEvent.keyDown(el, { key: "Enter" }); }
    });
    expect(JSON.stringify(effect())).toBe(before);
    expect(sock.current!.sent.some((x) => /miro/i.test((x as { type: string }).type))).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
    for (const s of store) expect(s).not.toHaveBeenCalled();
  });

  it("Plakette verschwindet, wenn der Dienst Miro aus meldet", async () => {
    const sock = await start({ aktiv: true, hinweis: "" });
    await waitFor(() => expect(badge()).not.toBeNull());
    sock.current!.overview.miro = { aktiv: false, hinweis: "" };
    await security();                                     // Wechsel nach Sicherheit fragt sofort neu ab
    await waitFor(() => expect(badge()).toBeNull());
    expect(miroRow()!.querySelector(".sec-val")!.textContent!.trim()).toBe("aus");
  });
});
