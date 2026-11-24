import { useEffect, useRef, useState } from "react";
import { ARM_MS } from "./PermissionBar";

// P7 Stufe 2 (docs/ui-p7-plan.md, Abschnitt 4): Karte „Entwicklungsauftrag“. Claude schlägt über `entwickle` nur vor; hier
// sieht der Nutzer den genauen Text und entscheidet per Klick. Design und Regeln wie die Freigabe-Leiste: Standardfokus auf
// Ablehnen, 700 ms Sperre nach jedem Wechsel, zwei gleich große Knöpfe, nichts vorausgefüllt. Nie per Stimme, nie per Taste
// ohne Fokus auf einem Knopf (es gibt keinen globalen Tastenweg). Alle Texte sind fremd: nur als Text anzeigen.

export type AuftragArt = "rezept" | "simulation" | "baustein" | "ansicht" | "sonstiges";
export type AuftragStatus = "offen" | "angenommen";

/** Ein Vorschlag, wie `werkstatt.get` ihn liefert (src/kushim/api/werkstatt_api.py). */
export interface Auftrag {
  id: string;              // [a-z0-9]{8,16}
  titel: string;           // ≤ 80
  ziel: string;            // ≤ 1200
  art: AuftragArt;
  abnahme: string[];       // 1 bis 8, je ≤ 200
  hash: string;            // Hash genau dieses Textes: entschieden wird nur dafür
  status: AuftragStatus;
}

export const AUFTRAG_ART_LABEL: Record<AuftragArt, string> = {
  rezept: "Rezept", simulation: "Simulation", baustein: "Baustein", ansicht: "Ansicht", sonstiges: "Sonstiges",
};
export const WERKSTATT_HINT = "kushim baut das in einem eigenen, sichtbaren Werkstatt-Fenster. Geschützte Bereiche werden vor jeder Übernahme automatisch geprüft und dürfen nicht geändert werden.";
export const ACCEPTED_TEXT = "angenommen, Werkstatt startet (kommt im nächsten Schritt)";

const ID = /^[a-z0-9]{8,16}$/;
const HASH = /^[0-9a-f]{64}$/;
const HIDDEN = /[\p{Cc}\p{Cf}\p{Co}\p{Zl}\p{Zp}]/u;             // das Backend entfernt sie schon; kommt doch eins: nicht anzeigen

const text = (v: unknown, max: number): v is string =>
  typeof v === "string" && v.trim().length > 0 && Array.from(v).length <= max && !HIDDEN.test(v);

/** Prüft einen Eintrag von `werkstatt.get` Feld für Feld. Passt etwas nicht, wird er nicht gezeigt (nie halb). */
export function parseAuftrag(x: unknown): Auftrag | null {
  const r = x as Record<string, unknown> | null;
  if (!r || typeof r !== "object") return null;
  if (typeof r.id !== "string" || !ID.test(r.id) || typeof r.hash !== "string" || !HASH.test(r.hash)) return null;
  if (!text(r.titel, 80) || !text(r.ziel, 1200)) return null;
  if (typeof r.art !== "string" || !(r.art in AUFTRAG_ART_LABEL)) return null;
  if (r.status !== "offen" && r.status !== "angenommen") return null;
  if (!Array.isArray(r.abnahme) || r.abnahme.length < 1 || r.abnahme.length > 8 || !r.abnahme.every((p) => text(p, 200))) return null;
  return { id: r.id, titel: r.titel, ziel: r.ziel, art: r.art as AuftragArt, abnahme: [...(r.abnahme as string[])], hash: r.hash,
    status: r.status };
}

/** Der genaue Text, so wie er in die Datendatei der Werkstatt geht. */
export function exactText(a: Auftrag): string {
  return [`Titel: ${a.titel}`, `Ziel: ${a.ziel}`, "Abnahme:", ...a.abnahme.map((p, i) => `${i + 1}. ${p}`)].join("\n");
}

interface Props {
  auftrag: Auftrag;
  more: number;                                           // weitere offene Vorschläge
  onDecide: (auftrag: Auftrag, accept: boolean) => void;
  onHide?: () => void;                                    // nur nach dem Annehmen: Karte ausblenden (ohne Wirkung im Backend)
}

export function AuftragCard({ auftrag, more, onDecide, onHide }: Props) {
  const deny = useRef<HTMLButtonElement>(null);
  const [armed, setArmed] = useState(false);
  const open = auftrag.status === "offen";
  useEffect(() => {                                       // nach jedem Wechsel erst nach 700 ms klickbar
    setArmed(false);
    if (!open) return;
    const t = setTimeout(() => setArmed(true), ARM_MS);
    return () => clearTimeout(t);
  }, [auftrag.id, auftrag.hash, open]);
  useEffect(() => { if (armed) deny.current?.focus(); }, [armed]);
  const decide = (accept: boolean) => {
    if (!armed || !open) return;
    setArmed(false);                                      // ein Klick, eine Entscheidung (die Antwort kommt später)
    onDecide(auftrag, accept);
  };
  const onKey = (e: React.KeyboardEvent) => { if (e.key === "Escape") decide(false); };

  return (
    <section className="approval auftrag" role={open ? "alertdialog" : "region"} aria-labelledby="wa-title"
      aria-describedby="wa-text" onKeyDown={open ? onKey : undefined}>
      <h2 id="wa-title">Entwicklungsauftrag</h2>
      <p className="ap-note">Vorschlag von Claude (über kushim), Art: <span className="auftrag-art">{AUFTRAG_ART_LABEL[auftrag.art]}</span></p>
      <p className="ap-note">Genauer Text (nur zur Ansicht):</p>
      <pre id="wa-text" className="ap-preview" tabIndex={0}>{exactText(auftrag)}</pre>
      <p className="ap-note">{WERKSTATT_HINT}</p>
      {more > 0 && <p className="ap-time">{more === 1 ? "Noch ein weiterer Vorschlag offen." : `Noch ${more} weitere Vorschläge offen.`}</p>}
      {open ? (
        <>
          <p className="ap-note">Annehmen geht nur hier per Klick, nie per Stimme.</p>
          <div className="ap-actions">
            <button ref={deny} type="button" className="ap-btn" disabled={!armed} onClick={() => decide(false)}>Ablehnen</button>
            <button type="button" className="ap-btn primary" disabled={!armed} onClick={() => decide(true)}>Annehmen</button>
          </div>
        </>
      ) : (
        <div className="ap-actions">
          <p className="auftrag-status" role="status">Status: {ACCEPTED_TEXT}</p>
          {onHide && <button type="button" className="ap-hide" onClick={onHide}>Ausblenden</button>}
        </div>
      )}
    </section>
  );
}
