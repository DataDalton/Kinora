"""
Markers from chapters, shared audio and black frames.

Every function here is pure. analyze.py reads the inputs and stores what these return.

- Chapter titles name intros, recaps, credits and previews in many releases. A chapter marker
  wins over every other source of its kind.
- The intro of an episode is the longest stretch of its opening region that it shares with
  other episodes of its season. Each peer gives its longest shared stretch, the stretches that
  agree on where the intro starts form a group, and the group with most members decides.
  Confidence grows with the members and drops when most peers disagree.
- Credits are found the same way in the closing region.
- A recap is made of short clips of earlier episodes. Shared clips with the previous episodes
  that lie in the opening region and outside the intro and that sit close together mark it.
- Without chapters or peers, credits are where the closing region turns black and stays mostly
  black until the end, or failing that the last fade to black with silence.

Fingerprint item times lag the audio they describe. FINGERPRINT_START_LAG and
FINGERPRINT_END_LAG move a shared stretch onto the boundaries of the audio it covers. A
stretch from the first item of the track has no earlier audio to straddle, so its start stays.
"""

import re
import statistics
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.media_analysis import matching
from app.services.media_analysis.fingerprints import secondsToItems

KINDS = ("intro", "recap", "credits", "preview")
SOURCES = ("chapters", "fingerprint", "blackframes", "manual", "mesh")

# Markers below this confidence are stored but not offered as skip buttons.
OFFER_CONFIDENCE = 0.6
CHAPTER_CONFIDENCE = 0.95

# The opening region is this share of the file, at most OPENING_MAX_SECONDS.
OPENING_SHARE = 0.4
OPENING_MAX_SECONDS = 600.0
# The closing region is this share of the file, at most CLOSING_MAX_SECONDS.
CLOSING_SHARE = 0.3
CLOSING_MAX_SECONDS = 420.0

MIN_INTRO_SECONDS = 15.0
MAX_INTRO_SECONDS = 180.0
MIN_CREDITS_SECONDS = 15.0
# Peers whose intro starts this close to the others' agree.
AGREEMENT_SECONDS = 4.0
# Credits ending this close to the end of the file run to the end.
END_SNAP_SECONDS = 5.0
FINGERPRINT_START_LAG = 0.6
FINGERPRINT_END_LAG = 1.5

MIN_RECAP_CLIP_SECONDS = 2.5
# A longer shared stretch is a theme or a repeated scene rather than a recap clip.
MAX_RECAP_CLIP_SECONDS = 45.0
# Clips this close together belong to one recap.
RECAP_CLIP_GAP_SECONDS = 12.0
MIN_RECAP_SECONDS = 8.0
MAX_RECAP_SECONDS = 240.0
MIN_RECAP_CLIPS = 2
RECAP_ALIGNMENTS = 24
# Short clips leave few exact item matches, so an alignment needs fewer votes to be tried.
RECAP_ALIGNMENT_VOTES = 2

# A credits roll covers this share of its time with black frames.
CREDITS_BLACK_SHARE = 0.6
MIN_BLACK_CREDITS_SECONDS = 20.0
# A silence starting this close to the start of black credits backs them up.
SILENCE_NEAR_SECONDS = 3.0
BLACK_CREDITS_CONFIDENCE = 0.7
BLACK_CREDITS_WITH_SILENCE_CONFIDENCE = 0.8
FADE_CREDITS_CONFIDENCE = 0.5


@dataclass
class Marker:
    kind: str
    start: float
    end: float
    confidence: float
    source: str

    def toDict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "confidence": round(self.confidence, 3),
            "source": self.source,
        }


def openingSeconds(duration: float) -> float:
    return min(duration * OPENING_SHARE, OPENING_MAX_SECONDS)


def closingSeconds(duration: float) -> float:
    return min(duration * CLOSING_SHARE, CLOSING_MAX_SECONDS)


# Chapters

_NUMBERING = re.compile(r"^(chapter|part|ch)?\s*\d+\s*[-:.)]*\s*")
_INTRO_TITLES = re.compile(
    r"(intro|intro song|opening|opening (credits|titles|theme|song|sequence)|op|op ?\d+|opening ?\d+"
    r"|title sequence|main titles?|theme|theme song|titles)"
)
_CREDITS_TITLES = re.compile(
    r"(credits|end credits|ending credits|closing credits|ending|ending (theme|song|titles)|ed|ed ?\d+"
    r"|ending ?\d+|outro|end titles|closing|closing titles|end)"
)
_PREVIEW_TITLES = re.compile(r"(preview|next episode( preview)?|next time|next ep|next|trailer|.*\bpreview\b.*)")
_RECAP_TITLES = re.compile(r".*\b(recap|previously|last time)\b.*")


def chapterKind(title: Optional[str]) -> Optional[str]:
    """The marker kind a chapter title names, or None for an ordinary chapter."""
    if not title:
        return None
    text = re.sub(r"[\"'\[\]()]", "", title.strip().lower())
    text = re.sub(r"\s+", " ", _NUMBERING.sub("", text) or text).strip()
    if _RECAP_TITLES.fullmatch(text):
        return "recap"
    if _INTRO_TITLES.fullmatch(text):
        return "intro"
    if _CREDITS_TITLES.fullmatch(text):
        return "credits"
    if _PREVIEW_TITLES.fullmatch(text):
        return "preview"
    return None


def chapterMarkers(chapters: Optional[Sequence[Dict[str, Any]]], duration: Optional[float]) -> List[Marker]:
    """One marker per kind from named chapters. A chapter without an end runs to the next one or the file's end."""
    ordered = sorted((c for c in chapters or [] if c.get("start") is not None), key=lambda c: c["start"])
    found: Dict[str, Marker] = {}
    for position, chapter in enumerate(ordered):
        kind = chapterKind(chapter.get("title"))
        if kind is None or kind in found:
            continue
        end = chapter.get("end")
        if end is None or end <= chapter["start"]:
            end = ordered[position + 1]["start"] if position + 1 < len(ordered) else duration
        if end is None or end <= chapter["start"]:
            continue
        found[kind] = Marker(kind, float(chapter["start"]), float(end), CHAPTER_CONFIDENCE, "chapters")
    return [found[kind] for kind in KINDS if kind in found]


# Fingerprints


def _peerConfidence(members: int, compared: int) -> float:
    confidence = 0.5 + 0.15 * min(members, 3)
    if compared and members / compared < 0.5:
        confidence -= 0.15
    return round(min(confidence, 0.95), 3)


def _agreeingSpan(spans: List[Tuple[float, float]], compared: int) -> Optional[Tuple[float, float, float]]:
    """The median span of the largest group of spans with close starts, with its confidence."""
    if not spans:
        return None
    best: List[Tuple[float, float]] = []
    for anchor, _end in spans:
        group = [span for span in spans if abs(span[0] - anchor) <= AGREEMENT_SECONDS]
        if len(group) > len(best):
            best = group
    start = statistics.median(span[0] for span in best)
    end = statistics.median(span[1] for span in best)
    return start, end, _peerConfidence(len(best), compared)


def _spanSeconds(segment: matching.SharedSegment, offset: float) -> Tuple[float, float]:
    """A shared stretch as seconds of the file, moved onto the audio it covers."""
    start, end = segment.secondsA(offset)
    if start > 0:
        start += FINGERPRINT_START_LAG
    return start, end + FINGERPRINT_END_LAG


def sharedSpans(
    items: Sequence[int], peers: Sequence[Sequence[int]], offset: float, minSeconds: float, maxSeconds: float
) -> List[Tuple[float, float]]:
    """The longest shared stretch with each peer as seconds of the file, when its length is in bounds."""
    spans = []
    for peer in peers:
        if not peer:
            continue
        segment = matching.longestSharedSegment(items, peer, secondsToItems(minSeconds))
        if segment is None:
            continue
        start, end = _spanSeconds(segment, offset)
        if minSeconds <= end - start <= maxSeconds:
            spans.append((start, end))
    return spans


def introFromPeers(opening: Sequence[int], peerOpenings: Sequence[Sequence[int]]) -> Optional[Marker]:
    """The intro an episode shares with the opening regions of its peers."""
    compared = [peer for peer in peerOpenings if peer]
    agreed = _agreeingSpan(sharedSpans(opening, compared, 0.0, MIN_INTRO_SECONDS, MAX_INTRO_SECONDS), len(compared))
    if agreed is None:
        return None
    start, end, confidence = agreed
    return Marker("intro", max(0.0, start), end, confidence, "fingerprint")


def creditsFromPeers(
    closing: Sequence[int], closingStart: float, peerClosings: Sequence[Sequence[int]], duration: float
) -> Optional[Marker]:
    """The credits an episode shares with the closing regions of its peers."""
    compared = [peer for peer in peerClosings if peer]
    spans = sharedSpans(closing, compared, closingStart, MIN_CREDITS_SECONDS, closingSeconds(duration) + 1)
    agreed = _agreeingSpan(spans, len(compared))
    if agreed is None:
        return None
    start, end, confidence = agreed
    if duration - end <= END_SNAP_SECONDS:
        end = duration
    return Marker("credits", start, min(end, duration), confidence, "fingerprint")


def recapFromEarlier(
    opening: Sequence[int], earlier: Sequence[Sequence[int]], intro: Optional[Marker]
) -> Optional[Marker]:
    """
    A recap in the opening region made of clips from earlier episodes. Shared stretches with an
    earlier episode that overlap the intro are its theme, not a recap, and are left out.
    """
    clips: List[Tuple[float, float]] = []
    minItems = secondsToItems(MIN_RECAP_CLIP_SECONDS)
    for other in earlier:
        if not other:
            continue
        alignments = matching.candidateAlignments(opening, other, RECAP_ALIGNMENTS, RECAP_ALIGNMENT_VOTES)
        for segment in matching.sharedSegments(opening, other, minItems, alignments=alignments):
            start, end = _spanSeconds(segment, 0.0)
            if intro is not None and start < intro.end and end > intro.start:
                continue
            if end - start > MAX_RECAP_CLIP_SECONDS:
                continue
            clips.append((start, end))
    if len(clips) < MIN_RECAP_CLIPS:
        return None
    clips.sort()
    groups: List[List[Tuple[float, float]]] = [[clips[0]]]
    for clip in clips[1:]:
        if clip[0] - max(end for _start, end in groups[-1]) <= RECAP_CLIP_GAP_SECONDS:
            groups[-1].append(clip)
        else:
            groups.append([clip])
    candidates = []
    for group in groups:
        start = min(clip[0] for clip in group)
        end = max(clip[1] for clip in group)
        if len(group) >= MIN_RECAP_CLIPS and MIN_RECAP_SECONDS <= end - start <= MAX_RECAP_SECONDS:
            candidates.append((len(group), start, end))
    if not candidates:
        return None
    clipCount, start, end = max(candidates, key=lambda candidate: (candidate[0], -candidate[1]))
    confidence = min(0.9, 0.55 + 0.1 * clipCount)
    return Marker("recap", max(0.0, start), end, confidence, "fingerprint")


# Black frames and silence


def _overlap(first: Tuple[float, float], second: Tuple[float, float]) -> float:
    return max(0.0, min(first[1], second[1]) - max(first[0], second[0]))


def creditsFromBlackFrames(
    blacks: Sequence[Tuple[float, float]], silences: Sequence[Tuple[float, float]], duration: float
) -> Optional[Marker]:
    """
    Credits from black frames and silence in the closing region, as absolute seconds. The
    earliest black start from which black frames cover CREDITS_BLACK_SHARE of the rest of the
    file is a credits roll. Without one, the last fade to black that overlaps a silence and
    leaves enough time after it starts the credits, with a confidence too low to offer a skip.
    """
    blacks = sorted((float(start), float(min(end, duration))) for start, end in blacks if end > start)
    for start, _end in blacks:
        remaining = duration - start
        if remaining < MIN_BLACK_CREDITS_SECONDS:
            break
        covered = sum(_overlap(black, (start, duration)) for black in blacks)
        if covered / remaining >= CREDITS_BLACK_SHARE:
            quietStart = any(abs(silence[0] - start) <= SILENCE_NEAR_SECONDS for silence in silences)
            confidence = BLACK_CREDITS_WITH_SILENCE_CONFIDENCE if quietStart else BLACK_CREDITS_CONFIDENCE
            return Marker("credits", start, duration, confidence, "blackframes")
    for black in reversed(blacks):
        if duration - black[1] < MIN_BLACK_CREDITS_SECONDS:
            continue
        if any(_overlap(black, silence) > 0.2 for silence in silences):
            return Marker("credits", black[1], duration, FADE_CREDITS_CONFIDENCE, "blackframes")
    return None


def combine(*sources: Sequence[Optional[Marker]]) -> List[Marker]:
    """The first marker of each kind in source order. Earlier sources win."""
    chosen: Dict[str, Marker] = {}
    for source in sources:
        for marker in source:
            if marker is not None and marker.kind not in chosen and marker.end > marker.start:
                chosen[marker.kind] = marker
    return sorted(chosen.values(), key=lambda marker: marker.start)


def offered(markers: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Stored markers confident enough for the player, as {kind, start, end}."""
    best: Dict[str, Dict[str, Any]] = {}
    for marker in markers:
        if (marker.get("confidence") or 0) < OFFER_CONFIDENCE:
            continue
        current = best.get(marker["kind"])
        if current is None or marker["confidence"] > current["confidence"] or marker.get("source") == "manual":
            best[marker["kind"]] = marker
    return [
        {"kind": marker["kind"], "start": round(marker["start"], 3), "end": round(marker["end"], 3)}
        for marker in sorted(best.values(), key=lambda marker: marker["start"])
    ]
