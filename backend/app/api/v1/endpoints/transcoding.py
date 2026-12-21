from fastapi import APIRouter, Depends, HTTPException, Query, status, BackgroundTasks
from typing import List, Optional
import asyncpg
import json
import logging
from pathlib import Path
from pydantic import BaseModel, Field

from app.db import get_db
from app.api.v1.endpoints.auth import get_current_user, require_permission
from app.schemas.user import User
from app.schemas.transcoding import (
    TranscodingProfileCreate,
    TranscodingProfileUpdate,
    TranscodingProfileResponse,
    TranscodingJobCreate,
    TranscodingJobPage,
    TranscodingJobResponse,
    TranscodingRuleCreate,
    TranscodingRuleUpdate,
    TranscodingRuleResponse,
    HardwareAccelDevice,
    MediaFileInfo,
)
from app.benchmarks import store as benchmark_store
from app.core.cache import getCacheClient
from app.services import transcoding
from app.services.playback import limits
from app.services.transcoding import hardware_accel_service, ffmpeg_service, rowDict

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/options")
async def get_transcoding_options(current_user: User = Depends(get_current_user)):
    """Every choice the transcoding page offers, with the ranges and defaults the backend enforces."""
    return transcoding.transcodingOptions()


def _invalidSettings(error: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error))


# Hardware Acceleration Endpoints
@router.get("/hardware", response_model=List[HardwareAccelDevice])
async def get_hardware_devices(
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get available hardware acceleration devices"""
    rows = await conn.fetch("""
        SELECT * FROM hardware_accel_devices
        WHERE is_available = true
        ORDER BY device_type, device_index
        """)
    return [dict(row) for row in rows]


@router.post("/hardware/detect")
async def detect_hardware_devices(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("system.settings")),
):
    """
    Detect and save hardware acceleration devices, and ask the stream service and the
    transcode worker to test their hardware again.
    """

    async def detect_and_save():
        try:
            devices = await hardware_accel_service.detect_all_devices()
            await hardware_accel_service.save_devices_to_db(devices)
        except Exception:
            logger.exception("Hardware detection could not save the devices it found")

    background_tasks.add_task(detect_and_save)
    client = await getCacheClient()
    if client is not None:
        try:
            await benchmark_store.requestStreamDetection(client)
            from app.tasks.celery_app import celery_app

            celery_app.send_task("app.tasks.benchmarks.detectTranscodeHardware", queue="transcode")
        except Exception as error:
            logger.warning(f"Could not ask the conversion services to detect their hardware. {error}")

    return {"message": "Hardware detection started"}


async def _publishedHardware(client, key: str) -> Optional[dict]:
    raw = await client.get(key) if client is not None else None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


@router.get("/hardware/pipeline")
async def get_pipeline_hardware(current_user: User = Depends(get_current_user)):
    """
    What the conversion pipeline uses, as each place that converts tested it: the stream
    service for playback and the transcode worker for batch jobs. Either is null until it
    has reported, which it does on start, on Detect Hardware and with every batch job.
    """
    client = await getCacheClient()
    return {
        "stream": await _publishedHardware(client, limits.STREAM_HARDWARE_KEY),
        "transcode": await _publishedHardware(client, transcoding.WORKER_HARDWARE_KEY),
    }


class BenchmarkRequest(BaseModel):
    targets: List[str] = Field(default_factory=lambda: list(benchmark_store.TARGETS))


@router.post("/benchmarks", status_code=status.HTTP_202_ACCEPTED)
async def start_benchmark(
    body: BenchmarkRequest,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Start a benchmark run in the stream service, the transcode worker or both."""
    targets = [target for target in dict.fromkeys(body.targets) if target in benchmark_store.TARGETS]
    if not targets:
        raise HTTPException(status_code=422, detail="Name the stream service, the transcode worker or both.")
    client = await getCacheClient()
    if client is None:
        raise HTTPException(status_code=503, detail="Benchmarks need the cache server, which can't be reached.")
    active = await benchmark_store.collectFinished(conn, client)
    busy = {state.get("target") for state in active}
    if busy & set(targets):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A benchmark is already running there.")
    return {"runs": [await benchmark_store.requestRun(client, target) for target in targets]}


@router.get("/benchmarks")
async def get_benchmarks(
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Runs in progress, earlier runs newest first, and the conversion limit they give."""
    client = await getCacheClient()
    active = await benchmark_store.collectFinished(conn, client) if client is not None else []
    history = await benchmark_store.loadHistory(conn)
    limit = await limits.conversionLimit(conn)
    return {"active": active, "history": history, "limit": limit.toDict()}


# Transcoding Profiles Endpoints
@router.get("/profiles", response_model=List[TranscodingProfileResponse])
async def get_transcoding_profiles(
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get all transcoding profiles"""
    rows = await conn.fetch("SELECT * FROM transcoding_profiles ORDER BY name")
    return [rowDict(row) for row in rows]


@router.get("/profiles/{profile_id}", response_model=TranscodingProfileResponse)
async def get_transcoding_profile(
    profile_id: int,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get transcoding profile by ID"""
    row = await conn.fetchrow("SELECT * FROM transcoding_profiles WHERE id = $1", profile_id)

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding profile with id {profile_id} not found",
        )

    return rowDict(row)


@router.post(
    "/profiles",
    response_model=TranscodingProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_transcoding_profile(
    profile: TranscodingProfileCreate,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Create a new transcoding profile"""
    existing = await conn.fetchrow("SELECT id FROM transcoding_profiles WHERE name = $1", profile.name)

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Transcoding profile with name '{profile.name}' already exists",
        )

    row = await conn.fetchrow(
        """
        INSERT INTO transcoding_profiles (
            name, description, container, video_codec, video_quality_mode,
            video_quality_value, video_preset, audio_codec, audio_bitrate,
            audio_channels, resolution, fps, hardware_accel_type,
            hardware_accel_device, tune, custom_ffmpeg_args, is_system
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, false)
        RETURNING *
        """,
        profile.name,
        profile.description,
        profile.container,
        profile.video_codec,
        profile.video_quality_mode,
        profile.video_quality_value,
        profile.video_preset,
        profile.audio_codec,
        profile.audio_bitrate,
        profile.audio_channels,
        profile.resolution,
        profile.fps,
        profile.hardware_accel_type,
        profile.hardware_accel_device,
        profile.tune,
        profile.custom_ffmpeg_args,
    )

    return rowDict(row)


@router.put("/profiles/{profile_id}", response_model=TranscodingProfileResponse)
async def update_transcoding_profile(
    profile_id: int,
    profile: TranscodingProfileUpdate,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update transcoding profile"""
    existing = await conn.fetchrow("SELECT * FROM transcoding_profiles WHERE id = $1", profile_id)

    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding profile with id {profile_id} not found",
        )

    changes = {field: value for field, value in profile.model_dump(exclude_unset=True).items() if value is not None}
    try:
        transcoding.validateProfileSettings({**rowDict(existing), **changes})
    except ValueError as error:
        raise _invalidSettings(error)

    update_fields = []
    update_values = []
    param_count = 1

    for field, value in changes.items():
        update_fields.append(f"{field} = ${param_count}")
        update_values.append(value)
        param_count += 1

    if not update_fields:
        return rowDict(existing)

    update_fields.append("updated_at = NOW()")
    update_values.append(profile_id)

    query = f"""
        UPDATE transcoding_profiles
        SET {', '.join(update_fields)}
        WHERE id = ${param_count}
        RETURNING *
    """

    row = await conn.fetchrow(query, *update_values)
    return rowDict(row)


@router.delete("/profiles/{profile_id}")
async def delete_transcoding_profile(
    profile_id: int,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete transcoding profile"""
    in_use = await conn.fetchval("SELECT COUNT(*) FROM transcoding_jobs WHERE profile_id = $1", profile_id)

    if in_use > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete profile. It is being used by {in_use} job(s)",
        )

    result = await conn.execute("DELETE FROM transcoding_profiles WHERE id = $1", profile_id)

    if result == "DELETE 0":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding profile with id {profile_id} not found",
        )

    return {"message": "Transcoding profile deleted successfully"}


# Transcoding Jobs Endpoints
# Jobs a user sees are their own and the ones rules created, which belong to nobody.
_VISIBLE_JOBS = "(user_id = $1 OR user_id IS NULL)"


@router.get("/jobs", response_model=List[TranscodingJobResponse])
async def get_transcoding_jobs(
    status_filter: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get transcoding jobs"""
    rows = await conn.fetch(
        f"""
        SELECT * FROM transcoding_jobs
        WHERE {_VISIBLE_JOBS} AND ($2::text IS NULL OR status = $2)
        ORDER BY created_at DESC, id DESC
        """,
        current_user.id,
        status_filter,
    )
    return [rowDict(row) for row in rows]


@router.get("/jobs/page", response_model=TranscodingJobPage)
async def get_transcoding_job_page(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Part of the visible transcoding jobs, newest first, with how many there are in all."""
    rows = await conn.fetch(
        f"""
        SELECT * FROM transcoding_jobs
        WHERE {_VISIBLE_JOBS}
        ORDER BY created_at DESC, id DESC
        LIMIT $2 OFFSET $3
        """,
        current_user.id,
        limit,
        offset,
    )
    total = await conn.fetchval(f"SELECT count(*) FROM transcoding_jobs WHERE {_VISIBLE_JOBS}", current_user.id)
    return {"items": [rowDict(row) for row in rows], "total": total}


@router.get("/jobs/{job_id}", response_model=TranscodingJobResponse)
async def get_transcoding_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get transcoding job by ID"""
    row = await conn.fetchrow(
        f"SELECT * FROM transcoding_jobs WHERE id = $2 AND {_VISIBLE_JOBS}",
        current_user.id,
        job_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding job with id {job_id} not found",
        )

    return rowDict(row)


@router.post(
    "/jobs",
    response_model=TranscodingJobResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_transcoding_job(
    job: TranscodingJobCreate,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Create a new transcoding job"""
    try:
        return await transcoding.createJob(
            conn,
            inputPath=job.input_path,
            profileId=job.profile_id,
            userId=current_user.id,
            mediaId=job.media_id,
            mediaType=job.media_type,
            outputAction=job.output_action,
            useMediaProfileNaming=job.use_media_profile_naming,
            outputPath=job.output_path,
            hardwareAccelType=job.hardware_accel_type,
            hardwareAccelDevice=job.hardware_accel_device,
        )
    except FileNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))
    except LookupError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error))
    except transcoding.JobExistsError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))


@router.delete("/jobs/{job_id}")
async def cancel_transcoding_job(
    job_id: int,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Cancel a transcoding job"""
    job = await conn.fetchrow(
        f"SELECT * FROM transcoding_jobs WHERE id = $2 AND {_VISIBLE_JOBS}",
        current_user.id,
        job_id,
    )

    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding job with id {job_id} not found",
        )

    if job["status"] not in ["pending", "queued", "processing"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel job with status '{job['status']}'",
        )

    # Revoke Celery task if exists
    if job["celery_task_id"]:
        from app.tasks.celery_app import celery_app

        celery_app.control.revoke(job["celery_task_id"], terminate=True)

    # Update job status
    await conn.execute(
        """
        UPDATE transcoding_jobs
        SET status = 'cancelled', updated_at = NOW()
        WHERE id = $1
        """,
        job_id,
    )

    return {"message": "Transcoding job cancelled"}


# Transcoding Rules Endpoints
@router.get("/rules", response_model=List[TranscodingRuleResponse])
async def get_transcoding_rules(
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Get all transcoding rules"""
    rows = await conn.fetch("SELECT * FROM transcoding_rules ORDER BY priority DESC, name")
    return [rowDict(row) for row in rows]


@router.post(
    "/rules",
    response_model=TranscodingRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_transcoding_rule(
    rule: TranscodingRuleCreate,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Create a new transcoding rule"""
    existing = await conn.fetchrow("SELECT id FROM transcoding_rules WHERE name = $1", rule.name)

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Transcoding rule with name '{rule.name}' already exists",
        )

    row = await conn.fetchrow(
        """
        INSERT INTO transcoding_rules (
            name, enabled, priority, trigger_type, conditions, profile_id,
            output_action, use_media_profile_naming, media_types
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        RETURNING *
        """,
        rule.name,
        rule.enabled,
        rule.priority,
        rule.trigger_type,
        rule.conditions,
        rule.profile_id,
        rule.output_action,
        rule.use_media_profile_naming,
        rule.media_types,
    )

    return rowDict(row)


@router.put("/rules/{rule_id}", response_model=TranscodingRuleResponse)
async def update_transcoding_rule(
    rule_id: int,
    rule: TranscodingRuleUpdate,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Update transcoding rule"""
    existing = await conn.fetchrow("SELECT * FROM transcoding_rules WHERE id = $1", rule_id)

    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding rule with id {rule_id} not found",
        )

    update_fields = []
    update_values = []
    param_count = 1

    for field, value in rule.model_dump(exclude_unset=True).items():
        if value is not None:
            update_fields.append(f"{field} = ${param_count}")
            update_values.append(value)
            param_count += 1

    if not update_fields:
        return rowDict(existing)

    update_fields.append("updated_at = NOW()")
    update_values.append(rule_id)

    query = f"""
        UPDATE transcoding_rules
        SET {', '.join(update_fields)}
        WHERE id = ${param_count}
        RETURNING *
    """

    row = await conn.fetchrow(query, *update_values)
    return rowDict(row)


@router.delete("/rules/{rule_id}")
async def delete_transcoding_rule(
    rule_id: int,
    current_user: User = Depends(require_permission("system.settings")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """Delete transcoding rule"""
    result = await conn.execute("DELETE FROM transcoding_rules WHERE id = $1", rule_id)

    if result == "DELETE 0":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcoding rule with id {rule_id} not found",
        )

    return {"message": "Transcoding rule deleted successfully"}


def _frame_rate(value) -> Optional[float]:
    """ffprobe's frame rate fraction, such as 24000/1001, as a number. Anything else gives None."""
    from fractions import Fraction

    try:
        rate = Fraction(str(value))
        return float(rate) if rate.denominator else None
    except ValueError, ZeroDivisionError:
        return None


# Media Info Endpoint
@router.get("/media-info")
async def get_media_info(
    file_path: str,
    current_user: User = Depends(require_permission("system.settings")),
):
    """
    Get media file information using ffprobe. It reads any path on the server, so it
    needs the system settings permission.
    """
    file = Path(file_path)
    if not file.exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File not found: {file_path}",
        )

    try:
        info = await ffmpeg_service.get_media_info(file_path)

        format_info = info.get("format", {})
        video_stream = next(
            (s for s in info.get("streams", []) if s.get("codec_type") == "video"),
            None,
        )
        audio_stream = next(
            (s for s in info.get("streams", []) if s.get("codec_type") == "audio"),
            None,
        )

        return {
            "format_name": format_info.get("format_name", ""),
            "duration": float(format_info.get("duration", 0)),
            "size": int(format_info.get("size", 0)),
            "bit_rate": int(format_info.get("bit_rate", 0)),
            "video_codec": video_stream.get("codec_name") if video_stream else None,
            "video_resolution": f"{video_stream.get('width')}x{video_stream.get('height')}" if video_stream else None,
            "video_fps": _frame_rate(video_stream.get("r_frame_rate")) if video_stream else None,
            "audio_codec": audio_stream.get("codec_name") if audio_stream else None,
            "audio_channels": audio_stream.get("channels") if audio_stream else None,
            "audio_bitrate": int(audio_stream.get("bit_rate", 0)) if audio_stream else None,
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting media info: {str(e)}",
        )
