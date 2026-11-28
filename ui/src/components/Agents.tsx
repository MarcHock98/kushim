import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import type { ApiClient } from "../lib/api";
import { IconAgent, IconCheck, IconCross, IconDash, IconWarn } from "./Icons";
import { cleanText, clockText } from "./Transcript";

// Agenten-Übersicht (Design „Startbild + Übersicht“, freigegeben): was Claude Code gerade an Agenten laufen hat, aus `agents.get`.
// Nur Anzeige: die Bausteine senden nichts, speichern nichts und sind keine Bedienelemente. Alle Texte sind reiner Text; die
// Backend-id ist nur Schlüssel (React key, Map), nie in id, class oder style. Status immer als Wort plus Symbol, nie nur Farbe.

export type AgentStatus = "laeuft" | "fertig" | "fehler" | "abgebrochen" | "unbekannt";

/** Ein Agent aus agents.get (geprüft mit `parseAgent`). `id` ist stabil, `rev` steigt bei jeder Änderung. Zeiten in Sekunden. */
export interface Agent {
  id: string;
  rev: number;
  aufgabe: string;
  typ: string;
  modell: string;
  status: AgentStatus;
  start_ts: number | null;
  ende_ts: number | null;
}

export const MAX_AGENTS = 20;                                // höchstens so viele in der Übersicht
const KEEP_AGENTS = 100;                                     // so viele merkt sich die Oberfläche (nur Speicher der Ansicht)
export const AGENT_LINES = 3;                                // höchstens so viele Zeilen auf dem Startbild
export const AGENT_DONE_MS = 3000;                           // so lange zeigt ein beendeter Agent auf dem Startbild sein Ergebnis
export const AGENTS_POLL_MS = 1500;                          // solange Agenten laufen
export const AGENTS_IDLE_MS = 5000;                          // ohne laufende Agenten

const STATUSES = new Set(["laeuft", "fertig", "fehler", "abgebrochen"]);

export const AGENT_WORD: Record<AgentStatus, string> = {
  laeuft: "läuft", fertig: "fertig", fehler: "Fehler", abgebrochen: "abgebrochen", unbekannt: "unbekannt" };
const AGENT_ICON: Record<AgentStatus, ReactNode> = {
  laeuft: <IconAgent />, fertig: <IconCheck />, fehler: <IconWarn />, abgebrochen: <IconCross />, unbekannt: <IconDash /> };
/** Feste Klasse je Zustand (nie aus dem Rohwert gebaut). */
const AGENT_TONE: Record<AgentStatus, string> = {
  laeuft: "agent-chip is-running", fertig: "agent-chip is-done", fehler: "agent-chip is-error",
  abgebrochen: "agent-chip is-cancelled", unbekannt: "agent-chip is-unknown" };

const time = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : null);

/** Prüft einen Agenten vom Backend Feld für Feld; ohne gültige id oder rev fällt er weg. Unbekanntes bleibt unbekannt. */
export function parseAgent(x: unknown): Agent | null {
  const r = x as Record<string, unknown> | null;
  if (!r || typeof r !== "object") return null;
  const id = cleanText(r.id, 80);
  if (id === "" || typeof r.rev !== "number" || !Number.isSafeInteger(r.rev) || r.rev <= 0) return null;
  const status = typeof r.status === "string" && STATUSES.has(r.status) ? (r.status as AgentStatus) : "unbekannt";
  return {
    id, rev: r.rev, aufgabe: cleanText(r.aufgabe, 200), typ: cleanText(r.typ, 40), modell: cleanText(r.modell, 40),
    status, start_ts: time(r.start_ts), ende_ts: time(r.ende_ts),
  };
}

/** Neueste zuerst: nach Startzeit, ohne Startzeit ans Ende. */
const newestFirst = (a: Agent, b: Agent) => (b.start_ts ?? 0) - (a.start_ts ?? 0) || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0);

/** Führt neue Stände nach id zusammen: ersetzt (nur mit höherer rev), hängt nie doppelt an. Ohne Änderung dieselbe Liste. */
export function mergeAgents(old: Agent[], fresh: Agent[], max = KEEP_AGENTS): Agent[] {
  let changed = false;
  const next = [...old];
  for (const a of fresh) {
    const i = next.findIndex((o) => o.id === a.id);
    if (i < 0) { next.push(a); changed = true; }
    else if (a.rev > next[i].rev) { next[i] = a; changed = true; }
  }
  if (!changed) return old;
  next.sort(newestFirst);
  if (next.length <= max) return next;
  const running = next.filter((a) => a.status === "laeuft");             // laufende fallen nie heraus, nur die ältesten beendeten
  const rest = next.filter((a) => a.status !== "laeuft").slice(0, Math.max(0, max - running.length));
  return [...running, ...rest].sort(newestFirst);
}

const two = (n: number) => String(n).padStart(2, "0");

/** Dauer als „m:ss“ (Minuten ohne Obergrenze); unbekannt ohne Startzeit. */
export function durationText(a: Pick<Agent, "start_ts" | "ende_ts" | "status">, nowMs: number): string {
  if (a.start_ts === null) return "unbekannt";
  const end = a.status === "laeuft" ? nowMs / 1000 : a.ende_ts;
  if (end === null) return "unbekannt";
  const s = Math.max(0, Math.floor(end - a.start_ts));
  return `${Math.floor(s / 60)}:${two(s % 60)}`;
}

export const agentCountText = (n: number) => (n === 1 ? "1 Agent" : `${n} Agenten`);

/** Uhrzeit, die nur der Baustein selbst neu zeichnet (einmal pro Sekunde, nur solange `on`). */
function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [on]);
  return now;
}

const MAX_LAUFEND = 50;                                      // so viele ids nennt `laufend` höchstens (dann evtl. gekürzt)

/** Ids aus `laufend` (nur ein Array aus Texten, sonst null: älterer Dienst oder kaputt). Wie die ids der Einträge bereinigt. */
function parseLaufend(v: unknown): Set<string> | null {
  if (!Array.isArray(v) || !v.every((x) => typeof x === "string")) return null;
  return new Set(v.map((x) => cleanText(x, 80)));
}

/** Laufende, die der Dienst nicht mehr als laufend nennt: Status „unbekannt“, Ende jetzt. Ohne Änderung dieselbe Liste. */
export function markGone(list: Agent[], laufend: Set<string>, nowS: number): Agent[] {
  if (!list.some((a) => a.status === "laeuft" && !laufend.has(a.id))) return list;
  return list.map((a) => (a.status === "laeuft" && !laufend.has(a.id) ? { ...a, status: "unbekannt" as const, ende_ts: nowS } : a));
}

/** Abfrage von agents.get: nur verbunden, mit laufendem Sprachdienst und sichtbarem Fenster; schneller, solange Agenten laufen.
 *  Kennt der Dienst agents.get nicht (älterer Dienst), endet die Abfrage still und `supported` wird false.
 *  Neustart des Dienstes (anderer `lauf` oder `last` kleiner als der eigene Zähler): alles verwerfen, sofort mit since 0 neu holen. */
export function useAgents(client: RefObject<ApiClient | null>, enabled: boolean): { agents: Agent[]; supported: boolean } {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [supported, setSupported] = useState(true);
  const lastRev = useRef(0);
  const lauf = useRef<string | null>(null);                  // Kennung des Laufs, zu dem die lokalen Einträge gehören
  const running = useRef(false);
  running.current = agents.some((a) => a.status === "laeuft");
  useEffect(() => {
    if (!enabled || !supported) return;
    let stop = false, busy = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const next = () => { if (!stop) timer = setTimeout(pull, running.current ? AGENTS_POLL_MS : AGENTS_IDLE_MS); };
    const pull = async () => {
      if (stop) return;
      if (busy || document.hidden) { next(); return; }       // verdeckt: nicht abfragen, später wieder schauen
      busy = true;
      const since = lastRev.current;
      const r = await client.current?.call("agents.get", { since });
      busy = false;
      if (stop) return;
      if (r && !r.ok && r.error === "unknown_type") { setSupported(false); return; }   // älterer Dienst: still aufhören
      if (r?.ok && Array.isArray(r.agents)) {
        const fresh = r.agents.map(parseAgent).filter((a): a is Agent => a !== null);
        const lastOk = typeof r.last === "number" && Number.isSafeInteger(r.last) && r.last >= 0;
        const last = lastOk ? (r.last as number) : 0;
        const theirs = typeof r.lauf === "string" && r.lauf !== "" ? r.lauf : null;   // fehlt: älterer Dienst, nicht zurücksetzen
        const restarted = (theirs !== null && lauf.current !== null && theirs !== lauf.current) || (lastOk && last < lastRev.current);
        if (theirs !== null) lauf.current = theirs;
        if (restarted) {                                     // Dienst neu gestartet: lokale Einträge gehören zum alten Lauf
          lastRev.current = 0;
          if (since !== 0) {                                 // Antwort zu einem falschen since: verwerfen, sofort von vorn holen
            setAgents([]);
            running.current = false;
            timer = setTimeout(pull, 0);
            return;
          }
        }
        lastRev.current = Math.max(lastRev.current, last, ...fresh.map((a) => a.rev));
        const gone = parseLaufend(r.laufend);
        const known = gone !== null && (r.laufend as unknown[]).length < MAX_LAUFEND ? gone : null;   // gekürzte Liste: nichts schließen
        if (restarted || fresh.length > 0 || known !== null) {
          const nowS = Date.now() / 1000;
          const apply = (old: Agent[]) => {
            const merged = mergeAgents(restarted ? [] : old, fresh);
            return known !== null ? markGone(merged, known, nowS) : merged;
          };
          setAgents(apply);
          running.current = restarted ? fresh.some((a) => a.status === "laeuft" && (known === null || known.has(a.id)))
            : running.current || fresh.some((a) => a.status === "laeuft");
        }
      }
      next();
    };
    void pull();
    return () => { stop = true; clearTimeout(timer); };
  }, [client, enabled, supported]);
  return { agents, supported };
}

function AgentChip({ status }: { status: AgentStatus }) {
  return <span className={AGENT_TONE[status]}>{AGENT_ICON[status]}{AGENT_WORD[status]}</span>;
}

/** Startbild: je laufendem Agent eine kurze Zeile, ein beendeter zeigt noch AGENT_DONE_MS sein Ergebnis. Höchstens
 *  AGENT_LINES Zeilen, darunter „+ n weitere“. Ohne Agenten nichts. Angesagt wird nur, wenn sich die Zahl ändert. */
export function AgentLines({ agents, doneMs = AGENT_DONE_MS }: { agents: Agent[]; doneMs?: number }) {
  const seenRunning = useRef(new Set<string>());
  const doneAt = useRef(new Map<string, number>());
  const [, bump] = useState(0);
  const stamp = Date.now();
  for (const a of agents) {                                   // beim Zeichnen merken, wann ein beobachteter Agent endete
    if (a.status === "laeuft") { seenRunning.current.add(a.id); doneAt.current.delete(a.id); }
    else if (seenRunning.current.has(a.id) && !doneAt.current.has(a.id)) doneAt.current.set(a.id, stamp);
  }
  const fading = agents.filter((a) => a.status !== "laeuft" && stamp - (doneAt.current.get(a.id) ?? -Infinity) < doneMs);
  const running = agents.filter((a) => a.status === "laeuft");
  const now = useNow(running.length > 0 || fading.length > 0);

  const fadeKey = fading.map((a) => a.id).join("\n");
  useEffect(() => {                                           // genau nach der Frist ausblenden (nicht erst beim nächsten Takt)
    if (fadeKey === "") return;
    const ends = fadeKey.split("\n").map((id) => (doneAt.current.get(id) ?? 0) + doneMs - Date.now());
    const t = setTimeout(() => bump((n) => n + 1), Math.max(0, Math.min(...ends)));
    return () => clearTimeout(t);
  }, [fadeKey, doneMs]);

  const shown = [...running, ...fading].sort(newestFirst);
  const lines = shown.slice(0, AGENT_LINES);
  const more = shown.length - lines.length;
  const count = running.length;
  return (
    <div className={shown.length === 0 ? "agent-lines is-empty" : "agent-lines"}>
      {/* Ansage nur bei geänderter Zahl: der Text hier ändert sich nicht mit der Dauer; immer eingehängt, damit sie ankommt */}
      <p className="v-sr" role="status" aria-live="polite">{count > 0 ? `${agentCountText(count)} ${count === 1 ? "läuft" : "laufen"}` : ""}</p>
      {shown.length > 0 && <>
        <p className="agent-lines-head"><span className="label">Agenten</span> <span className="agent-lines-count">{count}</span></p>
        <ul className="agent-lines-list">
          {lines.map((a) => (
            <li key={a.id} className={a.status === "laeuft" ? "agent-line" : "agent-line is-ended"}>
              <span className="agent-line-icon">{a.status === "laeuft" ? <span className="agent-spin"><IconAgent /></span> : AGENT_ICON[a.status]}</span>
              <span className="agent-line-task">{a.aufgabe || "ohne Beschreibung"}</span>
              <span className="agent-line-meta">
                {a.status === "laeuft" ? <>{a.modell && <>{a.modell} · </>}{durationText(a, now)}</> : AGENT_WORD[a.status]}
              </span>
            </li>
          ))}
        </ul>
        {more > 0 && <p className="agent-lines-more">+ {more} weitere</p>}
      </>}
    </div>
  );
}

/** Übersicht: Kasten „Agenten“ mit Zähler, neueste zuerst, höchstens MAX_AGENTS. Leer: ruhiger Satz. */
export function AgentsPanel({ agents }: { agents: Agent[] }) {
  const list = agents.slice(0, MAX_AGENTS);
  const running = agents.filter((a) => a.status === "laeuft").length;
  const now = useNow(running > 0);
  return (
    <section className="panel overview-agents" aria-labelledby="agents-h">
      <div className="panel-head">
        <h2 id="agents-h">Agenten</h2>
        <span className="label">{running > 0 ? `${running} laufen · ${agents.length} gesamt` : `${agents.length} gesamt`}</span>
      </div>
      {list.length === 0 ? <p className="hint">Noch keine Agenten in dieser Sitzung.</p> : (
        <ul className="agent-list" aria-label="Agenten">
          {list.map((a) => (
            <li key={a.id}>
              <AgentChip status={a.status} />
              <span className="agent-task">{a.aufgabe || "ohne Beschreibung"}</span>
              <span className="agent-meta">
                {[a.typ || "Typ unbekannt", a.modell || "Modell unbekannt", `Start ${clockText(a.start_ts)}`, `Dauer ${durationText(a, now)}`].join(" · ")}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Kleines Fenster: nur „2 Agenten“, solange welche laufen; die Aufgaben stehen im title. */
export function AgentCount({ agents }: { agents: Agent[] }) {
  const running = agents.filter((a) => a.status === "laeuft");
  if (running.length === 0) return null;
  const title = `${agentCountText(running.length)} ${running.length === 1 ? "läuft" : "laufen"}: ${running.map((a) => a.aufgabe || "ohne Beschreibung").join(", ")}`;
  return <p className="compact-agents" title={title.slice(0, 500)}><IconAgent />{agentCountText(running.length)}</p>;
}
