import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { KILLED_TEXT, parseEntry, type Entry } from "./components/Transcript";
import { YOU_LINE_HOLD_MS, YOU_LINE_OUT_MS, YouLine } from "./components/YouLine";
import { transcriptEntry, type MockEntry } from "./lib/mock";

// Die Stildatei als Text (Vitest lädt CSS ohne Inhalt): nur lesen, im Test, aus dem eigenen Ordner.
const nodeFs = "node:fs";
const { readFileSync } = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(p: string, enc: string): string };
const css = readFileSync("src/styles/app.css", "utf-8").replace(/\r\n/g, "\n");   // Vitest läuft im Ordner ui

// Zeile „Du: …“ auf dem Startbild: erscheint bei jeder neuen Eingabe, verblasst nach einer Weile, Notaus zeigt den festen Text.

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

const now = () => Date.now() / 1000;
const entry = (p: Partial<MockEntry> & { id: number }): Entry => parseEntry(transcriptEntry({ ts: now(), ...p }))!;
const line = () => screen.queryByRole("status");

describe("Zeile „Du: …“ (YouLine)", () => {
  it("zeigt „Du:“ mit dem Befehl, nur Text", () => {
    render(<YouLine entry={entry({ id: 1, heard: "wie spät ist es" })} />);
    expect(line()).not.toBeNull();
    expect(line()!.textContent).toBe("Du: wie spät ist es");
    expect(line()!.className).toContain("is-in");
  });

  it("verblasst nach der Haltezeit und ist danach weg", () => {
    render(<YouLine entry={entry({ id: 1, heard: "hallo" })} />);
    act(() => { vi.advanceTimersByTime(YOU_LINE_HOLD_MS); });
    expect(line()!.className).toContain("is-out");
    act(() => { vi.advanceTimersByTime(YOU_LINE_OUT_MS); });
    expect(line()).toBeNull();
  });

  it("eine neue Eingabe ersetzt die Zeile und setzt die Zeit neu", () => {
    const { rerender } = render(<YouLine entry={entry({ id: 1, heard: "erstens" })} />);
    act(() => { vi.advanceTimersByTime(YOU_LINE_HOLD_MS - 1000); });
    rerender(<YouLine entry={entry({ id: 2, heard: "zweitens" })} />);
    expect(line()!.textContent).toBe("Du: zweitens");
    expect(line()!.className).toContain("is-in");
    // die Zeit der alten Eingabe läuft nicht weiter: 1000 ms nach dem Wechsel ist die neue noch da
    act(() => { vi.advanceTimersByTime(1000); });
    expect(line()!.textContent).toBe("Du: zweitens");
    act(() => { vi.advanceTimersByTime(YOU_LINE_HOLD_MS - 1000); });
    expect(line()!.className).toContain("is-out");
  });

  it("Änderung derselben Eingabe (Antwort kommt) startet die Zeit nicht neu", () => {
    const { rerender } = render(<YouLine entry={entry({ id: 1, heard: "hallo", status: "pending" })} />);
    act(() => { vi.advanceTimersByTime(YOU_LINE_HOLD_MS - 500); });
    rerender(<YouLine entry={entry({ id: 1, heard: "hallo", status: "sent", rev: 5, reply: "Guten Tag." })} />);
    act(() => { vi.advanceTimersByTime(500); });
    expect(line()!.className).toContain("is-out");
  });

  it("Notaus zeigt den festen Text, nicht leer", () => {
    render(<YouLine entry={entry({ id: 3, heard: "", raw: "", status: "dropped", reason: "killed", outcome: "killed" })} />);
    expect(line()!.textContent).toBe(`Du: ${KILLED_TEXT}`);
  });

  it("zeigt keine Eingabe aus der Zeit vor dem Öffnen des Fensters", () => {
    render(<YouLine entry={entry({ id: 1, heard: "alt", ts: now() - 3600 })} />);
    expect(line()).toBeNull();
  });

  it("leer oder ohne Eintrag: nichts", () => {
    const { rerender } = render(<YouLine entry={null} />);
    expect(line()).toBeNull();
    rerender(<YouLine entry={entry({ id: 2, heard: "", raw: "" })} />);
    expect(line()).toBeNull();
  });

  it("Stil: Animation mit Fade, bei reduced-motion nur Deckkraft ohne Bewegung", () => {
    expect(css).toMatch(/\.you-line\.is-in \{ animation: you-line-in 250ms/);
    expect(css).toMatch(/\.you-line\.is-out \{ animation: you-line-out 400ms/);
    const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce) {\n  .you-line"));
    expect(reduced.slice(0, 260)).toContain("you-line-fade-in");
    expect(reduced.slice(0, 260)).not.toContain("transform");
    expect(css).toMatch(/\.you-line-text \{[^}]*text-overflow: ellipsis/);
  });
});
