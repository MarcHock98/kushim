// Rufname: der Name, mit dem der Assistent auftritt (Kopfzeile, Ruhetext des Avatars, Verlauf, kleines Fenster). Programm,
// Befehle und Fenster heißen weiter kushim. Ein gemeinsamer Zustand lädt beim Verbinden `name.get` (nur lesen) und wird nach
// einem erfolgreichen `name.set` / `name.reset` aus deren Antwort nachgeführt. Angezeigt wird immer der Name, den der laufende
// Sprachdienst wirklich benutzt (`voice.state.rufname`); nur ohne ihn gilt der gespeicherte. Alles ist reiner Text.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type RefObject } from "react";
import type { ApiClient, ApiReply } from "./api";

export const DEFAULT_NAME = "kushim";
export const DEFAULT_HINT = "hey kushim";
export const NAME_MIN = 3;
export const NAME_MAX = 12;
const SHOW_NAME_MAX = 24;                                 // Anzeige: genug für jeden erlaubten Namen, nie ein ganzes Token
const SHOW_PHRASE_MAX = 60;

/** Text aus einer Antwort: Steuer-, Format- und Zeilentrennzeichen fallen weg, Länge begrenzt; leer oder kein Text: null. */
export function cleanName(x: unknown, max = SHOW_NAME_MAX): string | null {
  if (typeof x !== "string") return null;
  const s = Array.from(x.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, "").trim()).slice(0, max).join("").trim();
  return s || null;
}
export const cleanPhrase = (x: unknown) => cleanName(x, SHOW_PHRASE_MAX);

/** Gleicher Name, unabhängig von Groß- und Kleinschreibung („Nova“ und „nova“). */
export const sameName = (a: string, b: string) => a.toLocaleLowerCase("de-DE") === b.toLocaleLowerCase("de-DE");
/** Wake Word, wenn nur der Name bekannt ist (älterer Stand ohne `hint`). */
export const hintFor = (name: string) => `hey ${name.toLocaleLowerCase("de-DE")}`;

export type NamePhase = "loading" | "ready" | "error" | "offline" | "old";

export interface Rufname {
  phase: NamePhase;
  saved: string;                 // gespeicherter Name (ohne Antwort: kushim)
  isDefault: boolean;
  hint: string;                  // erstes eingeschaltetes Wake Word zum gespeicherten Namen
  words: string[] | null;        // eingeschaltete Wake Words nach dem letzten Übernehmen (sonst unbekannt)
  service: string | null;        // Name, den der laufende Sprachdienst geladen hat (voice.state.rufname)
  shown: string;                 // angezeigter Name: der des Dienstes, sonst der gespeicherte
  shownHint: string;             // Wake Word im Ruhetext, passend zum angezeigten Namen
  applied: (r: ApiReply, fallback: string) => void;   // nach erfolgreichem name.set / name.reset
}

type Saved = { saved: string; isDefault: boolean; hint: string; words: string[] | null };
const DEFAULTS: Saved = { saved: DEFAULT_NAME, isDefault: true, hint: DEFAULT_HINT, words: null };

/** Ohne Anbieter (Teile allein getestet): Standardname, nichts lädt, nichts wird nachgeführt. */
const STATIC: Rufname = { phase: "ready", ...DEFAULTS, service: null, shown: DEFAULT_NAME, shownHint: DEFAULT_HINT, applied: () => {} };
export const RufnameContext = createContext<Rufname>(STATIC);
export const useRufname = () => useContext(RufnameContext);

/** Antwort von `name.get` prüfen; unbrauchbar: null. */
export function parseNameGet(r: ApiReply): Saved | null {
  if (!r.ok) return null;
  const saved = cleanName(r.name);
  if (!saved) return null;
  return { saved, isDefault: r.default === true || sameName(saved, DEFAULT_NAME), hint: cleanPhrase(r.hint) ?? hintFor(saved), words: null };
}

/** Antwort von `name.set` / `name.reset` (ok) übernehmen; fehlt etwas, gilt der angefragte Name. */
export function parseNameSet(r: ApiReply, fallback: string): Saved {
  const saved = (r.ok ? cleanName(r.name) : null) ?? fallback;
  const words = r.ok && Array.isArray(r.words)
    ? r.words.filter((w): w is Record<string, unknown> => !!w && typeof w === "object" && w.enabled === true)
      .map((w) => cleanPhrase(w.phrase)).filter((p): p is string => p !== null).slice(0, 40)
    : null;
  const hint = (r.ok ? cleanPhrase(r.hint) : null) ?? words?.[0] ?? hintFor(saved);
  return { saved, isDefault: sameName(saved, DEFAULT_NAME), hint, words: words && words.length ? words : null };
}

/** Der gemeinsame Zustand: lädt `name.get` bei jedem Verbinden. Ein älterer Dienst (unknown_type): es gilt kushim. */
export function useRufnameState(client: RefObject<ApiClient | null>, connected: boolean, service: string | null): Rufname {
  const [phase, setPhase] = useState<NamePhase>("loading");
  const [st, setSt] = useState<Saved>(DEFAULTS);
  useEffect(() => {
    if (!connected) { setPhase((p) => (p === "old" ? p : "offline")); return; }
    let stop = false;
    setPhase((p) => (p === "old" ? p : "loading"));
    void (async () => {
      const c = client.current;
      const r: ApiReply = c ? await c.call("name.get") : { ok: false, error: "offline" };
      if (stop) return;
      const got = parseNameGet(r);
      if (got) { setSt(got); setPhase("ready"); }
      else if (!r.ok && r.error === "unknown_type") { setSt(DEFAULTS); setPhase("old"); }
      else setPhase(!r.ok && (r.error === "offline" || r.error === "timeout") ? "offline" : "error");
    })();
    return () => { stop = true; };
  }, [client, connected]);
  const applied = useCallback((r: ApiReply, fallback: string) => { setSt(parseNameSet(r, fallback)); setPhase("ready"); }, []);
  return useMemo(() => {
    const shown = service ?? st.saved;
    const shownHint = service && !sameName(service, st.saved) ? hintFor(service) : st.hint;
    return { phase, ...st, service, shown, shownHint, applied };
  }, [phase, st, service, applied]);
}
