"""
Tempo, key, energy and danceability of one audio file, run as a child process.

    python music_features_worker.py PATH DURATION

The music analysis runs this file at low priority, so the decoding and the numeric work stay
out of the Celery worker's memory and below playback in the scheduler. It imports nothing
from the app. ffmpeg decodes a window of the track to mono floats, librosa measures it, and
the result is printed as one JSON object.

Key detection correlates the mean chroma with the Krumhansl and Kessler key profiles of every
major and minor key. Energy combines the loudness, brightness and onset density of the
window. Danceability combines how clearly the beat stands out from the onset envelope, how
steady the beat intervals are, and how close the tempo is to the range people dance to.
"""

import json
import math
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence

SAMPLE_RATE = 22050
# Longest stretch of a track measured, taken from its middle.
WINDOW_SECONDS = 120.0
# Tracks shorter than this are measured from the start.
FULL_TRACK_SECONDS = 150.0
FFMPEG = "ffmpeg"

KEY_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
# Krumhansl and Kessler probe tone profiles, starting at the tonic.
MAJOR_PROFILE = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR_PROFILE = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

# Tempo range dancing feels natural in, in beats per minute.
DANCE_TEMPO_LOW = 90.0
DANCE_TEMPO_HIGH = 135.0


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    if value is None or math.isnan(value):
        return low
    return max(low, min(high, value))


def _pearson(first: Sequence[float], second: Sequence[float]) -> float:
    count = len(first)
    meanFirst = sum(first) / count
    meanSecond = sum(second) / count
    covariance = sum((a - meanFirst) * (b - meanSecond) for a, b in zip(first, second))
    spreadFirst = math.sqrt(sum((a - meanFirst) ** 2 for a in first))
    spreadSecond = math.sqrt(sum((b - meanSecond) ** 2 for b in second))
    if spreadFirst == 0 or spreadSecond == 0:
        return 0.0
    return covariance / (spreadFirst * spreadSecond)


def keyFromChroma(chroma: Sequence[float]) -> Optional[Dict[str, Any]]:
    """
    The key whose profile correlates best with twelve chroma energies starting at C, as
    {key: 0 to 11, mode: major or minor, confidence}. Confidence is the margin of the best
    correlation over the second best. None for a flat chroma.
    """
    values = [float(value) for value in chroma]
    if len(values) != 12 or max(values) - min(values) <= 1e-9:
        return None
    scores = []
    for tonic in range(12):
        rotated = values[tonic:] + values[:tonic]
        scores.append((_pearson(rotated, MAJOR_PROFILE), tonic, "major"))
        scores.append((_pearson(rotated, MINOR_PROFILE), tonic, "minor"))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    return {"key": best[1], "mode": best[2], "confidence": round(max(0.0, best[0] - second[0]), 4)}


def tempoFit(tempo: Optional[float]) -> float:
    """1 inside the dance tempo range, falling off linearly to 0 at half and double its edges."""
    if not tempo or tempo <= 0:
        return 0.0
    if DANCE_TEMPO_LOW <= tempo <= DANCE_TEMPO_HIGH:
        return 1.0
    if tempo < DANCE_TEMPO_LOW:
        return clamp((tempo - DANCE_TEMPO_LOW / 2) / (DANCE_TEMPO_LOW / 2))
    return clamp((DANCE_TEMPO_HIGH * 2 - tempo) / DANCE_TEMPO_HIGH)


def energyScore(rmsDb: float, centroidHz: float, onsetsPerSecond: float) -> float:
    """Energy from 0 to 1. Loudness counts half, brightness and onset density the rest."""
    loudness = clamp((rmsDb + 40.0) / 34.0)
    brightness = clamp(centroidHz / 4000.0)
    density = clamp(onsetsPerSecond / 6.0)
    return round(0.5 * loudness + 0.3 * brightness + 0.2 * density, 4)


def danceabilityScore(pulseClarity: float, beatRegularity: float, tempo: Optional[float]) -> float:
    """Danceability from 0 to 1 from beat clarity, beat steadiness and tempo."""
    return round(0.45 * clamp(pulseClarity) + 0.3 * clamp(beatRegularity) + 0.25 * tempoFit(tempo), 4)


def beatRegularity(beatTimes: List[float]) -> float:
    """1 for evenly spaced beats, lower as the spacing varies. 0 with fewer than four beats."""
    if len(beatTimes) < 4:
        return 0.0
    gaps = [later - earlier for earlier, later in zip(beatTimes, beatTimes[1:])]
    mean = sum(gaps) / len(gaps)
    if mean <= 0:
        return 0.0
    spread = math.sqrt(sum((gap - mean) ** 2 for gap in gaps) / len(gaps))
    return clamp(1.0 - spread / mean * 4.0)


def window(duration: float) -> tuple:
    """Start and length in seconds of the stretch measured."""
    if not duration or duration <= FULL_TRACK_SECONDS:
        return 0.0, WINDOW_SECONDS
    return max(0.0, duration / 2 - WINDOW_SECONDS / 2), WINDOW_SECONDS


def decode(path: str, start: float, length: float):
    """Mono float samples of a stretch of the file at SAMPLE_RATE."""
    import numpy

    args = [FFMPEG, "-v", "error", "-nostdin", "-threads", "1"]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", path, "-t", f"{length:.3f}", "-map", "0:a:0", "-ac", "1", "-ar", str(SAMPLE_RATE)]
    args += ["-f", "f32le", "-"]
    result = subprocess.run(args, capture_output=True, check=False)
    if result.returncode != 0:
        lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"ffmpeg exited with code {result.returncode}")
    return numpy.frombuffer(result.stdout, dtype=numpy.float32)


def measure(samples, sampleRate: int = SAMPLE_RATE) -> Dict[str, Any]:
    """Tempo, key, energy and danceability of mono samples."""
    os.environ.setdefault("NUMBA_CACHE_DIR", os.path.join("/tmp", "kinora-numba"))
    import librosa
    import numpy

    seconds = len(samples) / sampleRate
    if seconds < 3.0 or not numpy.any(samples):
        return {"tempo": None, "key": None, "energy": 0.0, "danceability": 0.0}
    onsetEnvelope = librosa.onset.onset_strength(y=samples, sr=sampleRate)
    tempoValues, beatFrames = librosa.beat.beat_track(onset_envelope=onsetEnvelope, sr=sampleRate)
    tempo = float(numpy.atleast_1d(tempoValues)[0]) or None
    beatTimes = [float(value) for value in librosa.frames_to_time(beatFrames, sr=sampleRate)]

    chroma = librosa.feature.chroma_cqt(y=samples, sr=sampleRate)
    key = keyFromChroma([float(value) for value in chroma.mean(axis=1)])

    rms = librosa.feature.rms(y=samples)[0]
    rmsDb = float(20 * numpy.log10(max(float(numpy.sqrt(numpy.mean(rms**2))), 1e-6)))
    centroid = float(numpy.mean(librosa.feature.spectral_centroid(y=samples, sr=sampleRate)))
    onsets = librosa.onset.onset_detect(onset_envelope=onsetEnvelope, sr=sampleRate)

    # Pulse clarity is the strongest autocorrelation of the onset envelope at a beat lag
    # between a quarter and two seconds, relative to the zero lag. Half of the zero lag
    # already marks a very clear beat, so the ratio is doubled.
    envelope = onsetEnvelope - onsetEnvelope.mean()
    correlation = librosa.autocorrelate(envelope)
    pulseClarity = 0.0
    if correlation[0] > 0:
        framesPerSecond = sampleRate / 512
        low, high = int(framesPerSecond * 0.25), int(framesPerSecond * 2.0)
        if high > low and len(correlation) > high:
            pulseClarity = clamp(2.0 * float(correlation[low:high].max() / correlation[0]))

    return {
        "tempo": round(tempo, 2) if tempo else None,
        "key": key,
        "energy": energyScore(rmsDb, centroid, len(onsets) / seconds),
        "danceability": danceabilityScore(pulseClarity, beatRegularity(beatTimes), tempo) if tempo else 0.0,
    }


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(json.dumps({"error": "usage: music_features_worker.py PATH [DURATION]"}))
        return 2
    path = argv[1]
    duration = float(argv[2]) if len(argv) > 2 and argv[2] else 0.0
    try:
        start, length = window(duration)
        result = measure(decode(path, start, length))
    except Exception as error:
        print(json.dumps({"error": str(error) or error.__class__.__name__}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
