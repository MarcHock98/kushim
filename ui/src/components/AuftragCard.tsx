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
export const ACCEPTED_TEXT = "angenommen";

/* ----- Lauf der Werkstatt nach dem Annehmen (werkstatt.decide → start, werkstatt.status, werkstatt.abbrechen) ----- */

/** Ergebnis des Starts aus `werkstatt.decide` (src/kushim/api/werkstatt_api.py): feste Form, `fehler` nur ein Code. */
export interface StartInfo { gestartet: boolean; fehler?: string }

export const PHASEN = ["plan", "bauen", "tests", "testmanager", "sicherheit", "vorschau", "bereit", "gemergt", "abgebrochen", "fehler"] as const;
export type Phase = (typeof PHASEN)[number];
const ENDPHASEN: readonly Phase[] = ["gemergt", "abgebrochen", "fehler"];
/** Eigene Texte je Phase (wie werkstatt/status.py ANZEIGE); das Feld `anzeige` des Backends wird nicht angezeigt. */
export const PHASE_TEXT: Record<Phase, string> = {
  plan: "plant", bauen: "baut", tests: "testet", testmanager: "Test-Manager prüft", sicherheit: "Sicherheitsprüfung",
  vorschau: "Vorschau", bereit: "bereit zum Merge", gemergt: "gemergt", abgebrochen: "abgebrochen", fehler: "Fehler",
};
const GRUND_TEXT: Record<string, string> = { notaus: "Notaus", nutzer: "vom Nutzer", fenster: "Fenster geschlossen", werkstatt: "von der Werkstatt" };

/** Stand aus `werkstatt.status {id}` (src/kushim/werkstatt/lauf_api.py), Feld für Feld geprüft. */
export interface LaufStatus {
  vorhanden: boolean;
  laeuft: boolean;
  phase?: Phase;
  grund?: string;
  branch?: string;
  gestartet?: number;      // Unix-Sekunden
  alter_s?: number;        // Sekunden seit der letzten Meldung
  tests?: { bestanden: number; fehlgeschlagen: number };
}

const anzahl = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v) && v >= 0 && v <= 1_000_000;
const zahl = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** Prüft die Antwort von `werkstatt.status` für die Werkstatt `id`. Passt etwas nicht: null (nichts anzeigen, nie halb). */
export function parseLaufStatus(x: unknown, id: string): LaufStatus | null {
  const r = x as Record<string, unknown> | null;
  if (!r || typeof r !== "object" || typeof r.vorhanden !== "boolean" || typeof r.laeuft !== "boolean") return null;
  if (!r.vorhanden) return { vorhanden: false, laeuft: r.laeuft };
  const t = r.tests as Record<string, unknown> | null;
  if (typeof r.phase !== "string" || !(PHASEN as readonly string[]).includes(r.phase)) return null;
  if (typeof r.grund !== "string" || (r.grund !== "" && !(r.grund in GRUND_TEXT))) return null;
  if (r.branch !== `werkstatt/${id}` || !zahl(r.gestartet) || !zahl(r.alter_s) || r.alter_s < 0) return null;
  if (!t || typeof t !== "object" || !anzahl(t.bestanden) || !anzahl(t.fehlgeschlagen)) return null;
  return { vorhanden: true, laeuft: r.laeuft, phase: r.phase as Phase, grund: r.grund, branch: r.branch, gestartet: r.gestartet,
    alter_s: r.alter_s, tests: { bestanden: t.bestanden, fehlgeschlagen: t.fehlgeschlagen } };
}

/** Klartext zu den festen Codes aus werkstatt/launch.py (StartFehler); unbekannte Codes: allgemeiner Text. */
const START_FEHLER: Record<string, string> = {
  notaus: "Notaus ist aktiv",
  claude_fehlt: "Claude Code wurde nicht gefunden",
  settings: "die Sperrregeln der Werkstatt (.claude/werkstatt-settings.json) fehlen oder sind unvollständig",
  git_fehlt: "git wurde nicht gefunden",
  worktree: "der Arbeitsordner der Werkstatt ließ sich nicht anlegen",
  worktree_existiert: "der Arbeitsordner der Werkstatt gibt es schon",
  pfad: "der kushim-Ordner hat Zeichen im Pfad, mit denen die Werkstatt nicht sicher startet",
  fenster: "das Werkstatt-Fenster ließ sich nicht öffnen",
  laeuft: "für diesen Auftrag läuft schon eine Werkstatt",
  kein_neustart: "eine Werkstatt startet je Auftrag nur einmal",
  hash: "der gespeicherte Auftrag passt nicht zu dem, was du angenommen hast",
  auftrag_pruefung: "der gespeicherte Auftrag hat die Prüfung nicht bestanden",
  auftrag_form: "der gespeicherte Auftrag ist unlesbar",
  kein_auftrag: "der gespeicherte Auftrag fehlt",
  nicht_angenommen: "der gespeicherte Auftrag ist nicht angenommen",
  pruefer_fehlt: "die Auftragsprüfung fehlt",
};
export function startFehlerText(code: string | undefined): string {
  const grund = (code && Object.prototype.hasOwnProperty.call(START_FEHLER, code)) ? START_FEHLER[code] : "ein interner Fehler";
  return `Die Werkstatt wurde nicht gestartet: ${grund}. Der Auftrag ist angenommen und gespeichert, es läuft aber nichts.`;
}

/** Dauer in Worten: „45 s“, „12 min“, „2 h 5 min“. */
export function dauer(sek: number): string {
  const s = Math.max(0, Math.floor(sek));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

export const LAUF_POLL_MS = 2000;
export const ABBRECHEN_FRAGE = "Diese Werkstatt wirklich abbrechen? Das Werkstatt-Fenster wird beendet. Nichts wird übernommen.";

/** Zugriff auf das Backend für den Lauf (die App setzt `werkstatt.status` und `werkstatt.abbrechen` ein). */
export interface LaufApi {
  status: (id: string) => Promise<unknown>;            // Rohantwort von werkstatt.status (ok: true …) oder null
  abbrechen: (id: string) => Promise<boolean | null>;  // true/false wie das Backend, null bei Fehler
}

/** Text in den Endphasen statt „Auftrag abbrechen“ (das Fenster kann nach dem Ende offen bleiben, `cmd /k`). */
export const ENDE_TEXT = "Die Werkstatt ist beendet. Ist ihr Fenster noch offen, kannst du es hier schließen.";

/** Stand der Werkstatt in der angenommenen Karte. Fragt nur, solange die Karte da ist und das Fenster nicht verdeckt ist. */
export function WerkstattLauf({ id, start, api, now = () => Date.now() }: { id: string; start: StartInfo | null; api: LaufApi; now?: () => number }) {
  const [stand, setStand] = useState<LaufStatus | null>(null);
  const [unbekannt, setUnbekannt] = useState(false);     // eine Antwort war ungültig: alten Stand nicht weiter zeigen
  const [frage, setFrage] = useState(false);
  const [meldung, setMeldung] = useState("");
  const nein = useRef<HTMLButtonElement>(null);
  const ende = stand?.vorhanden === true && stand.phase !== undefined && ENDPHASEN.includes(stand.phase);
  const startFehler = start !== null && !start.gestartet;

  const uebernimm = (r: unknown) => {
    const s = parseLaufStatus(r, id);
    setStand(s);                                          // ungültig: der alte Stand wird geleert, nie halb gezeigt
    setUnbekannt(s === null);
  };

  useEffect(() => {
    if (startFehler || ende) return;                      // nichts gestartet oder zu Ende: keine Abfragen mehr
    let stop = false, busy = false;
    const get = async () => {
      if (stop || busy || (typeof document !== "undefined" && document.visibilityState === "hidden")) return;
      busy = true;
      try {
        const r = await api.status(id);
        if (!stop) uebernimm(r);
      } finally { busy = false; }
    };
    void get();
    const t = setInterval(() => void get(), LAUF_POLL_MS);
    const onVis = () => { if (document.visibilityState === "visible") void get(); };
    document.addEventListener("visibilitychange", onVis);
    return () => { stop = true; clearInterval(t); document.removeEventListener("visibilitychange", onVis); };
  }, [id, api, startFehler, ende]);
  useEffect(() => { if (frage) nein.current?.focus(); }, [frage]);

  const abbrechen = async () => {
    setFrage(false);
    const ok = await api.abbrechen(id);
    setMeldung(ok === true ? "Abgebrochen. Das Werkstatt-Fenster wird beendet."
      : ok === false ? "Keine Werkstatt zu diesem Auftrag gefunden." : "Abbrechen hat nicht geklappt. Im Notfall: NOTAUS.");
    uebernimm(await api.status(id));
  };
  const schliessen = async () => {
    const ok = await api.abbrechen(id);                   // dasselbe Backend: beendet nur das Fenster dieser Werkstatt
    setMeldung(ok === true ? "Das Werkstatt-Fenster wird geschlossen." : ok === false ? "Kein Werkstatt-Fenster gefunden."
      : "Schließen hat nicht geklappt. Bitte das Fenster selbst schließen.");
  };

  if (startFehler) return <p className="lauf-fehler" role="alert">{startFehlerText(start?.fehler)}</p>;
  const sekunden = stand?.gestartet !== undefined ? now() / 1000 - stand.gestartet : 0;
  const kannAbbrechen = !ende && (unbekannt || stand?.laeuft === true || stand?.vorhanden === true || start?.gestartet === true);
  return (
    <div className="lauf" aria-label="Werkstatt">
      {stand?.vorhanden ? (
        <dl className="lauf-stand">
          <dt>Phase</dt>
          <dd>{PHASE_TEXT[stand.phase!]}{stand.grund ? ` (${GRUND_TEXT[stand.grund]})` : ""}</dd>
          <dt>Zeit</dt>
          <dd>seit {dauer(sekunden)}, zuletzt vor {dauer(stand.alter_s ?? 0)}</dd>
          <dt>Branch</dt>
          <dd className="lauf-branch">{stand.branch}</dd>
          <dt>Tests laut Werkstatt</dt>
          <dd>{stand.tests!.bestanden} bestanden, {stand.tests!.fehlgeschlagen} fehlgeschlagen</dd>
        </dl>
      ) : unbekannt ? (
        <p className="ap-note">Stand unbekannt (die letzte Antwort war ungültig).</p>
      ) : (
        <p className="ap-note">{start?.gestartet ? "Werkstatt-Fenster gestartet. Noch kein Stand von der Werkstatt." : "Noch kein Stand von der Werkstatt."}</p>
      )}
      {meldung && <p className="ap-note" role="status">{meldung}</p>}
      {ende && (
        <>
          <p className="ap-note">{ENDE_TEXT}</p>
          <div className="ap-actions">
            <button type="button" className="ap-btn" onClick={() => void schliessen()}>Fenster schließen</button>
          </div>
        </>
      )}
      {kannAbbrechen && !frage && (
        <div className="ap-actions">
          <button type="button" className="ap-btn lauf-stop" onClick={() => setFrage(true)}>Auftrag abbrechen</button>
        </div>
      )}
      {kannAbbrechen && frage && (
        <div className="lauf-frage" role="group" aria-label="Abbrechen bestätigen">
          <p className="ap-note">{ABBRECHEN_FRAGE}</p>
          <div className="ap-actions">
            <button ref={nein} type="button" className="ap-btn" onClick={() => setFrage(false)}>Nein, weiterlaufen lassen</button>
            <button type="button" className="ap-btn lauf-stop" onClick={() => void abbrechen()}>Ja, abbrechen</button>
          </div>
        </div>
      )}
      {!ende && <p className="ap-time">Hält nur diese Werkstatt an. Für alles gilt der NOTAUS.</p>}
    </div>
  );
}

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
  start?: StartInfo | null;                               // nach dem Annehmen: Ergebnis des Starts (aus werkstatt.decide)
  lauf?: LaufApi;                                         // nach dem Annehmen: Stand abfragen und Abbrechen
}

export function AuftragCard({ auftrag, more, onDecide, onHide, start = null, lauf }: Props) {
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
        <>
          <div className="ap-actions">
            <p className="auftrag-status" role="status">Status: {ACCEPTED_TEXT}</p>
            {onHide && <button type="button" className="ap-hide" onClick={onHide}>Ausblenden</button>}
          </div>
          {lauf && <WerkstattLauf id={auftrag.id} start={start} api={lauf} />}
        </>
      )}
    </section>
  );
}
