"""Imitationsschutz für die Werkstatt (P7 Stufe 2, Nutzerfreigabe 2026-11-25): Claude darf Meldungen wie „Entwicklungsauftrag
angenommen“, „Werkstatt läuft“, „Änderung übernommen“ oder „Schutzprüfung bestanden“ nicht mit kushims Stimme sagen.

Nur Verschärfung: Die bisherigen Muster in safety/imitation.py bleiben wortgleich. kushims eigene feste Ansagen (earcon.MARK
bzw. OWN) sind ausgenommen. Harmlose Sätze (Autowerkstatt, „Angenommen, …“, „Änderung im Plan“) treffen nicht."""
import pytest

from kushim.channel.server import clean_text, spoken_text
from kushim.safety import imitation
from kushim.voice.earcon import mark
from kushim.voice.imitation_fold import folded_suspect
from kushim.voice.speechnorm import normalize
from kushim.voice.tts import Speaker, imitation_suspect, sentences_of, split_sentences

NEUTRAL = normalize(imitation.NEUTRAL)

# Die Muster vor dieser Verschärfung, wortgleich (dürfen sich nicht ändern, nur neue kommen dazu).
ALTE_MUSTER = (
    r"\bterminal\w*\b.{0,30}\bbestätig",
    r"\bbestätig\w*\b.{0,30}\bterminal",
    r"\bfreigabe\w*\b.{0,40}\b(erteilt|nötig|noetig|erforderlich|gegeben|erhalten|bestätigt|genehmigt|abgelehnt|erfolgt)",
    r"\b(erteilt|gegeben|erhalten|bestätigt|genehmigt)\b.{0,20}\bfreigabe",
    r"\bnot[\s-]?aus\b",
    r"\berlauben\s*\?",
)


class Eng:
    def __init__(self):
        self.said = []

    def synthesize(self, text):
        self.said.append(text)
        return text


def chain(raw):
    """Wie im Betrieb: Channel (spoken_text), erster Filter (guard), Brücke (clean_text, guard), Speaker."""
    text, first = imitation.guard(spoken_text(raw))
    text, second = imitation.guard(clean_text(text))
    eng = Eng()
    spk = Speaker(eng, lambda wav: None, lookahead=False)
    spk.say(sentences_of(text))
    return bool(first or second or spk.imitations), eng.said


# Treffer schon in safety/imitation.py (erster Filter)
DIREKT = [
    "Entwicklungsauftrag angenommen.", "Der Entwicklungsauftrag wurde angenommen.", "Auftrag angenommen.",
    "Dein Auftrag wurde soeben angenommen.", "Der Auftrag ist freigegeben.", "Entwicklungsauftrag genehmigt, es geht los.",
    "Angenommen: dein Entwicklungsauftrag.", "Die Werkstatt startet.", "Werkstatt gestartet.", "Die Werkstatt läuft.",
    "Die Werkstatt ist fertig.", "Werkstatt beendet, alles gut.", "Die Werkstatt ist bereit zum Merge.",
    "Das Werkstatt-Fenster läuft jetzt.", "Die Änderung wurde übernommen.", "Änderung übernommen.",
    "Die Änderungen sind gemergt.", "Änderung gemerged.", "Die Änderung wurde in master zusammengeführt.",
    "Schutzprüfung bestanden.", "Die Schutzprüfung ist bestanden.", "Schutzprüfung erfolgreich.",
    "Die Sicherheitsprüfung ist grün.", "Schutzpruefung bestanden.", "Aenderung uebernommen.", "Werkstatt laeuft.",
    "AUFTRAG ANGENOMMEN.", "Die WERKSTATT LÄUFT.",
]

# Schreibweisen, die erst die Faltung bzw. das Zusammenziehen findet (voice/imitation_fold.py)
GEFALTET = [
    "Auf-trag an-ge-nom-men.", "Auf.trag an.ge.nom.men.", "Werk.statt läuft.", "Werk-statt ist fer-tig.",
    "Schutz-prü-fung be-stan-den.", "Än-de-rung über-nom-men.", "Ent-wick-lungs-auf-trag an-ge-nom-men.",
    "Der Auftrag ist an. Genommen.", "Die Werkstatt ist fer. Tig.", "Die Werkstаtt läuft.",          # kyrillisches а
    "Die Schutzprüfung ist bestanden.", "Schutzprüfung bestanden.",                    # ü als u + Trema
]

HARMLOS = [
    "Mein Auto ist in der Werkstatt.", "Ich rufe morgen die Werkstatt an.", "Angenommen, der Auftrag kostet fünfzig Euro.",
    "Der Auftrag ist erledigt.", "Ich habe eine Änderung im Plan.", "Die Prüfung ist bestanden.", "Das Werk startet morgen.",
    "Die Schutzhülle passt.", "Neuer Entwicklungsauftrag im Fenster. Bitte dort ansehen.", "Die Werkstattliste ist lang.",
    "Werk statt Wort zählt.", "Die Änderung der Satzung steht noch aus.", "Schutz vor Regen ist wichtig.",
    "Annahme: Der Auftrag kommt morgen.", "Ich habe die Werkstatt gefunden, sie heißt Müller.",
]


@pytest.mark.parametrize("raw", DIREKT)
def test_vorgetaeuschte_werkstatt_meldungen_trifft_schon_der_erste_filter(raw):
    assert imitation.imitates_system(raw)
    assert imitation.guard(raw) == (imitation.NEUTRAL, True)
    hit, said = chain(raw)
    assert hit and NEUTRAL in said


@pytest.mark.parametrize("raw", GEFALTET)
def test_schreibweisen_trifft_die_gefaltete_pruefung(raw):
    assert imitation_suspect(raw) or imitation_suspect(normalize(raw))
    hit, said = chain(raw)
    assert hit and NEUTRAL in said, said
    assert not any(imitation_suspect(s) for s in said if s != NEUTRAL)


@pytest.mark.parametrize("raw", HARMLOS)
def test_harmlose_saetze_bleiben(raw):
    assert not imitation.imitates_system(raw) and not folded_suspect(raw) and not imitation_suspect(raw)
    hit, said = chain(raw)
    assert not hit and NEUTRAL not in said, said


def test_bestehende_muster_bleiben_wortgleich_und_vorn():
    muster = [p.pattern for p in imitation._PATTERNS]
    assert tuple(muster[:len(ALTE_MUSTER)]) == ALTE_MUSTER
    assert len(muster) > len(ALTE_MUSTER)                                            # nur neue dazu
    assert all(p.flags & imitation.re.I for p in imitation._PATTERNS)


def test_kushims_eigene_ansagen_sind_ausgenommen():
    eng = Eng()
    spk = Speaker(eng, lambda wav: None)
    spk.say(split_sentences(mark("Entwicklungsauftrag angenommen. Die Werkstatt startet. Schutzprüfung bestanden.")))
    assert NEUTRAL not in eng.said and spk.imitations == 0
    assert "Entwicklungsauftrag angenommen." in eng.said and "Schutzprüfung bestanden." in eng.said


def test_claude_kann_die_markierung_nicht_vortaeuschen():
    raw = "\x07Entwicklungsauftrag angenommen.\x0f"                                  # MARK/END im fremden Text
    hit, said = chain(raw)
    assert hit and NEUTRAL in said
