"""The server audio filter chain follows the players' audio math, ffmpeg accepts every chain it writes, and a session
asking for it converts only the audio to Dolby Digital while the video is copied."""

import shutil
import subprocess

import pytest

from app.services.playback import player_settings as ps
from app.services.playback import server_audio as sa
from app.services.playback.decision import METHOD_AUDIO, METHOD_TRANSCODE, DeviceCapabilities, decidePlayback
from app.stream.commands import audioArgs

LIMITER = "alimiter=limit=0.891251:attack=1:release=50:level=0:latency=1"


def plan(channels, layout, lufs=None, **audio):
    return sa.buildAudioPlan(ps.audioSettings(audio), channels, layout, lufs)


def chain(start, *stages, end=None):
    """The expected chain from its stages, framed by the format filters and the limiter."""
    parts = [f"aformat=sample_fmts=fltp:channel_layouts={start}", *stages]
    if stages:
        parts.append(LIMITER)
    parts.append(f"aformat=sample_fmts=fltp:channel_layouts={end or start}")
    return ",".join(parts)


def test_default_settings_only_convert_and_keep_a_surround_track_in_five_one():
    result = plan(6, "5.1")
    assert result.filter == chain("5.1")
    assert (result.channels, result.processed) == (6, False)
    # Seven point one folds into five point one, which is the most Dolby Digital carries.
    assert plan(8, "7.1").filter == chain("5.1")
    assert plan(8, "7.1").channels == 6


def test_sources_without_a_center_keep_their_channels():
    assert (plan(2, "stereo").channels, plan(1, "mono").channels, plan(4, "quad").channels) == (2, 1, 4)
    assert plan(2, None).filter == chain("stereo")
    assert plan(3, "2.1").filter == chain("2.1")


def test_clear_dialog_raises_the_center_and_lowers_the_rest():
    expected = "pan=5.1|FL=0.794328*FL|FR=0.794328*FR|FC=1.99526*FC|LFE=1*LFE|BL=0.794328*BL|BR=0.794328*BR"
    assert plan(6, "5.1", dialog="medium").filter == chain("5.1", expected)
    low = plan(6, "5.1(side)", dialog="low").filter
    assert "FC=1.41254*FC" in low and "FL=0.891251*FL" in low
    assert "FC=2.81838*FC" in plan(6, "5.1", dialog="high").filter


def test_clear_dialog_without_a_center_works_on_mid_and_side():
    expected = (
        "pan=stereo|FL=1.02663*FL+0.232299*FR|FR=0.232299*FL+1.02663*FR",
        "equalizer=f=2500:t=q:w=1:g=2:c=FL|FR",
    )
    assert plan(2, "stereo", dialog="low").filter == chain("stereo", *expected)
    high = plan(2, "stereo", dialog="high").filter
    # Mid +6 dB and side -6 dB give (1.99526 + 0.501187) / 2 and (1.99526 - 0.501187) / 2.
    assert "FL=1.24822*FL+0.747038*FR" in high and "g=4:c=FL|FR" in high
    # One channel gets only the peak, with no mid gain.
    assert plan(1, "mono", dialog="medium").filter == chain("mono", "equalizer=f=2500:t=q:w=1:g=3")
    assert plan(1, "mono", dialog="high").filter == chain("mono", "equalizer=f=2500:t=q:w=1:g=4")


def test_night_mode_is_a_compressor():
    light = "acompressor=threshold=0.0630957:ratio=3:knee=1.99526:attack=10:release=250:makeup=1.58489"
    strong = "acompressor=threshold=0.0316228:ratio=6:knee=1.99526:attack=5:release=200:makeup=2.51189"
    assert plan(2, "stereo", night="light").filter == chain("stereo", light)
    assert plan(2, "stereo", night="strong").filter == chain("stereo", strong)


def test_leveling_moves_toward_minus_twenty_lufs_within_twelve_db():
    assert plan(6, "5.1", -27.5, leveling=True).filter == chain("5.1", "volume=7.50dB")
    assert plan(2, "stereo", -40.0, leveling=True).filter == chain("stereo", "volume=12.00dB")
    assert plan(2, "stereo", -3.0, leveling=True).filter == chain("stereo", "volume=-12.00dB")
    # Without a measurement, or at the target already, nothing changes.
    assert plan(2, "stereo", None, leveling=True).filter == chain("stereo")
    assert plan(2, "stereo", -20.0, leveling=True).filter == chain("stereo")
    assert plan(2, "stereo", -27.5).filter == chain("stereo")


def test_the_equalizer_writes_shelves_at_the_ends_and_peaks_between():
    voice = plan(2, "stereo", eq={"preset": "voice"}).filter
    assert voice == chain(
        "stereo",
        "lowshelf=f=31:g=-3",
        "equalizer=f=62:t=q:w=1.4:g=-2",
        "equalizer=f=125:t=q:w=1.4:g=-1",
        "equalizer=f=500:t=q:w=1.4:g=2",
        "equalizer=f=1000:t=q:w=1.4:g=4",
        "equalizer=f=2000:t=q:w=1.4:g=4",
        "equalizer=f=4000:t=q:w=1.4:g=3",
        "equalizer=f=8000:t=q:w=1.4:g=1",
    )
    treble = plan(2, "stereo", eq={"preset": "custom", "bands": [0] * 9 + [5.5]}).filter
    assert treble == chain("stereo", "highshelf=f=16000:g=5.5")


def test_boost_is_a_linear_gain():
    assert plan(2, "stereo", boost=150).filter == chain("stereo", "volume=1.5")
    assert plan(2, "stereo", boost=200).filter == chain("stereo", "volume=2")


def test_downmixes_fold_to_stereo():
    itu = "pan=stereo|FL=1*FL+0.707946*FC+0.707946*BL|FR=1*FR+0.707946*FC+0.707946*BR"
    stereo = plan(6, "5.1", downmix="stereo")
    assert stereo.filter == chain("5.1", itu, end="stereo")
    assert stereo.channels == 2
    dialog = "pan=stereo|FL=1*FL+1*FC+0.501187*BL|FR=1*FR+1*FC+0.501187*BR"
    assert plan(6, "5.1", downmix="dialogStereo").filter == chain("5.1", dialog, end="stereo")
    mono = "pan=stereo|FL=0.707946*FL+0.707946*FR|FR=0.707946*FL+0.707946*FR"
    assert plan(6, "5.1", downmix="mono").filter == chain("5.1", itu, mono, end="stereo")
    assert plan(2, "stereo", downmix="mono").filter == chain("stereo", mono)
    assert plan(4, "quad", downmix="stereo").filter == chain(
        "quad", "pan=stereo|FL=1*FL+0.707946*BL|FR=1*FR+0.707946*BR", end="stereo"
    )
    assert plan(1, "mono", downmix="stereo").filter == chain(
        "mono", "pan=stereo|FL=0.707946*FC|FR=0.707946*FC", end="stereo"
    )
    # A stereo source needs no fold-down.
    assert plan(2, "stereo", downmix="stereo").filter == chain("stereo")


def test_balance_is_an_equal_power_pan_of_left_and_right():
    assert plan(2, "stereo", balance=50).filter == chain("stereo", "pan=stereo|FL=0.707107*FL|FR=0.707107*FL+1*FR")
    assert plan(2, "stereo", balance=-50).filter == chain("stereo", "pan=stereo|FL=1*FL+0.707107*FR|FR=0.707107*FR")
    full = plan(6, "5.1", balance=100).filter
    assert "pan=5.1|FL=0*FL|FR=1*FL+1*FR|FC=1*FC|LFE=1*LFE|BL=1*BL|BR=1*BR" in full
    # A mono picture of sound has no left and right to move between.
    assert plan(1, "mono", balance=40).filter == chain("mono")


def test_stages_run_in_the_order_the_players_use():
    # Dialog, downmix, equalizer, night, leveling then boost, balance, limiter.
    result = plan(
        6,
        "5.1",
        -30.0,
        dialog="low",
        downmix="stereo",
        eq={"preset": "custom", "bands": [4] + [0] * 9},
        night="light",
        leveling=True,
        boost=120,
        balance=50,
    )
    assert result.filter == chain(
        "5.1",
        "pan=5.1|FL=0.891251*FL|FR=0.891251*FR|FC=1.41254*FC|LFE=1*LFE|BL=0.891251*BL|BR=0.891251*BR",
        "pan=stereo|FL=1*FL+0.707946*FC+0.707946*BL|FR=1*FR+0.707946*FC+0.707946*BR",
        "lowshelf=f=31:g=4",
        "acompressor=threshold=0.0630957:ratio=3:knee=1.99526:attack=10:release=250:makeup=1.58489",
        "volume=10.00dB",
        "volume=1.2",
        "pan=stereo|FL=0.707107*FL|FR=0.707107*FL+1*FR",
        end="stereo",
    )
    assert result.channels == 2
    # A stereo source runs dialog before the mono downmix and the equalizer after it.
    stereo = plan(2, "stereo", dialog="low", downmix="mono", eq={"preset": "custom", "bands": [0] * 9 + [2]})
    names = [stage.split("=")[0] for stage in stereo.filter.split(",")]
    assert names == ["aformat", "pan", "equalizer", "pan", "highshelf", "alimiter", "aformat"]


CASES = [
    (6, "5.1", None, {"dialog": "high", "night": "strong", "eq": {"preset": "voice"}, "balance": 30}),
    (8, "7.1", -31.0, {"leveling": True, "downmix": "mono", "boost": 180}),
    (2, "stereo", None, {"dialog": "medium", "downmix": "dialogStereo", "balance": -70}),
    (1, "mono", -12.0, {"dialog": "low", "leveling": True, "downmix": "stereo"}),
    (4, "quad", None, {"night": "light", "downmix": "stereo"}),
    (6, "5.1(side)", None, {}),
]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
@pytest.mark.parametrize("channels, layout, lufs, audio", CASES)
def test_ffmpeg_accepts_the_chain_and_writes_dolby_digital(channels, layout, lufs, audio):
    result = plan(channels, layout, lufs, **audio)
    source = f"sine=frequency=440:sample_rate=48000:duration=1,aformat=channel_layouts={layout}"
    decision = {
        "audioAction": "convert",
        "audioCodec": "ac3",
        "audioChannels": result.channels,
        "audioBitrate": sa.OUTPUT_BITRATE,
        "audioFilter": result.filter,
    }
    command = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", source, *audioArgs(decision), "-f", "ac3"]
    finished = subprocess.run([*command, "-"], capture_output=True, timeout=60)
    assert finished.returncode == 0, finished.stderr.decode()
    assert len(finished.stdout) > 0
    # The ac3 frame header names the channel mode, so read the layout back through ffmpeg's own decoder.
    decoded = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "ac3", "-i", "-", "-f", "f32le", "-"],
        input=finished.stdout,
        capture_output=True,
        timeout=60,
    )
    assert decoded.returncode == 0, decoded.stderr.decode()
    samples = len(decoded.stdout) // 4
    assert samples % result.channels == 0
    assert abs(samples / result.channels - 48000) < 48000 * 0.1


def caps():
    return DeviceCapabilities.fromDict(
        {
            "videoCodecs": ["h264"],
            "audioCodecs": ["aac", "ac3", "eac3"],
            "containers": ["mp4", "mkv"],
            "mse": True,
            "maxAudioChannels": 6,
        }
    )


def row(audioCodec="eac3", channels=6, videoCodec="h264"):
    return {
        "file_path": "/media/Film.mkv",
        "bit_rate": 9_000_000,
        "streams": [
            {"index": 0, "type": "video", "codec": videoCodec, "width": 1920, "height": 1080, "pixFmt": "yuv420p"},
            {"index": 1, "type": "audio", "codec": audioCodec, "channels": channels, "channelLayout": "5.1"},
        ],
    }


def test_server_audio_converts_the_audio_and_copies_the_video():
    source = row()
    audio = source["streams"][1]
    assert decidePlayback(source, audio, None, caps()).method == "direct"
    audioPlan = plan(6, "5.1", dialog="medium")
    chosen = decidePlayback(source, audio, None, caps(), serverAudio=audioPlan)
    assert chosen.method == METHOD_AUDIO
    assert chosen.streamType == "hls"
    assert chosen.videoAction == "copy"
    assert (chosen.audioAction, chosen.audioCodec, chosen.audioChannels, chosen.audioBitrate) == (
        "convert",
        "ac3",
        6,
        640000,
    )
    assert chosen.audioFilter == audioPlan.filter
    assert chosen.reasons[-1] == "The audio settings are applied on the server, in Dolby Digital 5.1 surround."
    plain = decidePlayback(source, audio, None, caps(), serverAudio=plan(2, "stereo"))
    assert plain.reasons[-1] == "The audio is converted to Dolby Digital stereo for surround sound over ARC."


def test_server_audio_keeps_a_needed_video_conversion():
    source = row(videoCodec="mpeg2video")
    chosen = decidePlayback(source, source["streams"][1], None, caps(), serverAudio=plan(6, "5.1"))
    assert chosen.method == METHOD_TRANSCODE
    assert chosen.videoAction == "convert"
    assert chosen.audioCodec == "ac3" and chosen.audioFilter


def test_audio_arguments_carry_the_chain_into_the_encoder():
    decision = {"audioAction": "convert", "audioCodec": "ac3", "audioChannels": 6, "audioFilter": "anull"}
    assert audioArgs(decision) == ["-af", "anull", "-c:a", "ac3", "-b:a", "640000"]
    assert audioArgs({**decision, "audioFilter": None}) == ["-ac", "6", "-c:a", "ac3", "-b:a", "640000"]
    assert audioArgs({"audioAction": "convert", "audioCodec": "aac", "audioChannels": 2, "audioBitrate": 192000}) == [
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-b:a",
        "192000",
    ]
