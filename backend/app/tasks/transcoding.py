import time
from pathlib import Path

from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.core.webtransport import webtransport_manager
from app.services import transcoding
from app.services.transcoding import ffmpeg_service, jsonValue
from app.services.playback.active_streams import keepAsideIfPlayingSync


async def get_db_connection():
    """Take a connection from the shared pool."""
    pool = await get_pool()
    return await pool.acquire()


async def release_db_connection(conn):
    """
    Hand a connection back to the pool.

    Calling close() on it instead drops the underlying connection and makes the pool
    open a replacement on the next acquire, so a season pack would rebuild one
    connection per episode.
    """
    pool = await get_pool()
    await pool.release(conn)


async def repointLibraryFile(
    conn, mediaType: str, mediaId: int, inputPath: str, finalPath: str, size: int, replaced: bool
) -> None:
    """
    Point the library at an encoded file. The movie or episode row that held the input path
    takes the encoded path and size, and the encoded file gets its media_files row. A replaced
    input loses its media_files row, while a kept one stays as another version.
    """
    import asyncio

    from app.services import media_files, media_types
    from app.services.metadata_extractor import metadata_extractor

    table = media_types.fileRow(mediaType)
    if table:
        tableName, itemColumn = table
        await conn.execute(
            f"UPDATE {tableName} SET file_path = $1, file_size = $2, updated_at = NOW() "
            f"WHERE {itemColumn} = $3 AND file_path = $4",
            finalPath,
            size,
            mediaId,
            inputPath,
        )
    if replaced and inputPath != finalPath:
        await media_files.delete_one(conn, inputPath)
    metadata = await asyncio.to_thread(metadata_extractor.extract_metadata, finalPath)
    await media_files.store(
        conn, mediaType, mediaId, finalPath, media_files.attrs_from_metadata(finalPath, metadata, False)
    )


@celery_app.task(bind=True, max_retries=2)
def transcode_media_task(self, job_id: int):
    """
    Background task for media transcoding with progress tracking
    """

    async def run_transcoding():
        conn = await get_db_connection()

        try:
            # Get job details
            job = await conn.fetchrow("SELECT * FROM transcoding_jobs WHERE id = $1", job_id)

            if not job:
                raise ValueError(f"Job {job_id} not found")

            user_id = job["user_id"]
            input_path = job["input_path"]
            output_path = job["output_path"]
            output_action = job["output_action"]
            profile_snapshot = jsonValue(job["profile_snapshot"])
            hardware_accel_type = job["hardware_accel_type"]
            hardware_accel_device = job["hardware_accel_device"]

            # Validate input file exists
            if not Path(input_path).exists():
                raise FileNotFoundError(f"Input file not found: {input_path}")

            # Update status to processing
            await conn.execute(
                """
                UPDATE transcoding_jobs
                SET status = 'processing', started_at = NOW(), updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
            )

            # Get total frames for progress calculation
            total_frames = await ffmpeg_service.count_frames(input_path)

            if total_frames:
                await conn.execute(
                    "UPDATE transcoding_jobs SET total_frames = $1 WHERE id = $2",
                    total_frames,
                    job_id,
                )

            # Progress callback to update database and send WebTransport updates
            async def update_progress(job_id: int, progress_data: dict):
                # Update progress table
                await conn.execute(
                    """
                    INSERT INTO transcoding_progress (
                        job_id, frame, fps, bitrate, size, time, speed, progress, updated_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
                    ON CONFLICT (job_id) DO UPDATE SET
                        frame = EXCLUDED.frame,
                        fps = EXCLUDED.fps,
                        bitrate = EXCLUDED.bitrate,
                        size = EXCLUDED.size,
                        time = EXCLUDED.time,
                        speed = EXCLUDED.speed,
                        progress = EXCLUDED.progress,
                        updated_at = NOW()
                    """,
                    job_id,
                    progress_data.get("frame"),
                    progress_data.get("fps"),
                    progress_data.get("bitrate"),
                    progress_data.get("size"),
                    progress_data.get("time"),
                    progress_data.get("speed"),
                    progress_data.get("progress"),
                )

                # Update job progress
                await conn.execute(
                    """
                    UPDATE transcoding_jobs
                    SET progress = $1, current_frame = $2, fps = $3, speed = $4, bitrate = $5, updated_at = NOW()
                    WHERE id = $6
                    """,
                    progress_data.get("progress"),
                    progress_data.get("frame"),
                    progress_data.get("fps"),
                    progress_data.get("speed"),
                    progress_data.get("bitrate"),
                    job_id,
                )

                # Send WebTransport update to user
                try:
                    await webtransport_manager.send_transcoding_progress(
                        user_id,
                        job_id,
                        progress_data.get("progress", 0),
                        progress_data.get("fps", 0),
                        progress_data.get("speed", "0x"),
                        progress_data.get("frame", 0),
                        progress_data.get("bitrate", "0kbits/s"),
                    )
                except Exception as e:
                    print(f"Error sending WebTransport update: {e}")

            # Run FFmpeg transcoding
            success = await ffmpeg_service.transcode(
                job_id,
                input_path,
                output_path,
                profile_snapshot,
                hardware_accel_type,
                hardware_accel_device,
                progress_callback=update_progress,
            )

            if success:
                # Get output file size
                output_file = Path(output_path)
                output_size = output_file.stat().st_size if output_file.exists() else 0

                # Handle file replacement or keep both
                if output_action == "replace":
                    # The encode takes the original's name with the extension of the
                    # container it was written in, so an MP4 encoded to MKV ends as .mkv.
                    keepAsideIfPlayingSync(input_path)
                    Path(input_path).unlink(missing_ok=True)
                    final_path = str(Path(input_path).with_suffix(output_file.suffix))
                    output_file.rename(final_path)
                else:
                    # Keep both files
                    final_path = output_path

                from app.services.jellyfin import queueLibraryUpdate, UPDATE_MODIFIED

                queueLibraryUpdate([final_path], UPDATE_MODIFIED)

                # Update job to completed
                await conn.execute(
                    """
                    UPDATE transcoding_jobs
                    SET status = 'completed',
                        completed_at = NOW(),
                        file_size_output = $2,
                        progress = 100,
                        output_path = $3,
                        updated_at = NOW()
                    WHERE id = $1
                    """,
                    job_id,
                    output_size,
                    final_path,
                )

                if job["media_id"] and job["media_type"]:
                    await repointLibraryFile(
                        conn,
                        job["media_type"],
                        job["media_id"],
                        input_path,
                        final_path,
                        output_size,
                        replaced=output_action == "replace",
                    )

                # Send completion notification via WebTransport
                try:
                    await webtransport_manager.send_transcoding_complete(
                        user_id,
                        job_id,
                        job["media_title"] or Path(input_path).name,
                        True,
                    )
                except Exception as e:
                    print(f"Error sending completion notification: {e}")

            else:
                raise Exception("FFmpeg transcoding failed")

        except Exception as e:
            error_message = str(e)
            print(f"Transcoding job {job_id} failed: {error_message}")

            # Update job to failed
            await conn.execute(
                """
                UPDATE transcoding_jobs
                SET status = 'failed', error_message = $2, updated_at = NOW()
                WHERE id = $1
                """,
                job_id,
                error_message,
            )

            # Send failure notification via WebTransport
            try:
                await webtransport_manager.send_transcoding_complete(
                    user_id,
                    job_id,
                    job.get("media_title") or Path(input_path).name,
                    False,
                    error_message,
                )
            except Exception as wt_error:
                print(f"Error sending failure notification: {wt_error}")

            raise

        finally:
            await release_db_connection(conn)

    # Runs on the loop shared by every Celery task. The connection pool is bound to that
    # loop, so a task that opened its own loop could not use a pooled connection.
    return runAsync(run_transcoding())


@celery_app.task
def check_and_apply_transcoding_rules(
    media_id: int, media_type: str, file_path: str, trigger_type: str = "on_download"
):
    """
    Evaluate the transcoding rules for one file and queue an encode for the first match.

    trigger_type selects which rules apply: on_download for a file that arrived from the
    download client, on_import for one adopted from disk by a library import, and
    scheduled for the periodic sweep over files already in the library.
    """

    async def check_rules():
        conn = await get_db_connection()

        try:
            # Get active rules for this media type and the event that fired the check
            rules = await conn.fetch(
                """
                SELECT * FROM transcoding_rules
                WHERE enabled = true
                  AND trigger_type = $2
                  AND $1 = ANY(media_types)
                ORDER BY priority DESC
                """,
                media_type,
                trigger_type,
            )

            if not rules:
                return

            # Get file info
            try:
                media_info = await ffmpeg_service.get_media_info(file_path)
            except Exception as e:
                print(f"Error getting media info for {file_path}: {e}")
                return

            file_size = Path(file_path).stat().st_size
            format_info = media_info.get("format", {})
            video_stream = next(
                (s for s in media_info.get("streams", []) if s.get("codec_type") == "video"),
                None,
            )

            # Check each rule
            for rule in rules:
                conditions = jsonValue(rule["conditions"]) or {}

                # Evaluate conditions
                matches = True

                if "file_size_gt" in conditions:
                    if file_size <= conditions["file_size_gt"]:
                        matches = False

                if "file_size_lt" in conditions:
                    if file_size >= conditions["file_size_lt"]:
                        matches = False

                if "codec" in conditions and video_stream:
                    if video_stream.get("codec_name") != conditions["codec"]:
                        matches = False

                if "resolution_gt" in conditions and video_stream:
                    height = video_stream.get("height", 0)
                    if height <= conditions["resolution_gt"]:
                        matches = False

                if matches:
                    try:
                        job = await transcoding.createJob(
                            conn,
                            inputPath=file_path,
                            profileId=rule["profile_id"],
                            mediaId=media_id,
                            mediaType=media_type,
                            outputAction=rule["output_action"],
                            useMediaProfileNaming=rule["use_media_profile_naming"],
                        )
                    except LookupError:
                        continue
                    except transcoding.JobExistsError as error:
                        print(
                            f"Transcoding job {error.jobId} already covers {file_path}, skipping rule '{rule['name']}'"
                        )
                        break
                    print(f"Created automatic transcoding job {job['id']} for {file_path} using rule '{rule['name']}'")
                    # Only the first matching rule applies.
                    break

        except Exception as e:
            print(f"Error checking transcoding rules: {e}")

        finally:
            await release_db_connection(conn)

    return runAsync(check_rules())


# Files examined per scheduled sweep. A large library is worked through across successive
# runs rather than queueing an encode for every file at once.
SCAN_BATCH_LIMIT = 200


@celery_app.task(name="app.tasks.transcoding.scan_library_for_transcoding")
def scan_library_for_transcoding():
    """
    Apply rules whose trigger is 'scheduled' to files already in the library.

    on_download and on_import only ever see files as they arrive, so this is what
    reaches a back catalogue that predates the rule.
    """
    return runAsync(async_scan_library_for_transcoding())


async def async_scan_library_for_transcoding():
    taskName = "transcoding_scan"
    startTime = time.time()
    status = "success"
    queued = 0

    try:
        pool = await get_pool()
        async with pool.acquire() as conn:
            typeRows = await conn.fetch("""
                SELECT DISTINCT unnest(media_types) AS media_type
                FROM transcoding_rules
                WHERE enabled = true AND trigger_type = 'scheduled'
                """)
            mediaTypes = [row["media_type"] for row in typeRows]
            if not mediaTypes:
                return {"status": "skipped", "reason": "No scheduled transcoding rules", "queued": 0}

            # Files already carrying a job are excluded here rather than left for the rule
            # check to reject, so each sweep advances through the library instead of
            # re-dispatching the same files every cycle.
            rows = await conn.fetch(
                """
                SELECT mf.media_type, mf.media_id, mf.file_path
                FROM media_files mf
                LEFT JOIN transcoding_jobs tj
                       ON tj.input_path = mf.file_path
                      AND tj.status = ANY($3::text[])
                WHERE mf.media_type = ANY($1)
                  AND tj.id IS NULL
                ORDER BY mf.id
                LIMIT $2
                """,
                mediaTypes,
                SCAN_BATCH_LIMIT,
                list(transcoding.ACTIVE_JOB_STATUSES),
            )

        for row in rows:
            check_and_apply_transcoding_rules.delay(row["media_id"], row["media_type"], row["file_path"], "scheduled")
            queued += 1

        print(f"Transcoding sweep queued {queued} rule checks")
        return {"status": "success", "queued": queued}

    except Exception as e:
        status = "failed"
        print(f"Transcoding sweep error: {e}")
        return {"status": "error", "message": str(e), "queued": queued}

    finally:
        await recordTaskRun(taskName, status, startTime)
