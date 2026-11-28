// Rufname einstellen: oben im Einrichtungsschritt „Name und Wake Words“ und als Kasten „Name“ in der Ansicht Sicherheit (derselbe
// Block). Tippen ruft entprellt `name.check` (nur lesen) und zeigt, welche Wake Words dazukommen, wegfallen und bleiben. Gesetzt
// wird der Name nur per Klick: `name.set` bzw. `name.reset`, immer mit confirm: true; das Backend prüft (Notaus, Regeln, Datei).
// Nie aus dem Verlauf oder aus Sprache. Alles aus der Antwort ist reiner Text. Der Hörtest sendet nur voice.state.
import { useCallback, useEffect, useId, useRef, useState, type RefObject } from "react";
import type { ApiClient, ApiReply } from "../lib/api";
import { cleanPhrase, DEFAULT_NAME, NAME_MAX, NAME_MIN, sameName, useRufname } from "../lib/rufname";
import { IconCheck, IconWarn } from "./Icons";
import { useWakeTest, WAKE_TEST_S, type Call, type VoiceInfo } from "./SetupSteps";

export const CHECK_DELAY_MS = 300;                       // Entprellen der Prüfung beim Tippen
export const RESTART_NOTE = "Gilt ab dem nächsten Start von kushim.";
export const SAVED = `Gespeichert. ${RESTART_NOTE}`;
export const RESET_DONE = `Zurück auf kushim. ${RESTART_NOTE}`;
export const OFFLINE = "Keine Verbindung zu kushim. Nichts wurde geändert.";
export const OLD_SERVICE = "Dieser Dienst kennt das noch nicht. Starte kushim in der neuen Fassung.";
export const LOADING = "Lade den Namen …";
export const UNREADABLE = "Der Name ist gerade nicht lesbar. Es gilt weiter der bisherige Name.";
export const LOCKED = "Gesperrt: Notaus aktiv. Ändern geht erst nach dem Aufheben.";
export const SAME = "Das ist schon der aktuelle Name.";
export const HEAR_NO_VOICE = "Der Hörtest braucht den Sprachdienst. Starte kushim mit Sprache.";
export const HEAR_NO_COUNTER = "Dieser Sprachdienst meldet keine erkannten Wörter, darum geht der Hörtest nicht.";
export const HEAR_NO_NAME = "Der Sprachdienst meldet seinen Namen nicht. Starte kushim neu, dann geht der Test.";
export const hearOld = (old: string) => `Der Sprachdienst hört noch auf „${old}“. Starte kushim neu, dann geht der Test.`;

/** Feste deutsche Texte je Fehlercode von name.check / name.set / name.reset; Unbekanntes: der allgemeine Satz. */
export function nameError(error: string): string {
  switch (error) {
    case "bad_chars": return "Nur die Buchstaben A bis Z, ohne Umlaute, Ziffern und Zeichen.";
    case "too_short": return `Zu kurz: mindestens ${NAME_MIN} Buchstaben.`;
    case "too_long": return `Zu lang: höchstens ${NAME_MAX} Buchstaben.`;
    case "one_word": return "Nur ein Wort, ohne Leerzeichen.";
    case "blocked": return "Dieser Name ist gesperrt, weil er wie ein Befehl klingt. Wähle einen anderen.";
    case "too_many_words": return "Mit diesem Namen wären es zu viele Wake Words. Entferne erst eigene Wörter (Einrichtung, Name und Wake Words).";
    case "confirm_required": return "Die Bestätigung fehlte. Nichts wurde geändert. Versuch es noch einmal.";
    case "kill": return "Notaus ist aktiv. Nichts wurde geändert.";
    case "broken_file": return "wakewords.toml ist fehlerhaft und wurde nicht überschrieben. Prüfe die Datei, dann versuch es noch einmal.";
    case "not_saved": return "Speichern hat nicht geklappt: wakewords.toml ließ sich nicht schreiben. Nichts wurde geändert.";
    case "offline": case "timeout": return OFFLINE;
    case "unknown_type": return OLD_SERVICE;
    default: return "Das hat nicht geklappt. Nichts wurde geändert.";
  }
}

export interface Plan { add: { phrase: string; enabled: boolean }[]; remove: string[]; keep: string[]; short: boolean }
type CheckState =
  | { state: "idle" }
  | { state: "same" }
  | { state: "checking"; input: string }
  | { state: "ok"; input: string; plan: Plan }
  | { state: "bad"; input: string; why: string };

const phrases = (x: unknown) => (Array.isArray(x) ? x.map(cleanPhrase).filter((p): p is string => p !== null).slice(0, 40) : []);

/** Antwort von name.check prüfen: Vorschau oder fester Fehlertext. Eine ok-Antwort ohne brauchbare Listen gilt als leer. */
export function parseCheck(r: ApiReply): { ok: true; plan: Plan } | { ok: false; why: string } {
  if (!r.ok) return { ok: false, why: nameError(r.error) };
  const add = Array.isArray(r.add) ? r.add.filter((w): w is Record<string, unknown> => !!w && typeof w === "object")
    .map((w) => ({ phrase: cleanPhrase(w.phrase), enabled: w.enabled === true }))
    .filter((w): w is { phrase: string; enabled: boolean } => w.phrase !== null).slice(0, 40) : [];
  const warn = Array.isArray(r.warn) ? r.warn : [];
  return { ok: true, plan: { add, remove: phrases(r.remove), keep: phrases(r.keep), short: warn.includes("short") } };
}

function Chips({ list }: { list: string[] }) {
  if (list.length === 0) return <span className="name-none">nichts</span>;
  return <ul className="name-chips">{list.map((p, i) => <li key={`${i}-${p}`}>{p}</li>)}</ul>;
}

function PlanView({ plan }: { plan: Plan }) {
  const add = plan.add.map((w) => (w.enabled ? w.phrase : `${w.phrase} (aus${plan.short ? ": kurzer Name" : ""})`));
  return (
    <dl className="name-plan">
      <dt>Kommen dazu</dt><dd><Chips list={add} /></dd>
      <dt>Fallen weg</dt><dd><Chips list={plan.remove} /></dd>
      <dt>Bleiben</dt><dd><Chips list={plan.keep} /></dd>
    </dl>
  );
}

/** Hörtest: gesperrt, solange der Sprachdienst noch einen anderen Namen geladen hat; sonst wie der Test der Wake Words. */
function HearTest({ read, voice, locked }: { read: Call; voice: VoiceInfo; locked: boolean }) {
  const rn = useRufname();
  const uid = useId();
  const [note, setNote] = useState("");
  const { test, running, start } = useWakeTest(read, voice, setNote);
  const svc = voice.rufname;
  const why = !voice.known ? "" : !voice.active ? HEAR_NO_VOICE : voice.wakeCount === null ? HEAR_NO_COUNTER
    : svc === null ? HEAR_NO_NAME : !sameName(svc, rn.saved) ? hearOld(svc) : "";
  const free = voice.known && why === "";
  const say = test.phase === "run" ? `Sag jetzt: ${rn.hint} … ${test.left}`
    : test.phase === "hit" ? `erkannt: ${test.word || "unbekannt"}`
    : test.phase === "miss" ? `nichts erkannt in ${WAKE_TEST_S} s` : `Sag jetzt: ${rn.hint}`;
  return (
    <div className="name-hear" role="group" aria-labelledby={`${uid}-h`}>
      <p className="label name-hear-h" id={`${uid}-h`}>Hörtest</p>
      {why && <p className="setup-text">{why}</p>}
      <div className="name-hear-row">
        <p className="name-say" aria-live="polite">{say}</p>
        <button type="button" className="name-test" disabled={locked || running || !free}
          onClick={() => { setNote(""); void start(); }}>Hörtest starten</button>
      </div>
      {note && <p className="setup-why" role="status">{note}</p>}
    </div>
  );
}

interface BlockProps {
  call: Call;
  locked: boolean;                                       // Notaus: Feld und Knöpfe aus
  where: "setup" | "security";
  hear?: { read: Call; voice: VoiceInfo };               // nur in der Einrichtung
  onSaved?: () => void;                                  // Name übernommen (die Wake-Word-Liste darunter neu lesen)
  checkDelay?: number;
}

export function NameBlock({ call, locked, where, hear, onSaved, checkDelay = CHECK_DELAY_MS }: BlockProps) {
  const rn = useRufname();
  const uid = useId();
  const [value, setValue] = useState(rn.saved);
  const touched = useRef(false);
  const [check, setCheck] = useState<CheckState>({ state: "idle" });
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const seq = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => { if (!touched.current) setValue(rn.saved); }, [rn.saved]);   // Feld zeigt den gespeicherten Namen, bis getippt wird
  useEffect(() => () => {                                // Abbau: keine Prüfung mehr, keine späte Antwort
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    seq.current += 1;
  }, []);

  const ready = rn.phase === "ready";
  const off = locked || !ready || busy;

  const onType = (v: string) => {
    touched.current = true;
    setValue(v);
    setNote("");
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    const n = ++seq.current;
    const input = v.trim();
    if (!input) return setCheck({ state: "idle" });
    if (sameName(input, rn.saved)) return setCheck({ state: "same" });
    setCheck({ state: "checking", input });
    timer.current = setTimeout(() => {
      timer.current = null;
      void call("name.check", { name: input }).then((r) => {
        if (n !== seq.current) return;                   // inzwischen weitergetippt: alte Antwort verwerfen
        const c = parseCheck(r);
        setCheck(c.ok ? { state: "ok", input, plan: c.plan } : { state: "bad", input, why: c.why });
      });
    }, checkDelay);
  };

  const done = (r: ApiReply, fallback: string, text: string) => {
    seq.current += 1;
    rn.applied(r, fallback);
    touched.current = false;
    setCheck({ state: "idle" });
    setNote(r.ok && r.backup === true ? `${text} Die alte Datei liegt als Sicherung daneben.` : text);
    onSaved?.();
  };
  const save = async () => {
    if (off || check.state !== "ok" || check.input !== value.trim()) return;
    const name = check.input;
    setBusy(true);
    const r = await call("name.set", { name, confirm: true });
    setBusy(false);
    if (r.ok) done(r, name, SAVED);
    else setNote(nameError(r.error));
  };
  const reset = async () => {
    if (off) return;
    setBusy(true);
    const r = await call("name.reset", { confirm: true });
    setBusy(false);
    if (r.ok) { setValue(DEFAULT_NAME); done(r, DEFAULT_NAME, RESET_DONE); }
    else setNote(nameError(r.error));
  };

  const canSave = !off && check.state === "ok" && check.input === value.trim();
  const status = rn.phase === "loading" ? "lädt" : rn.phase === "offline" ? "keine Verbindung" : rn.phase === "old" ? "nicht verfügbar"
    : rn.phase === "error" ? "unbekannt" : locked ? "gesperrt" : rn.isDefault ? "Standard" : "eigener Name";
  const current = rn.words ? `Wake Words: ${rn.words.join(", ")}` : `Wake Word: ${rn.hint}`;

  const body = (
    <>
      <p className="setup-text">So heiße ich für dich. Programm und Befehle heißen weiter kushim.</p>
      {rn.phase === "loading" && <p className="setup-text">{LOADING}</p>}
      {rn.phase === "offline" && <p className="setup-text">{OFFLINE}</p>}
      {rn.phase === "old" && <p className="setup-text">{OLD_SERVICE}</p>}
      {rn.phase === "error" && <p className="setup-text">{UNREADABLE}</p>}
      {where === "security" && locked && <p className="mic-lock" role="status">{LOCKED}</p>}
      {where === "security" && ready && (
        <p className="name-current">{`Aktuell: ${rn.saved} (${current})`}</p>
      )}
      {where === "security" && ready && rn.service !== null && !sameName(rn.service, rn.saved) && (
        <p className="setup-calm">{`Der Sprachdienst hört bis zum nächsten Start noch auf „${rn.service}“.`}</p>
      )}
      <form className="name-form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <fieldset className="name-fields" disabled={off}>
          <legend className="v-sr">Name einstellen</legend>
          <label htmlFor={`${uid}-in`}>Name</label>
          <div className="name-row">
            <input id={`${uid}-in`} value={value} onChange={(e) => onType(e.target.value)} maxLength={40} autoComplete="off"
              spellCheck={false} aria-describedby={`${uid}-help ${uid}-check`} />
            <span className="name-help" id={`${uid}-help`}>{NAME_MIN} bis {NAME_MAX} Buchstaben</span>
          </div>
          <div className="name-check" id={`${uid}-check`} aria-live="polite">
            {check.state === "checking" && <p className="name-state">prüfe …</p>}
            {check.state === "same" && <p className="name-state">{SAME}</p>}
            {check.state === "ok" && <>
              <p className="name-state is-ok"><span aria-hidden="true" className="sec-icon"><IconCheck /></span> passt</p>
              <PlanView plan={check.plan} />
            </>}
            {check.state === "bad" && (
              <p className="name-state is-bad"><span aria-hidden="true" className="sec-icon"><IconWarn /></span> {check.why}</p>
            )}
          </div>
          <div className="name-actions">
            <button type="submit" className="name-save" disabled={!canSave}>Name übernehmen</button>
            {where === "setup" && <span className="setup-calm">Gilt ab dem nächsten Start.</span>}
            {where === "security" && (
              <button type="button" disabled={off || rn.isDefault} onClick={() => void reset()}>Zurück zu kushim</button>
            )}
          </div>
        </fieldset>
      </form>
      {where === "security" && <p className="setup-calm">{RESTART_NOTE}</p>}
      <div className="name-msg" role="status" aria-live="polite">{note && ready && <p>{note}</p>}</div>
      {hear && <HearTest read={hear.read} voice={hear.voice} locked={locked} />}
    </>
  );

  if (where === "setup") {
    return (
      <div className="setup-block name-block" role="group" aria-labelledby={`${uid}-h`}>
        <h4 id={`${uid}-h`}>Name <span className="label">{status}</span></h4>
        {body}
      </div>
    );
  }
  return (
    <section className="panel name-box name-block" aria-labelledby={`${uid}-h`}>
      <div className="panel-head">
        <h2 id={`${uid}-h`}>Name</h2>
        <span className="label">{status}</span>
      </div>
      {body}
    </section>
  );
}

/** Kasten „Name“ in der Ansicht Sicherheit (neben „Mikrofon“); der Sicherheitsstatus selbst bleibt reine Anzeige. */
export function NameBox({ client, connected, kill }: { client: RefObject<ApiClient | null>; connected: boolean; kill: boolean }) {
  const call = useCallback<Call>(async (type, data = {}) => {
    const c = client.current;
    return c && connected ? c.call(type, data) : { ok: false, error: "offline" };
  }, [client, connected]);
  return <NameBlock call={call} locked={kill} where="security" />;
}
