from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Literal, Optional, List, Dict, Any
from datetime import datetime

from app.services import transcoding


def to_camel(string: str) -> str:
    """Convert snake_case to camelCase"""
    components = string.split("_")
    return components[0] + "".join(x.title() for x in components[1:])


class CamelModel(BaseModel):
    """Transcoding requests and responses use camelCase keys. Snake case is also accepted."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)


OutputAction = Literal[transcoding.values(transcoding.OUTPUT_ACTIONS)]
TriggerType = Literal[transcoding.values(transcoding.TRIGGER_TYPES)]
RuleMediaType = Literal[transcoding.RULE_MEDIA_TYPES]


class HardwareAccelDevice(CamelModel):
    """Hardware acceleration device"""

    id: int
    device_type: str
    device_index: int
    device_name: Optional[str] = None
    device_uuid: Optional[str] = None
    pci_bus_id: Optional[str] = None
    compute_capability: Optional[str] = None
    memory_total: Optional[int] = None
    driver_version: Optional[str] = None
    is_available: bool
    last_detected: datetime


class TranscodingProfileCreate(CamelModel):
    """Create transcoding profile"""

    name: str
    description: Optional[str] = None
    container: str = transcoding.PROFILE_DEFAULTS["container"]
    video_codec: str = transcoding.PROFILE_DEFAULTS["video_codec"]
    video_quality_mode: str = transcoding.PROFILE_DEFAULTS["video_quality_mode"]
    video_quality_value: int = transcoding.PROFILE_DEFAULTS["video_quality_value"]
    video_preset: Optional[str] = transcoding.PROFILE_DEFAULTS["video_preset"]
    audio_codec: str = transcoding.PROFILE_DEFAULTS["audio_codec"]
    audio_bitrate: Optional[int] = transcoding.PROFILE_DEFAULTS["audio_bitrate"]
    audio_channels: Optional[str] = transcoding.PROFILE_DEFAULTS["audio_channels"]
    resolution: str = transcoding.PROFILE_DEFAULTS["resolution"]
    fps: Optional[str] = transcoding.PROFILE_DEFAULTS["fps"]
    hardware_accel_type: Optional[str] = None
    hardware_accel_device: Optional[int] = None
    tune: Optional[str] = None
    custom_ffmpeg_args: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def checkSettings(self):
        transcoding.validateProfileSettings(self.model_dump())
        return self


class TranscodingProfileUpdate(CamelModel):
    """Update transcoding profile. The endpoint checks the merged settings."""

    name: Optional[str] = None
    description: Optional[str] = None
    container: Optional[str] = None
    video_codec: Optional[str] = None
    video_quality_mode: Optional[str] = None
    video_quality_value: Optional[int] = None
    video_preset: Optional[str] = None
    audio_codec: Optional[str] = None
    audio_bitrate: Optional[int] = None
    audio_channels: Optional[str] = None
    resolution: Optional[str] = None
    fps: Optional[str] = None
    hardware_accel_type: Optional[str] = None
    hardware_accel_device: Optional[int] = None
    tune: Optional[str] = None
    custom_ffmpeg_args: Optional[Dict[str, Any]] = None


class TranscodingProfileResponse(CamelModel):
    """Transcoding profile response"""

    id: int
    name: str
    description: Optional[str]
    container: str
    video_codec: str
    video_quality_mode: str
    video_quality_value: int
    video_preset: Optional[str]
    audio_codec: str
    audio_bitrate: Optional[int]
    audio_channels: Optional[str]
    resolution: str
    fps: Optional[str]
    hardware_accel_type: Optional[str]
    hardware_accel_device: Optional[int]
    tune: Optional[str]
    custom_ffmpeg_args: Optional[Dict[str, Any]]
    is_system: bool
    created_at: datetime
    updated_at: datetime


class TranscodingJobCreate(CamelModel):
    """Create transcoding job"""

    media_id: Optional[int] = None
    media_type: Optional[str] = None
    input_path: str
    output_action: OutputAction = transcoding.RULE_DEFAULTS["output_action"]
    use_media_profile_naming: bool = Field(default=True, description="Use media profile naming format for output")
    output_path: Optional[str] = Field(
        default=None, description="Custom output path (only if use_media_profile_naming=False)"
    )
    profile_id: int
    hardware_accel_type: Optional[Literal[transcoding.HARDWARE_TYPES]] = Field(
        default=None, description="The device type, or None for the profile's own setting"
    )
    hardware_accel_device: Optional[int] = Field(default=None, description="GPU device index if multiple GPUs")


class TranscodingJobResponse(CamelModel):
    """Transcoding job response"""

    id: int
    user_id: Optional[int]
    media_id: Optional[int]
    media_type: Optional[str]
    media_title: Optional[str]
    input_path: str
    output_path: Optional[str]
    output_action: str
    use_media_profile_naming: bool
    profile_id: Optional[int]
    profile_snapshot: Dict[str, Any]
    hardware_accel_type: Optional[str]
    hardware_accel_device: Optional[int]
    status: str
    progress: float
    current_frame: Optional[int]
    total_frames: Optional[int]
    fps: Optional[float]
    speed: Optional[str]
    bitrate: Optional[str]
    file_size_input: Optional[int]
    file_size_output: Optional[int]
    eta_seconds: Optional[int]
    celery_task_id: Optional[str]
    error_message: Optional[str]
    log_file: Optional[str]
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    updated_at: datetime


class TranscodingJobPage(CamelModel):
    """Part of the transcoding jobs and how many there are in all"""

    items: List[TranscodingJobResponse]
    total: int


class TranscodingRuleCreate(CamelModel):
    """Create transcoding rule"""

    name: str
    enabled: bool = True
    priority: int = 0
    trigger_type: TriggerType = transcoding.RULE_DEFAULTS["trigger_type"]
    conditions: Dict[str, Any] = Field(
        default_factory=dict, description="Conditions like {file_size_gt: 10000000000, codec: 'h264'}"
    )
    profile_id: int
    output_action: OutputAction = transcoding.RULE_DEFAULTS["output_action"]
    use_media_profile_naming: bool = True
    media_types: List[RuleMediaType] = Field(default_factory=lambda: list(transcoding.RULE_DEFAULTS["media_types"]))


class TranscodingRuleUpdate(CamelModel):
    """Update transcoding rule"""

    name: Optional[str] = None
    enabled: Optional[bool] = None
    priority: Optional[int] = None
    trigger_type: Optional[TriggerType] = None
    conditions: Optional[Dict[str, Any]] = None
    profile_id: Optional[int] = None
    output_action: Optional[OutputAction] = None
    use_media_profile_naming: Optional[bool] = None
    media_types: Optional[List[RuleMediaType]] = None


class TranscodingRuleResponse(CamelModel):
    """Transcoding rule response"""

    id: int
    name: str
    enabled: bool
    priority: int
    trigger_type: str
    conditions: Dict[str, Any]
    profile_id: int
    output_action: str
    use_media_profile_naming: bool
    media_types: List[str]
    created_at: datetime
    updated_at: datetime


class MediaFileInfo(CamelModel):
    """Media file information from ffprobe"""

    format_name: str
    duration: float
    size: int
    bit_rate: int
    video_codec: Optional[str]
    video_resolution: Optional[str]
    video_fps: Optional[float]
    audio_codec: Optional[str]
    audio_channels: Optional[int]
    audio_bitrate: Optional[int]
