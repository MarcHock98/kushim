import { useEffect, useRef, useState } from "react";
import { youText, type Entry } from "./Transcript";

/** So lange bleibt die Zeile stehen, danach verblasst sie (Sekunden). */
export const YOU_LINE_HOLD_MS = 8000;
/** Dauer des Verblassens (muss zur CSS-Animation `you-line-out` passen). */
export const YOU_LINE_OUT_MS = 400;

type Phase = "hidden" | "in" | "out";

/**
 * Eine kurze Zeile „Du: …“ mit der letzten Spracheingabe, nur auf dem Startbild.
 * Erscheint bei jeder neuen Eingabe (neue id), verblasst nach YOU_LINE_HOLD_MS und wird von der nächsten Eingabe
 * ersetzt. Zeigt nie Einträge, die vor dem Öffnen des Fensters kamen. Nur Text, nie HTML.
 */
export function YouLine({ entry, holdMs = YOU_LINE_HOLD_MS, outMs = YOU_LINE_OUT_MS }: {
  entry: Entry | null; holdMs?: number; outMs?: number }) {
  const text = entry ? youText(entry) : "";
  const id = entry && text !== "" ? entry.id : null;
  const startedAt = useRef(Date.now() / 1000);             // Einträge älter als das Öffnen des Fensters bleiben still
  const fresh = id !== null && entry !== null && entry.ts !== null && entry.ts >= startedAt.current - 1;
  const [phase, setPhase] = useState<Phase>("hidden");
  const [round, setRound] = useState(0);                   // neuer Schlüssel je Eingabe: die Animation läuft neu

  useEffect(() => {
    if (id === null || !fresh) { setPhase("hidden"); return; }
    setRound((r) => r + 1);
    setPhase("in");
    const toOut = setTimeout(() => setPhase("out"), holdMs);
    const toHidden = setTimeout(() => setPhase("hidden"), holdMs + outMs);
    return () => { clearTimeout(toOut); clearTimeout(toHidden); };
    // Nur eine neue Eingabe (id) startet die Zeit neu, Textänderungen derselben Eingabe nicht.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  if (phase === "hidden" || id === null) return null;
  return (
    <p key={round} className={`you-line is-${phase}`} role="status" aria-live="polite">
      <span className="you-line-label">Du:</span> <span className="you-line-text">{text}</span>
    </p>
  );
}
