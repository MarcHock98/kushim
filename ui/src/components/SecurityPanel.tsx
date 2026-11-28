import { useState, type ReactNode } from "react";
import { IconCheck, IconCross, IconWarn } from "./Icons";

export interface Overview {
  kill: boolean;
  tools_active: string[] | null;
  vault: { where: string; exists: boolean; open: boolean };
  backup: { configured: boolean; age_days: number | null };
  money_limit_eur: number;
  audit: { ts: number; event: string; detail: string }[];
  miro?: unknown;                                       // fehlt bei älteren Diensten; geprüft mit parseMiro
}

/** Schalter [miro] aktiv, wie die Sitzung ihn beim nächsten Start liest (nur lesen; geändert wird er nur in config.toml). */
export interface MiroState { aktiv: boolean; hinweis: string }

const MIRO_NOTE_MAX = 200;

/** Feld `miro` aus safety.overview prüfen. Fehlt es (älterer Dienst) oder ist es kaputt: null, dann keine Zeile und keine Plakette. */
export function parseMiro(o: { miro?: unknown } | null | undefined): MiroState | null {
  const m = o?.miro as Record<string, unknown> | null | undefined;
  if (!m || typeof m !== "object" || typeof m.aktiv !== "boolean") return null;
  const hinweis = typeof m.hinweis === "string" ? m.hinweis.slice(0, MIRO_NOTE_MAX) : "";
  return { aktiv: m.aktiv, hinweis };
}

export const MIRO_AN_TEXT = "an: Lesen ohne Rückfrage, Ändern nur mit Freigabe, Teilen gesperrt";
export const MIRO_LOGIN = "Anmeldung im Fenster kushim-Claude mit /mcp.";

type Tone = "ok" | "warn" | "alarm";
const ICON: Record<Tone, ReactNode> = { ok: <IconCheck />, warn: <IconWarn />, alarm: <IconCross /> };

function Row({ label, tone, text, note }: { label: string; tone: Tone; text: string; note?: string }) {
  // Zustand immer mit Wort UND Symbol UND Farbe, nie nur Farbe.
  return (
    <li className={`sec-row tone-${tone}`}>
      <span className="sec-label">{label}</span>
      <span className="sec-val"><span aria-hidden="true" className="sec-icon">{ICON[tone]}</span> {text}
        {note ? <small className="sec-note">{note}</small> : null}</span>
    </li>
  );
}

export const BACKUP_WARN_DAYS = 7;

/** Warnungen oben, sachlich. Nur Anzeige, nichts davon lässt sich hier ändern (Einstellungen kommen mit eigenem Schutz). */
export function warnings(o: Overview): string[] {
  const w: string[] = [];
  if (o.kill) w.push("Notaus ist aktiv.");
  if (!o.vault.exists) w.push("Es gibt noch keinen Vault.");
  if (o.backup.configured && (o.backup.age_days === null || o.backup.age_days > BACKUP_WARN_DAYS)) {
    w.push(o.backup.age_days === null ? "Es gibt noch keine Sicherung." : `Die letzte Sicherung ist älter als ${BACKUP_WARN_DAYS} Tage.`);
  }
  return w;
}

export function SecurityPanel({ overview }: { overview: Overview | null }) {
  const [filter, setFilter] = useState("");
  if (!overview) return <p className="hint">Sicherheitsstatus wird geladen …</p>;
  const o = overview;
  const miro = parseMiro(o);
  const rows = o.audit.filter((a) => `${a.event} ${a.detail}`.toLowerCase().includes(filter.toLowerCase())).reverse();
  const when = (ts: number) => new Date(ts * 1000).toLocaleString("de-DE");
  return (
    <section className="security" aria-label="Sicherheitsstatus">
      {warnings(o).map((w) => <p key={w} className="sec-warn" role="status">{w}</p>)}
      <ul className="sec-list">
        <Row label="Gehirn" tone="ok" text="Claude Code (was du sagst, geht an Anthropic)" />
        <Row label="Notaus" tone={o.kill ? "alarm" : "ok"} text={o.kill ? "aktiv" : "bereit"} />
        <Row label="Werkzeuge" tone={o.tools_active === null ? "warn" : "ok"} text={o.tools_active === null ? "unbekannt" : o.tools_active.length ? o.tools_active.join(", ") : "keines eingeschaltet"} />
        <Row label="Vault" tone={o.vault.exists && o.vault.open ? "ok" : "warn"}
          text={`${o.vault.where === "local" ? "lokal" : "im Netz"}, ${o.vault.exists ? (o.vault.open ? "offen" : "nicht geöffnet") : "nicht gefunden"}`} />
        <Row label="Sicherung" tone={!o.backup.configured ? "warn" : o.backup.age_days !== null && o.backup.age_days <= BACKUP_WARN_DAYS ? "ok" : "warn"}
          text={!o.backup.configured ? "nicht eingerichtet" : o.backup.age_days === null ? "noch keine" : `vor ${o.backup.age_days.toLocaleString("de-DE")} Tagen`} />
        <Row label="Geldlimit" tone="ok" text={o.money_limit_eur === 0 ? "0 €, gesperrt" : `${o.money_limit_eur} €`} />
        {miro && (miro.aktiv
          ? <Row label="Miro" tone="ok" text={MIRO_AN_TEXT} note={MIRO_LOGIN} />
          : <Row label="Miro" tone={miro.hinweis ? "warn" : "ok"} text="aus" note={miro.hinweis} />)}
      </ul>
      <div className="sec-log">
      <h2 className="sec-h">Protokoll (nur lesen)</h2>
      <input type="search" aria-label="Protokoll filtern" placeholder="Filtern …" value={filter} onChange={(e) => setFilter(e.target.value)} />
      {o.audit.length === 0 ? <p className="hint">Noch keine Einträge (oder der Vault ist nicht offen).</p> : (
        <ol className="audit">
          {rows.map((a, i) => (
            <li key={`${a.ts}-${i}`}><time>{when(a.ts)}</time> <strong>{a.event}</strong> {a.detail}</li>
          ))}
        </ol>
      )}
      </div>
    </section>
  );
}
