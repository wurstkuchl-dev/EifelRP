"""Generate the German GPS voice clips with Piper.

Only needed to change announcements. The finished clips are in
frontend/audio/gps/de_female and de_male.

Setup (in a folder outside this repository):
    py -3 -m venv venv
    venv\\Scripts\\python -m pip install piper-tts==1.9.2 soundfile numpy
    Put the voices from https://huggingface.co/rhasspy/piper-voices (de/de_DE/<name>/medium)
    into voices/thorsten.onnx(.json) and voices/kerstin.onnx(.json).

Usage:
    venv\\Scripts\\python gps_voice_de.py --stimmen <folder with the .onnx files> [--probe sample.ogg]
"""

import argparse
from pathlib import Path

import numpy as np
import soundfile as sf
from piper_tts import PiperVoice, SynthesisConfig

ZIEL = Path(__file__).resolve().parent.parent / "frontend" / "audio" / "gps"
PAKETE = {"de_male": "thorsten", "de_female": "kerstin"}

# Komma am Ende = Stimme bleibt oben, weil noch etwas folgt. Punkt = Satzende.
TEXTE = {
    "d_100m": "In hundert Metern,",
    "d_150m": "In hundertfünfzig Metern,",
    "d_200m": "In zweihundert Metern,",
    "d_250m": "In zweihundertfünfzig Metern,",
    "d_300m": "In dreihundert Metern,",
    "d_350m": "In dreihundertfünfzig Metern,",
    "d_400m": "In vierhundert Metern,",
    "d_500m": "In fünfhundert Metern,",
    "d_600m": "In sechshundert Metern,",
    "d_700m": "In siebenhundert Metern,",
    "d_800m": "In achthundert Metern,",
    "d_1km": "In einem Kilometer,",
    "d_1_5km": "In anderthalb Kilometern,",
    "d_2km": "In zwei Kilometern,",
    "d_3km": "In drei Kilometern,",
    "m_turn_right": "rechts abbiegen.",
    "m_turn_left": "links abbiegen.",
    "m_keep_right": "rechts halten.",
    "m_keep_left": "links halten.",
    "m_sharp_right": "scharf rechts abbiegen.",
    "m_sharp_left": "scharf links abbiegen.",
    "m_uturn": "bitte wenden.",
    "n_turn_right": "Jetzt rechts abbiegen.",
    "n_turn_left": "Jetzt links abbiegen.",
    "n_turn_right_ahead": "Gleich rechts abbiegen.",
    "n_turn_left_ahead": "Gleich links abbiegen.",
    "n_keep_right_ahead": "Gleich rechts halten.",
    "n_keep_left_ahead": "Gleich links halten.",
    "n_sharp_right_ahead": "Gleich scharf rechts abbiegen.",
    "n_sharp_left_ahead": "Gleich scharf links abbiegen.",
    "n_uturn_ahead": "Gleich wenden.",
    "rb_1": "Im Kreisverkehr die erste Ausfahrt nehmen.",
    "rb_2": "Im Kreisverkehr die zweite Ausfahrt nehmen.",
    "rb_3": "Im Kreisverkehr die dritte Ausfahrt nehmen.",
    "rb_4": "Im Kreisverkehr die vierte Ausfahrt nehmen.",
    "rb_5": "Im Kreisverkehr die fünfte Ausfahrt nehmen.",
    "rb_6": "Im Kreisverkehr die sechste Ausfahrt nehmen.",
    "c_then": "dann,",
    "c_continue": "Der Straße weiter folgen.",
    "s_arrived": "Du hast dein Ziel erreicht.",
    "s_dest_ahead": "Das Ziel liegt direkt vor dir.",
    "s_enabled": "Sprachansage eingeschaltet.",
    "s_preview": "In zweihundert Metern, rechts abbiegen.",
    "s_recalc": "Die Route wird neu berechnet.",
    "s_uturn_safe": "Bitte wenden, sobald es möglich ist.",
}

VERSUCHE = 7  # Piper spricht jedes Mal etwas anders; genommen wird die mittlere Länge
LAUTHEIT = 0.14
SPITZE = 0.90


def sprechen(stimme, text):
    cfg = SynthesisConfig(length_scale=0.97, noise_scale=0.45, noise_w_scale=0.45)
    teile = list(stimme.synthesize(text, syn_config=cfg))
    return np.concatenate([t.audio_float_array for t in teile]), teile[0].sample_rate


def zuschneiden(ton, rate):
    """Stille weg, kurzer Rand, weiche Blenden."""
    fenster = max(1, int(rate * 0.010))
    pegel = np.sqrt(np.convolve(ton**2, np.ones(fenster) / fenster, "same"))
    laut = np.where(pegel > pegel.max() * 0.03)[0]
    a = max(0, laut[0] - int(rate * 0.020))
    b = min(len(ton), laut[-1] + int(rate * 0.045))
    ton = ton[a:b].copy()
    ein, aus = int(rate * 0.008), int(rate * 0.030)
    ton[:ein] *= np.linspace(0, 1, ein)
    ton[-aus:] *= np.linspace(1, 0, aus)
    return ton


def pegeln(ton):
    ton = ton * (LAUTHEIT / np.sqrt(np.mean(ton**2)))
    spitze = np.abs(ton).max()
    if spitze > SPITZE:  # einzelne Spitzen sanft stauchen statt alles leiser zu machen
        knie = 0.6
        zu_laut = np.abs(ton) > knie
        rest = (np.abs(ton[zu_laut]) - knie) / (1 - knie)
        ton[zu_laut] = np.sign(ton[zu_laut]) * (knie + (SPITZE - knie) * np.tanh(rest))
    return ton


def speichern(pfad, ton, rate):
    """Stückweise schreiben: libsndfile stürzt unter Windows bei langen OGG-Blöcken ab."""
    with sf.SoundFile(pfad, "w", rate, 1, format="OGG", subtype="VORBIS") as datei:
        for i in range(0, len(ton), 4096):
            datei.write(ton[i : i + 4096])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stimmen", type=Path, required=True)
    p.add_argument("--probe", type=Path, help="Hörprobe mit typischen Ansagen schreiben")
    args = p.parse_args()

    probe = []
    for paket, name in PAKETE.items():
        stimme = PiperVoice.load(str(args.stimmen / f"{name}.onnx"))
        ordner = ZIEL / paket
        ordner.mkdir(parents=True, exist_ok=True)
        clips = {}
        for key, text in TEXTE.items():
            kandidaten = []
            for _ in range(VERSUCHE):
                ton, rate = sprechen(stimme, text)
                kandidaten.append(zuschneiden(ton, rate))
            kandidaten.sort(key=len)
            clips[key] = pegeln(kandidaten[VERSUCHE // 2])
            speichern(ordner / f"{key}.ogg", clips[key], rate)
            print(f"{paket}/{key}: {len(clips[key]) / rate:.2f} s")

        # Gleiche Pausen wie playGpsNeuralClips() in phone.js
        for folge in (
            ["d_200m", "m_turn_right"],
            ["d_500m", "m_turn_left", "c_then", "m_keep_right"],
            ["d_300m", "rb_2"],
            ["n_turn_left"],
            ["n_turn_right_ahead", "c_then", "m_turn_left"],
            ["s_uturn_safe"],
            ["s_arrived"],
        ):
            for i, key in enumerate(folge):
                probe.append(clips[key])
                naechster = folge[i + 1] if i + 1 < len(folge) else None
                if naechster is None:
                    pause = 0.9
                elif key.startswith("d_"):
                    pause = 0.03
                elif key == "c_then":
                    pause = 0.022
                else:
                    pause = 0.075
                probe.append(np.zeros(int(rate * pause)))
    if args.probe:
        speichern(args.probe, np.concatenate(probe), rate)


if __name__ == "__main__":
    main()
