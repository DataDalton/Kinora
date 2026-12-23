import time
from app.services import media_types, notifications
from app.tasks.celery_app import celery_app, runAsync
from app.tasks.jobs import recordTaskRun
from app.db import get_pool
from app.services import download_episodes, hash_blocklist, release_titles, repacks, seeding_rules, storage_notices
from app.services.automation.search_engine import search_engine, _resolve_download_folder
from app.services.media_profile import MediaProfile, media_profile_service
from app.services import music_quality
from app.services.release_matching import TitleIndex, normalize, titleMatches
from app.services.media_status import ACTIVE_DOWNLOAD_SQL, DOWNLOAD_RESTART_SQL
from app.services.download_clients.qbittorrent import get_qbittorrent_client
from app.services.torrent_validator import validate_and_resume_torrent, validationFailed
from app.core.webtransport import webtransport_manager
from app.services.notifications import create_notification, SEVERITY_INFO
from app.core.clock import utcNowIso

# How long a release that was removed or failed is left alone before a feed may add it again.
RELEASE_RETRY = "8 hours"
# AniList's words for an anime that gets no more episodes.
ENDED_ANIME = ("FINISHED", "CANCELLED")


@celery_app.task(name="app.tasks.rss_monitor.monitor_rss_feeds")
def monitor_rss_feeds():
    """
    Monitor new-upload feeds from all enabled indexers.
    Checks for new releases and auto-downloads matches for wanted media across
    movies, shows, anime, and music.
    """
    return runAsync(async_monitor_rss_feeds())


async def _add_release_for_media(
    conn,
    release,
    media_type: str,
    media_id: int,
    profile,
    extra_tags,
    download_mode: str = "auto",
    matchedEpisode=None,
):
    """
    Shared download path for a matched release: resolve the source, add it paused
    to qBittorrent with the paired root folder, record download history, and start
    validation. download_mode is upgrade for a release that replaces a library file, so the
    import applies the profile's replace policy. matchedEpisode is the season and episode the
    release was matched to. Returns the torrent hash or None.
    """
    # A release that arrived from a mesh member polling a feed is found on the site the member
    # named first, so it is judged by this instance's own listing like any feed release.
    if _meshSite(release):
        confirmed = await _confirmMeshArrival(release)
        if confirmed is None:
            print(f"RSS: skipping {release.title}. It could not be found on the site the mesh member named")
            return None
        release = confirmed

    # The profile's safety template gates RSS downloads exactly as it gates searches.
    from app.services import release_trust

    allowed, reason = release_trust.isAllowed(
        release, getattr(profile, "safety_template", release_trust.FALLBACK_TEMPLATE)
    )
    if not allowed:
        print(f"RSS: skipping {release.title}. {reason}")
        return None

    # Resolve the magnet on demand (deferred during the feed scan for speed).
    await search_engine.resolve_download_source(release)
    if not (release.magnet or release.torrent_url):
        return None

    # A release that failed for this item before is never added again.
    if await hash_blocklist.isTitleBlocked(conn, release.title, media_type, media_id):
        return None
    infoHash = release.info_hash or hash_blocklist.infoHashFromSource(release.magnet)
    if await hash_blocklist.isHashBlocked(conn, infoHash, media_type, media_id):
        print(f"RSS: skipping blocklisted torrent {release.title}")
        return None

    if await _downloadedLately(conn, media_type, media_id, release.title, infoHash):
        return None

    # A torrent mesh members reported as malware is never added automatically once Kinora's
    # own check of its file list confirmed the report. An unchecked report only warns, and
    # validation still checks the torrent before it downloads.
    from app.services.mesh import reports

    if await reports.isMalwareConfirmed(conn, hash_blocklist.normalizeHash(infoHash)):
        print(f"RSS: skipping {release.title}. Mesh members reported it as malware and Kinora's check confirmed it")
        return None

    client = await get_qbittorrent_client()
    if not client:
        return None

    # Paired root folder: hardlink download path plus organize target.
    folder = await _resolve_download_folder(conn, media_type, media_id)
    if not await seeding_rules.folderHasRoom(conn, folder, release.size):
        print(f"RSS: skipping {release.title}. The download folder would drop below the minimum free space")
        await storage_notices.noteNoRoom(conn, folder, release.size, release.title)
        return None
    save_path = folder["download_path"] if folder else None
    root_folder_id = folder["id"] if folder else None

    torrent_hash = await client.add_torrent(
        torrent=release.magnet or release.torrent_url,
        save_path=save_path,
        category=media_types.categoryOf(media_type),
        tags=["kinora", "validating"] + list(extra_tags),
        paused=True,
    )

    # Record in download history before validation so the row exists for it.
    await conn.execute(
        f"""
        INSERT INTO download_history (
            media_id, media_type, torrent_hash, torrent_title,
            indexer, quality, size, magnet_link, torrent_url, info_hash,
            status, root_folder_id, download_client, download_mode, was_upgrade
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
        ON CONFLICT (torrent_hash) DO UPDATE SET
            {DOWNLOAD_RESTART_SQL},
            media_id = EXCLUDED.media_id,
            media_type = EXCLUDED.media_type,
            torrent_title = EXCLUDED.torrent_title,
            indexer = EXCLUDED.indexer,
            download_mode = EXCLUDED.download_mode,
            was_upgrade = EXCLUDED.was_upgrade,
            magnet_link = COALESCE(EXCLUDED.magnet_link, download_history.magnet_link),
            torrent_url = COALESCE(EXCLUDED.torrent_url, download_history.torrent_url),
            info_hash = COALESCE(EXCLUDED.info_hash, download_history.info_hash),
            root_folder_id = COALESCE(EXCLUDED.root_folder_id, download_history.root_folder_id),
            updated_at = NOW()
        """,
        media_id,
        media_type,
        torrent_hash,
        release.title,
        release.indexer or "unknown",
        release.quality,
        release.size,
        release.magnet,
        release.torrent_url,
        release.info_hash or torrent_hash,
        "downloading",
        root_folder_id,
        "qbittorrent",
        download_mode,
        download_mode == "upgrade",
    )
    matchedRow = await repacks.episodeFile(conn, media_type, media_id, *matchedEpisode) if matchedEpisode else None
    await download_episodes.recordCoveredEpisodes(
        conn,
        torrent_hash,
        media_type,
        media_id,
        release.title,
        matchedId=matchedRow["id"] if matchedRow else None,
    )

    report = await validate_and_resume_torrent(
        torrent_hash=torrent_hash,
        client=client,
        profile=profile,
        media_type=media_type,
    )
    # A failed validation already released the item, so the caller must not mark it downloading.
    if validationFailed(report):
        return None

    return torrent_hash


async def _downloadedLately(conn, mediaType: str, mediaId: int, title: str, infoHash) -> bool:
    """
    Whether the item already took this release, by its title or torrent, and it is downloading,
    was imported, or ended within RELEASE_RETRY. A feed lists a release for hours, so one that was
    removed or failed through no fault of its own would otherwise be added again every cycle.
    """
    return bool(
        await conn.fetchval(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM download_history
                WHERE media_type = $1 AND media_id = $2
                  AND (lower(torrent_title) = lower($3) OR lower(torrent_hash) = $4 OR lower(info_hash) = $4)
                  AND (status IN {ACTIVE_DOWNLOAD_SQL} OR status = 'completed'
                       OR updated_at > NOW() - INTERVAL '{RELEASE_RETRY}')
            )
            """,
            mediaType,
            mediaId,
            title,
            hash_blocklist.normalizeHash(infoHash),
        )
    )


def _meshSite(release) -> str | None:
    """The site a mesh member named for a release known only from the mesh, None for any other release."""
    raw = release.raw_data if isinstance(release.raw_data, dict) else {}
    mesh = raw.get("mesh") if release.indexer == "Mesh" else None
    return mesh.get("site") if isinstance(mesh, dict) else None


async def _confirmMeshArrival(release):
    """
    Search the built-in site a member named for the release's title and return this
    instance's own listing of the same torrent, indexed as its own, or None when the site
    does not list it.
    """
    from app.services import release_index, release_trust
    from app.services.mesh.records import SEARCH_SITES

    site = _meshSite(release)
    indexer = search_engine._indexer_by_name(site) if site in SEARCH_SITES else None
    wanted = hash_blocklist.normalizeHash(release.info_hash)
    if indexer is None or not wanted:
        return None
    try:
        results = await indexer.search(release.title, release.category, 50)
    except Exception as e:
        print(f"RSS: could not search {site} for {release.title}: {e}")
        return None
    title = normalize(release.title)
    byHash = [r for r in results if hash_blocklist.normalizeHash(r.info_hash) == wanted]
    # Sites that resolve the magnet on demand list no hash, so a same-titled listing is resolved and compared.
    if not byHash:
        for candidate in [r for r in results if not r.info_hash and normalize(r.title) == title][:2]:
            await search_engine.resolve_download_source(candidate)
            found = hash_blocklist.infoHashFromSource(candidate.magnet) if candidate.magnet else None
            if hash_blocklist.normalizeHash(found) == wanted:
                candidate.info_hash = wanted
                byHash = [candidate]
                break
    if not byHash:
        return None
    annotated = await release_trust.annotate(byHash[:1])
    await release_index.upsertReleases(annotated)
    return annotated[0]


async def _rssSplitPlan():
    """Which built-in feeds to poll this run, or None when the mesh split could not be read, so every feed is polled."""
    try:
        from app.services.mesh import work

        pool = await get_pool()
        async with pool.acquire() as conn:
            return await work.rssPlan(conn)
    except Exception as e:
        print(f"RSS: could not read the mesh RSS split, polling every feed: {e}")
        return None


async def _noteRssRun(counts, skipped):
    """Record the run for the mesh RSS split. Returns when the previous run happened."""
    try:
        from app.services.mesh import work

        pool = await get_pool()
        async with pool.acquire() as conn:
            previous = await conn.fetchval("SELECT rss_ran_at FROM mesh_settings WHERE id = 1")
            await work.noteRssRun(conn, counts, skipped)
            return previous
    except Exception as e:
        print(f"RSS: could not record the run for the mesh RSS split: {e}")
        return None


async def async_monitor_rss_feeds():
    """
    Async implementation of new-upload monitoring.
    """
    taskName = "rss_monitor"
    startTime = time.time()
    status = "success"

    try:
        # Built-in feeds a mesh member polls this time are skipped, and the releases members
        # found in them since the last run join this run's releases.
        plan = await _rssSplitPlan()
        skipped = dict(plan.skipped) if plan else {}
        if plan and (plan.skipped or plan.fallback):
            print(
                f"RSS: {len(plan.skipped)} feed(s) left to mesh members, "
                f"{len(plan.fallback)} polled here because their member fell behind"
            )

        # Get recent releases from all indexer feeds (also persisted into the
        # local release index inside the engine).
        feedCounts = {}
        releases = await search_engine.get_rss_updates(skip_feeds=set(skipped), feed_counts=feedCounts)
        previousRun = await _noteRssRun(feedCounts, skipped)
        if skipped:
            from app.services import release_index
            from app.services.mesh import work

            arrivals = await release_index.meshArrivals(work.skippedSites(plan), previousRun)
            known = {release_index.dedupeKey(r) for r in releases}
            releases = releases + [r for r in arrivals if release_index.dedupeKey(r) not in known]

        if not releases:
            return {"status": "success", "releases_found": 0, "downloaded": 0}

        # Trust categories for the safety template check before each download.
        from app.services import release_trust

        releases = await release_trust.annotate(releases)

        downloaded_count = 0
        pool = await get_pool()

        # Single statements on the pool, so no connection is held while releases are added to the download client.
        conn = pool
        monitoredMovies = await conn.fetch(f"""
            SELECT m.* FROM movies m
            INNER JOIN media_profiles mp ON m.media_profile_id = mp.id
            WHERE m.monitored = TRUE AND m.has_file = FALSE
              AND NOT EXISTS (
                  SELECT 1 FROM download_history dh
                  WHERE dh.media_type = 'movie' AND dh.media_id = m.id AND dh.status IN {ACTIVE_DOWNLOAD_SQL}
              )
            """)

        # Owned movies whose profile replaces files with their REPACK or PROPER.
        ownedMovies = await conn.fetch(f"""
            SELECT m.* FROM movies m
            INNER JOIN media_profiles mp ON m.media_profile_id = mp.id
            WHERE m.monitored = TRUE AND m.has_file = TRUE AND mp.repack_policy = 'download'
              AND m.status NOT IN {ACTIVE_DOWNLOAD_SQL}
            """)

        monitoredShows = await conn.fetch("""
            SELECT s.* FROM shows s
            INNER JOIN media_profiles mp ON s.media_profile_id = mp.id
            WHERE s.monitored = TRUE
            """)

        monitoredAnime = await conn.fetch("""
            SELECT a.* FROM anime a
            INNER JOIN media_profiles mp ON a.media_profile_id = mp.id
            WHERE a.monitored = TRUE
            """)

        wantedAlbums = await conn.fetch("""
            SELECT al.* FROM albums al
            INNER JOIN media_profiles mp ON al.media_profile_id = mp.id
            WHERE al.monitored = TRUE AND al.status = 'wanted' AND NOT al.has_file
            """)

        # Batch-load the referenced profiles once, then look them up per item.
        profileIds = list(
            {m["media_profile_id"] for m in monitoredMovies}
            | {m["media_profile_id"] for m in ownedMovies}
            | {s["media_profile_id"] for s in monitoredShows}
            | {a["media_profile_id"] for a in monitoredAnime}
            | {al["media_profile_id"] for al in wantedAlbums}
        )
        profiles = {}
        if profileIds:
            profileRows = await conn.fetch("SELECT * FROM media_profiles WHERE id = ANY($1)", profileIds)
            profiles = {r["id"]: MediaProfile.from_row(dict(r)) for r in profileRows}

        # Items already matched this cycle, so one run never downloads the same
        # item twice from two feed entries. Shows and anime are tracked per episode as
        # (series id, season, episode), since one cycle may download several episodes.
        downloadedIds = {"movie": set(), "show": set(), "anime": set(), "album": set()}

        titles = {
            "movies": TitleIndex(monitoredMovies),
            "owned": TitleIndex(ownedMovies),
            "shows": TitleIndex(
                await release_titles.ensureTitlesOfAll(conn, "show", monitoredShows), release_titles.knownTitles
            ),
            "anime": TitleIndex(
                await release_titles.ensureTitlesOfAll(conn, "anime", monitoredAnime), release_titles.knownTitles
            ),
            "albums": TitleIndex(wantedAlbums),
        }

        for release in releases:
            matched = False

            for movieRow in titles["movies"].matches(release.title):
                if movieRow["id"] in downloadedIds["movie"]:
                    continue
                movieDict = dict(movieRow)
                profile = profiles.get(movieDict["media_profile_id"])
                if await check_and_download_movie(conn, release, movieDict, profile):
                    downloaded_count += 1
                    downloadedIds["movie"].add(movieRow["id"])
                    matched = True
                    break
            if matched:
                continue

            for movieRow in titles["owned"].matches(release.title):
                if movieRow["id"] in downloadedIds["movie"]:
                    continue
                movieDict = dict(movieRow)
                profile = profiles.get(movieDict["media_profile_id"])
                if await check_and_download_movie_repack(conn, release, movieDict, profile):
                    downloaded_count += 1
                    downloadedIds["movie"].add(movieRow["id"])
                    matched = True
                    break
            if matched:
                continue

            for showRow in titles["shows"].matches(release.title):
                showDict = dict(showRow)
                profile = profiles.get(showDict["media_profile_id"])
                if await check_and_download_show(conn, release, showDict, profile, downloadedIds["show"]):
                    downloaded_count += 1
                    matched = True
                    break
            if matched:
                continue

            for animeRow in titles["anime"].matches(release.title):
                animeDict = dict(animeRow)
                profile = profiles.get(animeDict["media_profile_id"])
                if await check_and_download_anime(conn, release, animeDict, profile, downloadedIds["anime"]):
                    downloaded_count += 1
                    matched = True
                    break
            if matched:
                continue

            for albumRow in titles["albums"].matches(release.title):
                if albumRow["id"] in downloadedIds["album"]:
                    continue
                albumDict = dict(albumRow)
                profile = profiles.get(albumDict["media_profile_id"])
                if await check_and_download_album(conn, release, albumDict, profile):
                    downloaded_count += 1
                    downloadedIds["album"].add(albumRow["id"])
                    break

        # Notify active users of RSS update
        await webtransport_manager.send_rss_update(None, downloaded_count)

        return {
            "status": "success",
            "releases_found": len(releases),
            "downloaded": downloaded_count,
            "timestamp": utcNowIso(),
        }

    except Exception as e:
        status = "failed"
        print(f"RSS monitoring error: {e}")
        return {"status": "error", "message": str(e)}

    finally:
        await recordTaskRun(taskName, status, startTime)


def _profileUsesIndexer(profile, mediaType: str, release) -> bool:
    """
    Check that the profile's indexer list for a media type includes the indexer a feed
    release came from. An empty list means the profile uses every indexer.
    """
    selected = profile.get_indexers_for_type(mediaType)
    return not selected or release.indexer in selected or _meshSite(release) in selected


def _movieMatches(release, movie, profile) -> bool:
    """True when a release names the movie and comes from an indexer the profile uses."""
    if not _profileUsesIndexer(profile, "movie", release):
        return False

    if not titleMatches(release.title, movie["title"]):
        return False

    # Check year if available
    if movie["release_date"]:
        year = movie["release_date"].year
        if str(year) not in release.title:
            return False

    # The same item check the search uses, so RSS and search accept the same releases.
    from app.services import release_matching

    target = release_matching.MatchTarget(
        kind="movie",
        titles=[t for t in (movie["title"], movie.get("original_title")) if t],
        year=movie["release_date"].year if movie["release_date"] else None,
    )
    return release_matching.releaseMatches(release.title, target)


async def check_and_download_movie_repack(conn, release, movie, profile):
    """
    Download a REPACK or PROPER of an owned movie's file, from the same group at the same
    resolution, when the movie's profile replaces files with their fixed versions.
    """
    if not profile or not repacks.replacesWithRepacks(profile) or not _movieMatches(release, movie, profile):
        return False
    current = await repacks.currentReleaseTitle(conn, "movie", movie["id"])
    if not repacks.isRepackOf(current, release.title):
        return False
    if media_profile_service.score_release(release, profile, media_type="movie") < 0:
        return False

    try:
        torrent_hash = await _add_release_for_media(
            conn,
            release,
            "movie",
            movie["id"],
            profile,
            extra_tags=[f"movie-{movie['id']}"],
            download_mode="upgrade",
        )
        if not torrent_hash:
            return False

        await conn.execute("UPDATE movies SET status = 'downloading', updated_at = NOW() WHERE id = $1", movie["id"])

        await create_notification(
            type=notifications.NEW_DOWNLOAD,
            title=f"Downloading a fixed version of {movie['title']}",
            message=release.title,
            severity=SEVERITY_INFO,
            data={"media_type": "movie", "media_id": movie["id"], "poster": movie.get("poster_path")},
        )
        return True
    except Exception as e:
        print(f"Error downloading movie repack: {e}")
    return False


# An episode number past this is counted from the start of the series even beside a season, as in S21E1000.
LONGEST_SEASON = 100


async def _releaseEpisode(conn, release, mediaType: str, item):
    """
    The season and episode of a series a feed release holds, or None when it is of another
    series, or does not say which one episode it is. A daily show's release is placed by its air
    date. An anime episode counted from the start of the series has no season.
    """
    from app.services import release_matching

    episodes = await download_episodes.seriesEpisodes(conn, mediaType, item["id"])
    started = item.get(media_types.BY_KEY[mediaType].dateColumn)
    target = release_matching.MatchTarget(
        kind=mediaType,
        titles=release_titles.knownTitles(item),
        year=getattr(started, "year", started),
        episodes=episodes,
        animeFormat=item.get("format") if mediaType == "anime" else None,
    )
    if not release_matching.seriesTitleMatches(release.title, target):
        return None
    numbers = release_matching.readEpisode(release.title, target)
    if numbers.airDate is not None:
        aired = release_matching.episodesOn(episodes, numbers.airDate)
        return (aired[0]["season"], aired[0]["episode"]) if len(aired) == 1 else None
    if numbers.episode is None:
        return (None, 1) if release_matching.isOneEpisodeAnime(target) else None
    if mediaType == "show":
        # A show's episode number without a season is only certain when the show has one season.
        season = numbers.season if numbers.season is not None else 1
        return (season, numbers.episode) if season and numbers.episode else None
    if not numbers.episode:
        return None
    # A number past the end of an ended anime belongs to a later season, which is another anime.
    if episodes and str(item.get("metadata_status") or "").upper() in ENDED_ANIME:
        if numbers.episode > max(max(e["episode"] or 0, e["absolute"] or 0) for e in episodes):
            return None
    # AniList lists each season as an anime of its own, so another season is another anime.
    known = {e["season"] for e in episodes} or {1}
    if numbers.season is not None and numbers.season not in known:
        return (None, numbers.episode) if numbers.episode > LONGEST_SEASON else None
    return numbers.season, numbers.episode


async def _episodeDownloadMode(conn, release, mediaType: str, seriesId: int, profile, season, episode):
    """
    How an episode release is downloaded: auto for an episode without a file, upgrade for a
    REPACK or PROPER of the file it has when the profile replaces files with them, or None
    when the episode is unmonitored, already has a file the release does not fix, or an active
    download already covers it. An episode the library has no row for yet counts as wanted.
    """
    row = await repacks.episodeFile(conn, mediaType, seriesId, season, episode)
    if row is not None and not row["monitored"]:
        return None
    if row is not None and await _episodeDownloadActive(conn, mediaType, seriesId, row["id"]):
        return None
    if row is None or not row["has_file"]:
        return "auto"
    if not repacks.replacesWithRepacks(profile):
        return None
    current = await repacks.currentReleaseTitle(conn, mediaType, seriesId, row["id"])
    return "upgrade" if repacks.isRepackOf(current, release.title) else None


async def _episodeDownloadActive(conn, mediaType: str, seriesId: int, episodeId: int) -> bool:
    """Whether an active download of the series covers the episode, read from download_history.episode_ids."""
    return bool(
        await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM download_history WHERE media_type = $1 AND media_id = $2 "
            f"AND status IN {ACTIVE_DOWNLOAD_SQL} AND $3 = ANY(episode_ids))",
            mediaType,
            seriesId,
            episodeId,
        )
    )


async def check_and_download_movie(conn, release, movie, profile):
    """
    Check if a release matches a wanted movie and download it.
    profile is the resolved MediaProfile for the movie's media_profile_id.
    """
    if not profile:
        return False

    if not _movieMatches(release, movie, profile):
        return False

    # Score the release with movie-specific settings
    score = media_profile_service.score_release(release, profile, media_type="movie")

    if score < 0:
        return False  # Release doesn't meet requirements

    try:
        torrent_hash = await _add_release_for_media(
            conn,
            release,
            "movie",
            movie["id"],
            profile,
            extra_tags=[f"movie-{movie['id']}"],
        )
        if not torrent_hash:
            return False

        await conn.execute("UPDATE movies SET status = 'downloading', updated_at = NOW() WHERE id = $1", movie["id"])

        await create_notification(
            type=notifications.NEW_DOWNLOAD,
            title=f"Downloading {movie['title']}",
            message=release.title,
            severity=SEVERITY_INFO,
            data={"media_type": "movie", "media_id": movie["id"], "poster": movie.get("poster_path")},
        )

        return True

    except Exception as e:
        print(f"Error downloading movie release: {e}")

    return False


async def check_and_download_show(conn, release, show, profile, cycleEpisodes=None):
    """
    Check if a release matches a wanted show episode and download it.
    profile is the resolved MediaProfile for the show's media_profile_id. cycleEpisodes holds
    the (show id, season, episode) keys downloaded earlier in this RSS cycle, which are
    skipped, and gets the key of a new download.
    """
    if not profile:
        return False

    if not _profileUsesIndexer(profile, "show", release):
        return False

    matched = await _releaseEpisode(conn, release, "show", show)
    if matched is None:
        return False
    matchedSeason, matchedEpisode = matched
    episodeKey = (show["id"], matchedSeason, matchedEpisode)
    if cycleEpisodes is not None and episodeKey in cycleEpisodes:
        return False

    downloadMode = await _episodeDownloadMode(
        conn, release, "show", show["id"], profile, matchedSeason, matchedEpisode
    )
    if downloadMode is None:
        return False

    # Score the release with show-specific settings
    score = media_profile_service.score_release(release, profile, media_type="show")

    if score < 0:
        return False

    try:
        torrentHash = await _add_release_for_media(
            conn,
            release,
            "show",
            show["id"],
            profile,
            extra_tags=[f"show-{show['id']}", f"s{matchedSeason:02d}e{matchedEpisode:02d}"],
            download_mode=downloadMode,
            matchedEpisode=matched,
        )
        if not torrentHash:
            return False

        await conn.execute(
            "UPDATE shows SET status = 'downloading', updated_at = NOW() WHERE id = $1",
            show["id"],
        )
        if cycleEpisodes is not None:
            cycleEpisodes.add(episodeKey)

        await create_notification(
            type=notifications.NEW_DOWNLOAD,
            title=f"Downloading {show['title']} S{matchedSeason:02d}E{matchedEpisode:02d}",
            message=release.title,
            severity=SEVERITY_INFO,
            data={"media_type": "show", "media_id": show["id"], "poster": show.get("poster_path")},
        )

        return True

    except Exception as e:
        print(f"Error downloading show release: {e}")
        return False


async def check_and_download_anime(conn, release, anime, profile, cycleEpisodes=None):
    """
    Check if a release matches a monitored anime episode and download it.
    profile is the resolved MediaProfile for the anime's media_profile_id. cycleEpisodes holds
    the (anime id, season, episode) keys downloaded earlier in this RSS cycle, which are
    skipped, and gets the key of a new download.
    """
    if not profile:
        return False

    if not _profileUsesIndexer(profile, "anime", release):
        return False

    matched = await _releaseEpisode(conn, release, "anime", anime)
    if matched is None:
        return False
    matchedSeason, matchedEpisode = matched
    episodeKey = (anime["id"], matchedSeason, matchedEpisode)
    if cycleEpisodes is not None and episodeKey in cycleEpisodes:
        return False

    downloadMode = await _episodeDownloadMode(
        conn, release, "anime", anime["id"], profile, matchedSeason, matchedEpisode
    )
    if downloadMode is None:
        return False

    # Score with anime-specific settings, including the subtitle/audio raw data
    # Nyaa parsing provides.
    score = media_profile_service.score_release(release, profile, media_type="anime")

    if score < 0:
        return False

    try:
        torrentHash = await _add_release_for_media(
            conn,
            release,
            "anime",
            anime["id"],
            profile,
            extra_tags=[f"anime-{anime['id']}", f"e{matchedEpisode:03d}"],
            download_mode=downloadMode,
            matchedEpisode=matched,
        )
        if not torrentHash:
            return False

        await conn.execute(
            "UPDATE anime SET status = 'downloading', updated_at = NOW() WHERE id = $1",
            anime["id"],
        )
        if cycleEpisodes is not None:
            cycleEpisodes.add(episodeKey)

        await create_notification(
            type=notifications.NEW_DOWNLOAD,
            title=f"Downloading {anime['title']} episode {matchedEpisode}",
            message=release.title,
            severity=SEVERITY_INFO,
            data={"media_type": "anime", "media_id": anime["id"], "poster": anime.get("poster_path")},
        )

        return True

    except Exception as e:
        print(f"Error downloading anime release: {e}")
        return False


async def check_and_download_album(conn, release, album, profile):
    """
    Check if a release matches a wanted album and download it.
    Requires both the artist name and album title in the release title, and the
    release's parsed quality tier to be allowed by the profile.
    """
    if not profile:
        return False

    if not _profileUsesIndexer(profile, "music", release):
        return False

    artistName = album.get("artist_name") or ""
    if not titleMatches(release.title, album["title"]):
        return False
    if artistName and not titleMatches(release.title, artistName):
        return False

    # Tier gate: an identifiable tier must be allowed by the profile. Unknown tiers
    # pass so a mislabeled release is not dropped, mirroring the search engine.
    allowed = getattr(profile, "music_quality_tiers", None) or music_quality.DEFAULT_TIERS
    tier = getattr(release, "quality_tier", None) or music_quality.tier_from_release(release)
    if tier is not None and tier not in allowed:
        return False

    try:
        torrentHash = await _add_release_for_media(
            conn,
            release,
            "album",
            album["id"],
            profile,
            extra_tags=["music", f"album-{album['id']}"],
        )
        if not torrentHash:
            return False

        await conn.execute(
            "UPDATE albums SET status = 'downloading', updated_at = NOW() WHERE id = $1",
            album["id"],
        )

        await create_notification(
            type=notifications.NEW_DOWNLOAD,
            title=f"Downloading {album['title']}" + (f" by {artistName}" if artistName else ""),
            message=release.title,
            severity=SEVERITY_INFO,
            data={
                "media_type": "album",
                "media_id": album["id"],
                "poster": album.get("cover_medium") or album.get("cover"),
            },
        )

        return True

    except Exception as e:
        print(f"Error downloading album release: {e}")
        return False
