import asyncio
import subprocess
import json
from pathlib import Path
from typing import Dict, Optional, List, Callable, Any
import asyncpg

from app.db import get_pool
from app.services import media_types, release_vocab

# Seconds an ffprobe call may run before it is stopped.
FFPROBE_TIMEOUT_SECONDS = 30

# Video encoders a profile can choose, with the encoder each hardware type swaps in. A
# hardware type with no entry for a codec encodes it on the CPU.
VIDEO_CODECS = (
    {
        "value": "libx264",
        "label": "H.264 (libx264)",
        "hardware": {"nvidia": "h264_nvenc", "intel": "h264_qsv", "amd": "h264_vaapi"},
    },
    {
        "value": "libx265",
        "label": "H.265 (libx265)",
        "hardware": {"nvidia": "hevc_nvenc", "intel": "hevc_qsv", "amd": "hevc_vaapi"},
    },
    {"value": "libaom-av1", "label": "AV1", "hardware": {"nvidia": "av1_nvenc", "intel": "av1_qsv"}},
    {"value": "libvpx-vp9", "label": "VP9", "hardware": {"intel": "vp9_qsv", "amd": "vp9_vaapi"}},
)
CONTAINERS = (
    {"value": "mkv", "label": "MKV"},
    {"value": "mp4", "label": "MP4"},
    {"value": "webm", "label": "WebM"},
)
# Quality modes, each with the range its value must fall in. Lossless takes no value.
QUALITY_MODES = (
    {"value": "crf", "label": "CRF (Constant Rate Factor)", "min": 0, "max": 51},
    {"value": "bitrate", "label": "Bitrate", "min": 100, "max": 100000},
    {"value": "lossless", "label": "Lossless", "min": None, "max": None},
)
AUDIO_CODECS = (
    {"value": "aac", "label": "AAC"},
    {"value": "opus", "label": "Opus"},
    {"value": "flac", "label": "FLAC"},
    {"value": "copy", "label": "Copy (no re-encode)"},
)
# Channel layouts with the channel count ffmpeg is given. original keeps the source layout.
AUDIO_CHANNELS = (
    {"value": "original", "label": "Original", "count": None},
    {"value": "mono", "label": "Mono", "count": 1},
    {"value": "stereo", "label": "Stereo", "count": 2},
    {"value": "2.0", "label": "2.0", "count": 2},
    {"value": "5.1", "label": "5.1", "count": 6},
    {"value": "7.1", "label": "7.1", "count": 8},
)
# Output resolutions. Each one scales to its nominal height and keeps the aspect ratio.
TRANSCODE_RESOLUTIONS = ("2160p", "1080p", "720p", "480p")
RESOLUTIONS = ({"value": "original", "label": "Original"},) + tuple(
    {"value": value, "label": "4K (2160p)" if value == "2160p" else value} for value in TRANSCODE_RESOLUTIONS
)
HARDWARE_TYPES = ("cpu", "nvidia", "intel", "amd")
TRIGGER_TYPES = (
    {"value": "on_download", "label": "On Download"},
    {"value": "on_import", "label": "On Import"},
    {"value": "scheduled", "label": "Scheduled"},
)
OUTPUT_ACTIONS = (
    {"value": "replace", "label": "Replace original file"},
    {"value": "new_file", "label": "Create new file"},
)
RULE_MEDIA_TYPES = ("movie", "show", "anime")

# Settings a new transcoding profile starts with.
PROFILE_DEFAULTS = {
    "container": "mkv",
    "video_codec": "libx265",
    "video_quality_mode": "crf",
    "video_quality_value": 23,
    "video_preset": "medium",
    "audio_codec": "aac",
    "audio_bitrate": 192,
    "audio_channels": "original",
    "resolution": "original",
    "fps": "original",
}
# Settings a new rule starts with.
RULE_DEFAULTS = {"trigger_type": "on_download", "output_action": "replace", "media_types": list(RULE_MEDIA_TYPES)}

# Profile columns checked against the option tables, with the table each must come from.
_PROFILE_CHOICES = {
    "container": CONTAINERS,
    "video_codec": VIDEO_CODECS,
    "video_quality_mode": QUALITY_MODES,
    "audio_codec": AUDIO_CODECS,
    "audio_channels": AUDIO_CHANNELS,
    "resolution": RESOLUTIONS,
}


def values(table) -> tuple:
    """The values of an option table."""
    return tuple(entry["value"] for entry in table)


def transcodingOptions() -> Dict[str, Any]:
    """Every option the transcoding page offers, with the defaults new profiles and rules start with."""
    return {
        "video_codecs": [{"value": c["value"], "label": c["label"]} for c in VIDEO_CODECS],
        "containers": list(CONTAINERS),
        "quality_modes": list(QUALITY_MODES),
        "audio_codecs": list(AUDIO_CODECS),
        "audio_channels": [{"value": c["value"], "label": c["label"]} for c in AUDIO_CHANNELS],
        "resolutions": list(RESOLUTIONS),
        "trigger_types": list(TRIGGER_TYPES),
        "output_actions": list(OUTPUT_ACTIONS),
        "media_types": list(RULE_MEDIA_TYPES),
        "profile_defaults": PROFILE_DEFAULTS,
        "rule_defaults": RULE_DEFAULTS,
    }


def validateProfileSettings(settings: Dict[str, Any]) -> None:
    """
    Raise ValueError when a profile setting is not one the option tables offer, or when the
    quality value is outside its mode's range. Settings left out or None are not checked.
    """
    for column, table in _PROFILE_CHOICES.items():
        value = settings.get(column)
        if value is not None and value not in values(table):
            raise ValueError(f"{column} must be one of {', '.join(values(table))}")
    hardware = settings.get("hardware_accel_type")
    if hardware is not None and hardware not in HARDWARE_TYPES:
        raise ValueError(f"hardware_accel_type must be one of {', '.join(HARDWARE_TYPES)}")
    mode = next((m for m in QUALITY_MODES if m["value"] == settings.get("video_quality_mode")), None)
    quality = settings.get("video_quality_value")
    if mode and mode["min"] is not None and quality is not None and not mode["min"] <= quality <= mode["max"]:
        raise ValueError(f"video_quality_value for {mode['value']} must be between {mode['min']} and {mode['max']}")


def jsonValue(value: Any) -> Any:
    """
    A jsonb column as a Python value. Rows written before the pool's codec handled encoding
    hold the JSON text as a jsonb string, which decodes to a str and is parsed here.
    """
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


# jsonb columns of the transcoding tables.
_JSON_COLUMNS = ("custom_ffmpeg_args", "profile_snapshot", "conditions")


def rowDict(row) -> Dict[str, Any]:
    """A transcoding table row as a dict with its jsonb columns read as Python values."""
    data = dict(row)
    for column in _JSON_COLUMNS:
        if column in data:
            data[column] = jsonValue(data[column])
    return data


class HardwareAccelerationService:
    """Detects and manages hardware acceleration devices"""

    def get_cpu_name(self) -> str:
        """Get CPU model name"""
        try:
            # Try lscpu command (available in most Linux containers)
            try:
                result = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=5)
                if result.returncode == 0:
                    for line in result.stdout.split("\n"):
                        if line.startswith("Model name:"):
                            cpu_name = line.split(":", 1)[1].strip()
                            if cpu_name:
                                return cpu_name
            except (FileNotFoundError, Exception) as e:
                print(f"lscpu failed: {e}")

            # Try Linux /proc/cpuinfo
            try:
                if Path("/proc/cpuinfo").exists():
                    with open("/proc/cpuinfo", "r") as f:
                        for line in f:
                            if line.startswith("model name"):
                                cpu_name = line.split(":", 1)[1].strip()
                                if cpu_name:
                                    return cpu_name
            except Exception as e:
                print(f"/proc/cpuinfo failed: {e}")

            # Try Windows PowerShell (for native Windows)
            try:
                result = subprocess.run(
                    [
                        "powershell",
                        "-Command",
                        "Get-CimInstance -ClassName Win32_Processor | Select-Object -ExpandProperty Name",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if result.returncode == 0:
                    cpu_name = result.stdout.strip()
                    if cpu_name:
                        print(f"Detected CPU via PowerShell: {cpu_name}")
                        return cpu_name
                    print(f"PowerShell output: {result.stdout}")
                else:
                    print(f"PowerShell return code: {result.returncode}, stderr: {result.stderr}")
            except (FileNotFoundError, Exception) as e:
                print(f"PowerShell failed: {e}")

            # Try macOS sysctl
            try:
                result = subprocess.run(
                    ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0:
                    cpu_name = result.stdout.strip()
                    if cpu_name:
                        return cpu_name
            except (FileNotFoundError, Exception) as e:
                print(f"sysctl failed: {e}")

            print("All CPU detection methods failed")
            return "CPU (Software Encoding)"
        except Exception as e:
            print(f"Error detecting CPU name: {e}")
            return "CPU (Software Encoding)"

    async def detect_nvidia_gpus(self) -> List[Dict[str, Any]]:
        """Detect NVIDIA GPUs using nvidia-smi"""
        try:
            proc = await asyncio.create_subprocess_exec(
                "nvidia-smi",
                "--query-gpu=index,name,uuid,pci.bus_id,compute_cap,memory.total,driver_version",
                "--format=csv,noheader,nounits",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode != 0:
                return []

            gpus = []
            for line in stdout.decode().strip().split("\n"):
                if not line:
                    continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 7:
                    gpus.append(
                        {
                            "device_type": "nvidia",
                            "device_index": int(parts[0]),
                            "device_name": parts[1],
                            "device_uuid": parts[2],
                            "pci_bus_id": parts[3],
                            "compute_capability": parts[4],
                            "memory_total": int(float(parts[5]) * 1024 * 1024),
                            "driver_version": parts[6],
                        }
                    )
            return gpus
        except FileNotFoundError:
            return []
        except Exception as e:
            print(f"Error detecting NVIDIA GPUs: {e}")
            return []

    async def detect_intel_gpus(self) -> List[Dict[str, Any]]:
        """Detect Intel GPUs using vainfo"""
        try:
            proc = await asyncio.create_subprocess_exec(
                "vainfo",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode != 0:
                return []

            output = stdout.decode() + stderr.decode()
            if "intel" in output.lower() and "driver" in output.lower():
                return [
                    {
                        "device_type": "intel",
                        "device_index": 0,
                        "device_name": "Intel Quick Sync Video",
                        "device_uuid": None,
                        "pci_bus_id": None,
                        "compute_capability": None,
                        "memory_total": None,
                        "driver_version": None,
                    }
                ]
            return []
        except FileNotFoundError:
            return []
        except Exception as e:
            print(f"Error detecting Intel GPUs: {e}")
            return []

    async def detect_amd_gpus(self) -> List[Dict[str, Any]]:
        """Detect AMD GPUs using rocm-smi"""
        try:
            proc = await asyncio.create_subprocess_exec(
                "rocm-smi",
                "--showproductname",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode != 0:
                return []

            output = stdout.decode()
            gpus = []
            device_index = 0

            for line in output.split("\n"):
                if "GPU" in line and ":" in line:
                    gpu_name = line.split(":")[-1].strip()
                    if gpu_name:
                        gpus.append(
                            {
                                "device_type": "amd",
                                "device_index": device_index,
                                "device_name": gpu_name,
                                "device_uuid": None,
                                "pci_bus_id": None,
                                "compute_capability": None,
                                "memory_total": None,
                                "driver_version": None,
                            }
                        )
                        device_index += 1
            return gpus
        except FileNotFoundError:
            return []
        except Exception as e:
            print(f"Error detecting AMD GPUs: {e}")
            return []

    async def detect_all_devices(self) -> List[Dict[str, Any]]:
        """Detect all available hardware acceleration devices"""
        all_devices = []

        # Always add CPU as an available option
        cpu_name = self.get_cpu_name()
        cpu_device = {
            "device_type": "cpu",
            "device_index": 0,
            "device_name": cpu_name,
            "device_uuid": None,
            "pci_bus_id": None,
            "compute_capability": None,
            "memory_total": None,
            "driver_version": None,
        }
        all_devices.append(cpu_device)

        nvidia_devices = await self.detect_nvidia_gpus()
        intel_devices = await self.detect_intel_gpus()
        amd_devices = await self.detect_amd_gpus()

        all_devices.extend(nvidia_devices)
        all_devices.extend(intel_devices)
        all_devices.extend(amd_devices)

        return all_devices

    async def save_devices_to_db(self, devices: List[Dict[str, Any]]) -> None:
        """Save detected devices to database"""
        pool = await get_pool()
        async with pool.acquire() as conn:
            for device in devices:
                await conn.execute(
                    """
                    INSERT INTO hardware_accel_devices (
                        device_type, device_index, device_name, device_uuid,
                        pci_bus_id, compute_capability, memory_total, driver_version,
                        is_available, last_detected
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, true, NOW())
                    ON CONFLICT (device_type, device_index)
                    DO UPDATE SET
                        device_name = EXCLUDED.device_name,
                        device_uuid = EXCLUDED.device_uuid,
                        pci_bus_id = EXCLUDED.pci_bus_id,
                        compute_capability = EXCLUDED.compute_capability,
                        memory_total = EXCLUDED.memory_total,
                        driver_version = EXCLUDED.driver_version,
                        is_available = true,
                        last_detected = NOW()
                    """,
                    device["device_type"],
                    device["device_index"],
                    device["device_name"],
                    device["device_uuid"],
                    device["pci_bus_id"],
                    device["compute_capability"],
                    device["memory_total"],
                    device["driver_version"],
                )

    async def get_devices_from_db(self) -> List[Dict[str, Any]]:
        """Get available devices from database"""
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT * FROM hardware_accel_devices
                WHERE is_available = true
                ORDER BY device_type, device_index
                """)
            return [dict(row) for row in rows]


class FFmpegService:
    """Handles FFmpeg transcoding operations with hardware acceleration"""

    def __init__(self):
        self.ffmpeg_path = "ffmpeg"
        self.ffprobe_path = "ffprobe"

    async def get_media_info(self, file_path: str) -> Dict[str, Any]:
        """Get media file information using ffprobe"""
        cmd = [
            self.ffprobe_path,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            file_path,
        ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # A damaged or crafted file can make ffprobe hang, so it is stopped after the
        # same limit the import's metadata extractor uses.
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=FFPROBE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise Exception(f"ffprobe timed out after {FFPROBE_TIMEOUT_SECONDS} seconds")

        if proc.returncode != 0:
            raise Exception(f"ffprobe failed: {stderr.decode()}")

        return json.loads(stdout)

    async def count_frames(self, file_path: str) -> Optional[int]:
        """Count total frames in video"""
        try:
            info = await self.get_media_info(file_path)
            for stream in info.get("streams", []):
                if stream.get("codec_type") == "video":
                    nb_frames = stream.get("nb_frames")
                    if nb_frames and nb_frames != "N/A":
                        return int(nb_frames)

                    duration = float(stream.get("duration", 0))
                    fps_str = stream.get("r_frame_rate", "0/1")
                    if "/" in fps_str:
                        num, den = map(int, fps_str.split("/"))
                        if den > 0:
                            fps = num / den
                            return int(duration * fps)
            return None
        except Exception as e:
            print(f"Error counting frames: {e}")
            return None

    def build_ffmpeg_command(
        self,
        input_path: str,
        output_path: str,
        profile: Dict[str, Any],
        hardware_accel_type: Optional[str] = None,
        hardware_accel_device: Optional[int] = None,
    ) -> List[str]:
        """Build FFmpeg command from profile settings"""
        cmd = [self.ffmpeg_path]

        # Hardware acceleration input
        if hardware_accel_type == "nvidia":
            cmd.extend(["-hwaccel", "cuda"])
            if hardware_accel_device is not None:
                cmd.extend(["-hwaccel_device", str(hardware_accel_device)])
        elif hardware_accel_type == "intel":
            cmd.extend(["-hwaccel", "qsv"])
            if hardware_accel_device is not None:
                cmd.extend(["-qsv_device", f"/dev/dri/renderD{128 + hardware_accel_device}"])
        elif hardware_accel_type == "amd":
            cmd.extend(["-hwaccel", "vaapi"])
            cmd.extend(["-vaapi_device", f"/dev/dri/renderD{128 + (hardware_accel_device or 0)}"])

        cmd.extend(["-i", input_path])

        # Video codec, swapped for the hardware encoder of the chosen device when it has one
        video_codec = profile.get("video_codec") or PROFILE_DEFAULTS["video_codec"]
        codec = next((c for c in VIDEO_CODECS if c["value"] == video_codec), None)
        if codec and hardware_accel_type:
            video_codec = codec["hardware"].get(hardware_accel_type, video_codec)

        cmd.extend(["-c:v", video_codec])

        # Video quality
        quality_mode = profile.get("video_quality_mode") or PROFILE_DEFAULTS["video_quality_mode"]
        quality_value = profile.get("video_quality_value")
        if quality_value is None:
            quality_value = PROFILE_DEFAULTS["video_quality_value"]

        if quality_mode == "crf":
            cmd.extend(["-crf", str(quality_value)])
        elif quality_mode == "bitrate":
            cmd.extend(["-b:v", f"{quality_value}k"])
        elif quality_mode == "lossless":
            if "nvenc" in video_codec:
                cmd.extend(["-preset", "lossless"])
            elif video_codec == "libx264":
                cmd.extend(["-crf", "0"])
            elif video_codec == "libx265":
                cmd.extend(["-x265-params", "lossless=1"])

        # Video preset
        if profile.get("video_preset"):
            cmd.extend(["-preset", profile["video_preset"]])

        # Tune
        if profile.get("tune"):
            cmd.extend(["-tune", profile["tune"]])

        # Resolution
        resolution = profile.get("resolution")
        if resolution in TRANSCODE_RESOLUTIONS:
            cmd.extend(["-vf", f"scale=-2:{release_vocab.resolutionHeight(resolution)}"])

        # FPS
        if profile.get("fps") and profile.get("fps") != "original":
            cmd.extend(["-r", profile["fps"]])

        # Audio codec
        audio_codec = profile.get("audio_codec") or PROFILE_DEFAULTS["audio_codec"]
        if audio_codec == "copy":
            cmd.extend(["-c:a", "copy"])
        else:
            cmd.extend(["-c:a", audio_codec])
            if profile.get("audio_bitrate"):
                cmd.extend(["-b:a", f"{profile['audio_bitrate']}k"])

        # Audio channels
        channels = next((c["count"] for c in AUDIO_CHANNELS if c["value"] == profile.get("audio_channels")), None)
        if channels:
            cmd.extend(["-ac", str(channels)])

        # Container format
        container = profile.get("container") or PROFILE_DEFAULTS["container"]
        if container and not output_path.endswith(f".{container}"):
            output_path = str(Path(output_path).with_suffix(f".{container}"))

        # Custom FFmpeg args
        if profile.get("custom_ffmpeg_args"):
            if isinstance(profile["custom_ffmpeg_args"], list):
                cmd.extend(profile["custom_ffmpeg_args"])
            elif isinstance(profile["custom_ffmpeg_args"], dict):
                for key, value in profile["custom_ffmpeg_args"].items():
                    cmd.extend([key, str(value)])

        # Progress tracking
        cmd.extend(["-progress", "pipe:1", "-stats_period", "1"])

        # Overwrite output
        cmd.extend(["-y"])

        # Output
        cmd.append(output_path)

        return cmd

    async def transcode(
        self,
        job_id: int,
        input_path: str,
        output_path: str,
        profile: Dict[str, Any],
        hardware_accel_type: Optional[str] = None,
        hardware_accel_device: Optional[int] = None,
        progress_callback: Optional[Callable] = None,
    ) -> bool:
        """Execute transcoding with progress tracking"""
        cmd = self.build_ffmpeg_command(
            input_path,
            output_path,
            profile,
            hardware_accel_type,
            hardware_accel_device,
        )

        print(f"Transcoding command: {' '.join(cmd)}")

        total_frames = await self.count_frames(input_path)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # Parse progress from stdout
        async def read_progress():
            progress_data = {}
            async for line in proc.stdout:
                line = line.decode().strip()
                if "=" in line:
                    key, value = line.split("=", 1)
                    progress_data[key] = value

                    if key == "progress" and progress_data.get("progress") in ["continue", "end"]:
                        frame = int(progress_data.get("frame", 0))
                        fps_val = float(progress_data.get("fps", 0))
                        bitrate = progress_data.get("bitrate", "0kbits/s")
                        size = int(progress_data.get("total_size", 0))
                        time_str = progress_data.get("out_time_us", "0")
                        speed = progress_data.get("speed", "0x")

                        progress_percent = 0
                        if total_frames and frame > 0:
                            progress_percent = min(100, (frame / total_frames) * 100)

                        if progress_callback:
                            await progress_callback(
                                job_id,
                                {
                                    "frame": frame,
                                    "fps": fps_val,
                                    "bitrate": bitrate,
                                    "size": size,
                                    "time": time_str,
                                    "speed": speed,
                                    "progress": progress_percent,
                                },
                            )

                        progress_data = {}

        await asyncio.gather(read_progress(), proc.wait())

        return proc.returncode == 0


# Job statuses that keep a file from getting another job. A file reaches the rule check more
# than once, since a restart recovers an import mid-flight and scheduled rules rescan the
# library, and a second encode would write the path the first one is still writing.
ACTIVE_JOB_STATUSES = ("pending", "queued", "processing", "completed")


class JobExistsError(Exception):
    """The input file already has an active or completed job."""

    def __init__(self, jobId: int):
        super().__init__(f"Transcoding job {jobId} already covers this file")
        self.jobId = jobId


def _outputPath(inputPath: Path, container: Optional[str], baseName: str) -> str:
    """The encode's target beside the input, with the profile container's extension."""
    suffix = f".{container}" if container else inputPath.suffix
    return str(inputPath.parent / f"{baseName}_transcoded{suffix}")


async def createJob(
    conn: asyncpg.Connection,
    *,
    inputPath: str,
    profileId: int,
    userId: Optional[int] = None,
    mediaId: Optional[int] = None,
    mediaType: Optional[str] = None,
    outputAction: str = "replace",
    useMediaProfileNaming: bool = True,
    outputPath: Optional[str] = None,
    hardwareAccelType: Optional[str] = None,
    hardwareAccelDevice: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Create and queue one transcoding job, for the jobs endpoint and for rules alike.

    The job freezes the profile's settings, so editing the profile later does not change an
    encode already queued. Hardware acceleration comes from the request when it names a
    type, and from the profile otherwise. userId is None for a job a rule created.
    Raises FileNotFoundError for a missing input, LookupError for an unknown profile and
    JobExistsError when the file already has a job.
    """
    source = Path(inputPath)
    if not source.exists():
        raise FileNotFoundError(f"Input file not found: {inputPath}")

    profileRow = await conn.fetchrow("SELECT * FROM transcoding_profiles WHERE id = $1", profileId)
    if not profileRow:
        raise LookupError(f"Transcoding profile with id {profileId} not found")
    # Row timestamps are not settings and are left out of the frozen copy.
    snapshot = {key: value for key, value in rowDict(profileRow).items() if key not in ("created_at", "updated_at")}

    existingJob = await conn.fetchval(
        "SELECT id FROM transcoding_jobs WHERE input_path = $1 AND status = ANY($2::text[]) LIMIT 1",
        inputPath,
        list(ACTIVE_JOB_STATUSES),
    )
    if existingJob:
        raise JobExistsError(existingJob)

    mediaTitle = None
    table = media_types.itemTable(mediaType) if mediaType in RULE_MEDIA_TYPES else None
    if mediaId and table:
        mediaTitle = await conn.fetchval(f"SELECT title FROM {table} WHERE id = $1", mediaId)

    if useMediaProfileNaming and mediaTitle:
        target = _outputPath(source, snapshot.get("container"), mediaTitle)
    elif outputPath and not useMediaProfileNaming:
        target = outputPath
    else:
        target = _outputPath(source, snapshot.get("container"), source.stem)

    if not hardwareAccelType:
        hardwareAccelType = snapshot.get("hardware_accel_type")
        hardwareAccelDevice = snapshot.get("hardware_accel_device")

    row = await conn.fetchrow(
        """
        INSERT INTO transcoding_jobs (
            user_id, media_id, media_type, media_title, input_path, output_path,
            output_action, use_media_profile_naming, profile_id, profile_snapshot,
            hardware_accel_type, hardware_accel_device, status, progress, file_size_input
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, 'pending', 0, $13)
        RETURNING *
        """,
        userId,
        mediaId,
        mediaType,
        mediaTitle,
        inputPath,
        target,
        outputAction,
        useMediaProfileNaming,
        profileId,
        snapshot,
        hardwareAccelType,
        hardwareAccelDevice,
        source.stat().st_size,
    )

    from app.tasks.transcoding import transcode_media_task

    task = transcode_media_task.delay(row["id"])
    row = await conn.fetchrow(
        "UPDATE transcoding_jobs SET celery_task_id = $1, status = 'queued' WHERE id = $2 RETURNING *",
        task.id,
        row["id"],
    )
    return rowDict(row)


hardware_accel_service = HardwareAccelerationService()
ffmpeg_service = FFmpegService()
