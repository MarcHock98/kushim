// E2: Befehle für das eigene Fenster (Rustteil, ui/src-tauri/src/main.rs). Sie ändern nur Größe, Lage, Vollbild und „immer im
// Vordergrund“; keiner holt den Fokus. Im Browser (Mock, Tests ohne Tauri) tun sie nichts: dort schaltet nur die CSS-Klasse.
import { invoke } from "@tauri-apps/api/core";

export type WindowCommand = "set_compact" | "set_always_on_top" | "grow_for_approval" | "attention" | "set_fullscreen";
export type WindowQuery = "is_fullscreen";

export const inTauri = (): boolean => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let queue: Promise<unknown> = Promise.resolve();

/** Sendet einen Fensterbefehl an den Rustteil, streng nacheinander: der nächste startet erst, wenn der vorige fertig ist
 *  (sonst könnte `grow_for_approval` vor `set_compact` ankommen und verworfen werden). Ohne Tauri: nichts. Fehler werden
 *  geschluckt (das Fenster bleibt dann, wie es ist). */
export function windowCommand(cmd: WindowCommand, args: { on?: boolean } = {}): Promise<boolean> {
  if (!inTauri()) return Promise.resolve(false);
  const run = queue.then(() => invoke(cmd, args)).then(() => true, () => false);
  queue = run;
  return run;
}

/** Fragt den Rustteil nach einem Fensterzustand (ja/nein), in derselben Reihe wie die Befehle. Ohne Tauri, bei einem Fehler
 *  oder einer anderen Antwort als true/false: null (unbekannt). */
export function windowQuery(cmd: WindowQuery): Promise<boolean | null> {
  if (!inTauri()) return Promise.resolve(null);
  const run = queue.then(() => invoke(cmd, {})).then((v) => (typeof v === "boolean" ? v : null), () => null);
  queue = run;
  return run;
}
