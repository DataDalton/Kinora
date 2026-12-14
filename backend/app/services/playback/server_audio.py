"""
Audio settings applied on the server, for a TV that keeps surround sound over ARC.

A TV passing Dolby Digital through to a receiver can't change the sound itself, so it asks the
session for serverAudio and the server converts the audio track through an ffmpeg filter chain
that follows the same math as the players, then encodes Dolby Digital at OUTPUT_BITRATE.
buildAudioPlan is pure, so the tests compare the filter strings it writes.

The chain runs in 32-bit float. A source with a center channel is brought to 5.1 first, which
folds a 7.1 track's back channels into the surrounds. A source without one keeps its channels.
The stages run in the same order as the web and TV players, each left out when its setting is
at the default:
1. Clear dialog. With a center channel the center is raised and the other speakers lowered,
   the LFE left alone. A two channel source has the mid of the pair raised and its side
   lowered, plus a peaking boost at DIALOG_PEAK_HZ. A one channel source gets only the peak.
2. Downmix. stereo is the ITU fold-down, dialogStereo keeps the center at full level and
   lowers the surrounds further, mono sums the stereo result onto both speakers.
3. The equalizer, a low shelf, eight peaking filters and a high shelf.
4. Night mode, a compressor.
5. Volume leveling, a gain toward LEVELING_TARGET_LUFS from the track's measured loudness,
   then volume boost, a linear gain.
6. Balance, the equal-power stereo pan of the final left and right.
7. A limiter at LIMIT_DB, whenever any stage above is on.
"""

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.services.playback import player_settings

OUTPUT_CODEC = "ac3"
OUTPUT_BITRATE = 640000
# Most channels a Dolby Digital track carries.
OUTPUT_MAX_CHANNELS = 6

SURROUND_CHANNELS = ("FL", "FR", "FC", "LFE", "BL", "BR")
# Layouts with three or more channels and no center speaker, with their channel names.
CENTERLESS_LAYOUTS = {
    "2.1": ("FL", "FR", "LFE"),
    "quad": ("FL", "FR", "BL", "BR"),
    "quad(side)": ("FL", "FR", "SL", "SR"),
}
SURROUND_NAMES = ("BL", "BR", "SL", "SR")

# Center gain and the gain of every other speaker but the LFE, in dB, for each dialog level.
DIALOG_CENTER = {"low": (3.0, -1.0), "medium": (6.0, -2.0), "high": (9.0, -3.0)}
# Mid gain, side gain and the peaking boost in dB without a center channel.
DIALOG_MID_SIDE = {"low": (2.0, -2.0, 2.0), "medium": (4.0, -4.0, 3.0), "high": (6.0, -6.0, 4.0)}
DIALOG_PEAK_HZ = 2500
DIALOG_PEAK_Q = 1.0

# threshold dB, ratio, knee dB, attack ms, release ms, makeup dB.
NIGHT_COMPRESSORS = {
    "light": (-24.0, 3.0, 6.0, 10.0, 250.0, 4.0),
    "strong": (-30.0, 6.0, 6.0, 5.0, 200.0, 8.0),
}

LEVELING_TARGET_LUFS = -20.0
LEVELING_MAX_GAIN = 12.0

# Center and surround gains in dB of the two stereo downmixes.
DOWNMIX_GAINS = {"stereo": (-3.0, -3.0), "dialogStereo": (0.0, -6.0)}
MONO_GAIN_DB = -3.0

LIMIT_DB = -1.0
# Coefficients smaller than this are written as zero, which drops rounding noise of the pan math.
NEGLIGIBLE = 5e-7
LIMITER_ATTACK_MS = 1
LIMITER_RELEASE_MS = 50


@dataclass
class AudioPlan:
    """The filter chain of a server audio conversion and the channels it writes."""

    filter: str
    channels: int
    # True when any stage changes the sound, which also puts the limiter at the end.
    processed: bool


def decibels(gain: float) -> float:
    """A gain in dB as a linear factor."""
    return 10 ** (gain / 20.0)


def number(value: float) -> str:
    """A coefficient as ffmpeg reads it, six significant digits without trailing zeros."""
    if abs(value) < NEGLIGIBLE:
        return "0"
    return f"{value:.6g}"


def hasCenter(channels: int, layout: Optional[str]) -> bool:
    """True for a source with a center speaker, any source of three or more channels outside CENTERLESS_LAYOUTS."""
    return channels >= 3 and (layout or "").lower() not in CENTERLESS_LAYOUTS


def workingLayout(channels: int, layout: Optional[str]) -> Tuple[str, Tuple[str, ...]]:
    """The layout name and channel names the chain processes a source in."""
    if hasCenter(channels, layout):
        return "5.1", SURROUND_CHANNELS
    name = (layout or "").lower()
    if name in CENTERLESS_LAYOUTS:
        return name, CENTERLESS_LAYOUTS[name]
    if channels == 1:
        return "mono", ("FC",)
    return "stereo", ("FL", "FR")


def panFilter(layout: str, names: Tuple[str, ...], mix: Dict[str, Dict[str, float]]) -> str:
    """A pan filter writing each channel in names from the weighted sum mix gives, or copying it when mix has none."""
    terms = []
    for name in names:
        weights = mix.get(name, {name: 1.0})
        parts = [f"{number(weight)}*{source}" for source, weight in weights.items() if abs(weight) >= NEGLIGIBLE]
        terms.append(f"{name}={'+'.join(parts) if parts else '0*' + names[0]}")
    return f"pan={layout}|" + "|".join(terms)


def dialogFilters(level: str, layout: str, names: Tuple[str, ...]) -> List[str]:
    if level not in DIALOG_CENTER:
        return []
    if "FC" in names and len(names) > 1:
        centerGain, otherGain = DIALOG_CENTER[level]
        mix = {name: {name: decibels(centerGain if name == "FC" else otherGain)} for name in names if name != "LFE"}
        return [panFilter(layout, names, mix)]
    midGain, sideGain, peakGain = DIALOG_MID_SIDE[level]
    peak = f"equalizer=f={DIALOG_PEAK_HZ}:t=q:w={number(DIALOG_PEAK_Q)}:g={number(peakGain)}"
    if names == ("FC",):
        return [peak]
    mid, side = decibels(midGain), decibels(sideGain)
    same, cross = (mid + side) / 2, (mid - side) / 2
    mix = {"FL": {"FL": same, "FR": cross}, "FR": {"FL": cross, "FR": same}}
    return [panFilter(layout, names, mix), f"{peak}:c=FL|FR"]


def nightFilter(level: str) -> Optional[str]:
    if level not in NIGHT_COMPRESSORS:
        return None
    threshold, ratio, knee, attack, release, makeup = NIGHT_COMPRESSORS[level]
    return (
        f"acompressor=threshold={number(decibels(threshold))}:ratio={number(ratio)}:knee={number(decibels(knee))}"
        f":attack={number(attack)}:release={number(release)}:makeup={number(decibels(makeup))}"
    )


def levelingGain(integratedLufs: Optional[float]) -> Optional[float]:
    """The leveling gain in dB for a measured loudness, or None when the loudness is not known."""
    if integratedLufs is None or not math.isfinite(integratedLufs):
        return None
    return max(-LEVELING_MAX_GAIN, min(LEVELING_MAX_GAIN, LEVELING_TARGET_LUFS - integratedLufs))


def eqFilters(bands: List[float]) -> List[str]:
    filters = []
    last = len(player_settings.EQ_FREQUENCIES) - 1
    for position, (frequency, gain) in enumerate(zip(player_settings.EQ_FREQUENCIES, bands)):
        if not gain:
            continue
        if position == 0:
            filters.append(f"lowshelf=f={frequency}:g={number(gain)}")
        elif position == last:
            filters.append(f"highshelf=f={frequency}:g={number(gain)}")
        else:
            filters.append(f"equalizer=f={frequency}:t=q:w={number(player_settings.EQ_PEAK_Q)}:g={number(gain)}")
    return filters


def downmixFilters(mode: str, names: Tuple[str, ...]) -> Tuple[List[str], Tuple[str, ...]]:
    """The filters of a downmix and the channel names left after it."""
    if mode not in DOWNMIX_GAINS and mode != "mono":
        return [], names
    filters = []
    centerGain, surroundGain = DOWNMIX_GAINS["stereo" if mode == "mono" else mode]
    if names != ("FL", "FR"):
        center, surround = decibels(centerGain), decibels(surroundGain)
        if names == ("FC",):
            mix = {"FL": {"FC": center}, "FR": {"FC": center}}
        else:
            left = {"FL": 1.0}
            right = {"FR": 1.0}
            if "FC" in names:
                left["FC"] = right["FC"] = center
            for name in names:
                if name in SURROUND_NAMES:
                    (left if name[1] == "L" else right)[name] = surround
            mix = {"FL": left, "FR": right}
        filters.append(panFilter("stereo", ("FL", "FR"), mix))
    if mode == "mono":
        gain = decibels(MONO_GAIN_DB)
        both = {"FL": gain, "FR": gain}
        filters.append(panFilter("stereo", ("FL", "FR"), {"FL": both, "FR": both}))
    return filters, ("FL", "FR")


def balanceFilter(balance: int, layout: str, names: Tuple[str, ...]) -> Optional[str]:
    """The equal-power stereo pan of the front left and right, with every other channel kept."""
    if not balance or "FL" not in names or "FR" not in names:
        return None
    pan = max(-1.0, min(1.0, balance / 100.0))
    if pan <= 0:
        angle = (pan + 1) * math.pi / 2
        mix = {"FL": {"FL": 1.0, "FR": math.cos(angle)}, "FR": {"FR": math.sin(angle)}}
    else:
        angle = pan * math.pi / 2
        mix = {"FL": {"FL": math.cos(angle)}, "FR": {"FL": math.sin(angle), "FR": 1.0}}
    return panFilter(layout, names, mix)


def limiterFilter() -> str:
    return (
        f"alimiter=limit={number(decibels(LIMIT_DB))}:attack={LIMITER_ATTACK_MS}:release={LIMITER_RELEASE_MS}"
        ":level=0:latency=1"
    )


def buildAudioPlan(
    audio: Dict[str, Any], channels: Optional[int], layout: Optional[str], integratedLufs: Optional[float] = None
) -> AudioPlan:
    """
    The filter chain for a full audio settings object on a source of the given channel count and
    layout. integratedLufs is the track's measured loudness, used when leveling is on.
    """
    sourceChannels = int(channels or 2)
    layoutName, names = workingLayout(sourceChannels, layout)
    stages: List[str] = []
    stages += dialogFilters(audio.get("dialog", "off"), layoutName, names)
    downmix, names = downmixFilters(audio.get("downmix", "auto"), names)
    if downmix:
        stages += downmix
        layoutName = "stereo"
    eq = audio.get("eq") or {}
    stages += eqFilters(list(eq.get("bands") or []))
    night = nightFilter(audio.get("night", "off"))
    if night:
        stages.append(night)
    gain = levelingGain(integratedLufs) if audio.get("leveling") else None
    if gain is not None and abs(gain) >= 0.05:
        stages.append(f"volume={gain:.2f}dB")
    boost = int(audio.get("boost") or 100)
    if boost != 100:
        stages.append(f"volume={number(boost / 100.0)}")
    balance = balanceFilter(int(audio.get("balance") or 0), layoutName, names)
    if balance:
        stages.append(balance)
    if stages:
        stages.append(limiterFilter())
    chain = [f"aformat=sample_fmts=fltp:channel_layouts={workingLayout(sourceChannels, layout)[0]}", *stages]
    chain.append(f"aformat=sample_fmts=fltp:channel_layouts={layoutName}")
    return AudioPlan(filter=",".join(chain), channels=len(names), processed=bool(stages))


def describeChannels(channels: int) -> str:
    """A plain name of a channel count, such as 5.1 surround."""
    if channels == 1:
        return "mono"
    if channels == 2:
        return "stereo"
    return "5.1 surround" if channels == 6 else f"{channels} channels"
