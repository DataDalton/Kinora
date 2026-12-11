"""Extras detection. Folder names and Plex suffixes map to kinds, titles are read from file names, and
extras never count as movie versions, episode versions, episodes to rename or the main video of an import."""

import os

import pytest

from app.services import extras_detection as extras
from app.services import media_files, rename_plan, torrent_contents
from app.services.library_scanner import LibraryScanner
from app.tasks.download_monitor import _mainMovieVideo, _splitEpisodeVideos
from tests import rebelsLayout


@pytest.mark.parametrize(
    "folder, kind",
    [
        ("Featurettes", "featurette"),
        ("featurette", "featurette"),
        ("Behind The Scenes", "behindTheScenes"),
        ("behind the scenes", "behindTheScenes"),
        ("Deleted Scenes", "deletedScene"),
        ("Interviews", "interview"),
        ("Scenes", "scene"),
        ("Shorts", "short"),
        ("Trailers", "trailer"),
        ("Other", "other"),
        ("Extras", "other"),
        ("Bonus", "other"),
        ("Special Features", "other"),
        ("Season 01", None),
        ("Making Of", None),
    ],
)
def test_folder_names_map_to_kinds(folder, kind):
    assert extras.folderKind(folder) == kind


@pytest.mark.parametrize(
    "name, kind",
    [
        ("Inception (2010)-trailer.mkv", "trailer"),
        ("Inception (2010)-Trailer.mp4", "trailer"),
        ("Dinner-behindthescenes.mkv", "behindTheScenes"),
        ("Alternate ending-deleted.mkv", "deletedScene"),
        ("Look-featurette.mkv", "featurette"),
        ("Director-interview.mkv", "interview"),
        ("Car chase-scene.mkv", "scene"),
        ("Pixar-short.mkv", "short"),
        ("Gag reel-other.mkv", "other"),
        ("Inception (2010).mkv", None),
        ("Inception (2010) - Extended.mkv", None),
        ("Trailer Park Boys S01E01.mkv", None),
    ],
)
def test_plex_suffixes_map_to_kinds(name, kind):
    assert extras.suffixKind(name) == kind


def test_the_nearest_extras_folder_wins_and_samples_are_never_extras():
    assert extras.kindOf(["Extras", "Interviews"], "Cast.mkv") == "interview"
    assert extras.kindOf(["Season 01"], "Show S01E01-deleted.mkv") == "deletedScene"
    assert extras.kindOf(["Behind The Scenes"], "S01E01 making of.mkv") == "behindTheScenes"
    assert extras.kindOf(["Featurettes"], "movie-sample.mkv") is None
    assert extras.kindOf(["Featurettes", "Sample"], "clip.mkv") is None
    assert extras.kindOf([], "Movie.2020.1080p.mkv") is None


@pytest.mark.parametrize(
    "name, title, order",
    [
        ("02 - Making.of.Inception.1080p.BluRay.x264-GRP.mkv", "Making of Inception", 2),
        ("Inception (2010)-trailer.mkv", "Inception (2010)", None),
        ("[Group] Opening Credits [1080p].mkv", "Opening Credits", None),
        ("The_Dream_Team_WEB-DL.mp4", "The Dream Team", None),
        ("1. Cast Interviews.mkv", "Cast Interviews", 1),
        ("-trailer.mkv", "Trailer", None),
        ("Part 2.5 Explained.mkv", "Part 2.5 Explained", None),
    ],
)
def test_titles_are_read_from_file_names(name, title, order):
    assert extras.cleanTitle(name, extras.suffixKind(name)) == title
    assert extras.sortOrderOf(name) == order


def test_season_folders_are_read():
    assert extras.seasonOfFolder("Season 1") == 1
    assert extras.seasonOfFolder("Season 01") == 1
    assert extras.seasonOfFolder("Specials") == 0
    assert extras.seasonOfFolder("Behind The Scenes") is None


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"\0" * 16)
    return path


def test_movie_versions_leave_extras_and_samples_out(tmp_path):
    folder = tmp_path / "Movie (2020)"
    main = touch(str(folder / "Movie (2020).mkv"))
    version = touch(str(folder / "Movie (2020) - Extended.mkv"))
    touch(str(folder / "Movie (2020)-trailer.mkv"))
    touch(str(folder / "Movie (2020)-sample.mkv"))
    touch(str(folder / "Featurettes" / "Look.mkv"))
    assert media_files.movieVersionPaths(main) == [main, version]


def test_episode_versions_leave_suffix_extras_out(tmp_path):
    season = tmp_path / "Show" / "Season 01"
    recorded = touch(str(season / "Show - S01E01.mkv"))
    version = touch(str(season / "Show - S01E01 - v2.mkv"))
    touch(str(season / "Show - S01E01-deleted.mkv"))
    touch(str(season / "Deleted Scenes" / "Show - S01E01 cut.mkv"))
    names = os.listdir(str(season))
    assert media_files.episodeVersionsIn(str(season), names, [recorded])[recorded] == [recorded, version]


def test_find_extras_reads_item_and_season_folders(tmp_path):
    show = tmp_path / "Show"
    episode = touch(str(show / "Season 01" / "Show - S01E01.mkv"))
    touch(str(show / "Season 01" / "Show - S01E01-deleted.mkv"))
    touch(str(show / "Season 01" / "Behind The Scenes" / "S01E01 making of.mkv"))
    touch(str(show / "Behind The Scenes" / "S01E01 making of.mkv"))
    touch(str(show / "Interviews" / "Cast.mkv"))
    touch(str(show / "Interviews" / "Cast-sample.mkv"))
    touch(str(show / "Interviews" / "notes.txt"))
    found = {
        os.path.relpath(path, str(show)).replace(os.sep, "/"): (kind, season, title)
        for path, kind, season, title, _order, _group in extras.findExtras(str(show), [episode], True)
    }
    assert found == {
        "Season 01/Show - S01E01-deleted.mkv": ("deletedScene", 1, "Show - S01E01"),
        "Season 01/Behind The Scenes/S01E01 making of.mkv": ("behindTheScenes", 1, "S01E01 making of"),
        "Behind The Scenes/S01E01 making of.mkv": ("behindTheScenes", None, "S01E01 making of"),
        "Interviews/Cast.mkv": ("interview", None, "Cast"),
    }


def test_a_recorded_main_file_is_never_an_extra(tmp_path):
    folder = tmp_path / "Odd"
    main = touch(str(folder / "Odd-short.mkv"))
    assert extras.findExtras(str(folder), [main], False) == []


def file(relativePath, size=100):
    return torrent_contents.TorrentFile(relativePath, "/downloads/" + relativePath, size)


def test_the_import_picks_the_main_movie_outside_extras():
    contents = torrent_contents.SortedContents(
        videos=[
            file("Movie/Movie.2020.1080p.mkv", 1000),
            file("Movie/Featurettes/Long documentary.mkv", 5000),
            file("Movie/Movie.2020-trailer.mkv", 4000),
        ]
    )
    assert _mainMovieVideo(contents).relativePath == "Movie/Movie.2020.1080p.mkv"
    assert torrent_contents.extrasFolderFor(file("Movie/Movie.2020-trailer.mkv")) == "Trailers"
    assert torrent_contents.extrasFolderFor(file("Movie/BONUS/x.mkv")) == "Extras"
    assert torrent_contents.extrasFolderFor(file("Movie/Movie.2020.1080p.mkv")) is None


def test_the_import_never_takes_an_extra_for_an_episode():
    contents = torrent_contents.SortedContents(
        videos=[
            file("Show/Show.S01E01.mkv"),
            file("Show/Behind The Scenes/S01E01 making of.mkv"),
            file("Show/Show.S01E02-deleted.mkv"),
        ]
    )
    episodes, extraVideos = _splitEpisodeVideos(contents)
    assert [video.relativePath for video in episodes] == ["Show/Show.S01E01.mkv"]
    assert len(extraVideos) == 2


def test_the_library_scanner_skips_extras(tmp_path, monkeypatch):
    root = tmp_path / "library"
    touch(str(root / "Movie (2020)" / "Movie (2020).mkv"))
    touch(str(root / "Movie (2020)" / "Movie (2020)-trailer.mkv"))
    touch(str(root / "Movie (2020)" / "Behind The Scenes" / "Making of.mkv"))
    scanner = LibraryScanner()
    monkeypatch.setattr(scanner.metadata_extractor, "extract_metadata", lambda path: None)
    found = scanner.scan_directory(str(root), "movie")
    assert [os.path.basename(entry["file_path"]) for entry in found] == ["Movie (2020).mkv"]


def test_series_renames_leave_extras_where_they_are(tmp_path):
    show = tmp_path / "Show"
    episode = touch(str(show / "Season 01" / "Show - S01E01.mkv"))
    touch(str(show / "Behind The Scenes" / "S01E01 making of.mkv"))
    touch(str(show / "Season 01" / "Show - S01E01-deleted.mkv"))
    naming = rename_plan.NamingConfig(
        fileFormat="{Series Title} - S{season:00}E{episode:00}", folderFormat="{Series Title}"
    )
    row = {"id": 1, "title": "Show", "has_file": True, "file_path": episode}
    entries = rename_plan.planRow("show", row, naming, str(tmp_path))
    assert [entry.oldPath for entry in entries] == [episode]


# The Star Wars Rebels release, see tests/rebelsLayout.py


def test_rebels_extras_keep_their_subfolders_as_groups_and_no_episode_is_an_extra(tmp_path):
    paths = rebelsLayout.build(str(tmp_path))
    torrentFolder = str(tmp_path / rebelsLayout.TORRENT)
    episodes = [paths[name] for name in rebelsLayout.episodeNames()]
    found = {
        os.path.relpath(path, torrentFolder).replace(os.sep, "/"): (kind, season, title, group)
        for path, kind, season, title, _order, group in extras.findExtras(torrentFolder, episodes, True)
    }
    assert set(found) == set(rebelsLayout.EXTRAS)
    assert found["Featurettes/Spark of Rebellion - Part 2.mkv"] == (
        "featurette",
        None,
        "Spark of Rebellion - Part 2",
        None,
    )
    assert found["Featurettes/Animated Shorts/Entanglement.mkv"][3] == "Animated Shorts"
    assert found["Featurettes/Rebels Recon/Inside Idiot's Array.mkv"] == (
        "featurette",
        None,
        "Inside Idiot's Array",
        "Rebels Recon",
    )


def test_the_rebels_import_keeps_episodes_and_extras_apart():
    videos = [file(f"{rebelsLayout.TORRENT}/{name}") for name in rebelsLayout.episodeNames() + rebelsLayout.EXTRAS]
    episodes, extraVideos = _splitEpisodeVideos(torrent_contents.SortedContents(videos=videos))
    assert len(episodes) == len(rebelsLayout.EPISODE_TITLES)
    assert len(extraVideos) == len(rebelsLayout.EXTRAS)
    assert torrent_contents.extrasPathFor(
        file(f"{rebelsLayout.TORRENT}/Featurettes/Animated Shorts/Entanglement.mkv")
    ) == ("Featurettes/Animated Shorts/Entanglement.mkv")
    assert torrent_contents.extrasPathFor(file("Movie/BONUS/Deep/x.mkv")) == "Extras/Deep/x.mkv"
    assert torrent_contents.extrasPathFor(file("Movie/Movie-trailer.mkv")) == "Trailers/Movie-trailer.mkv"
    assert torrent_contents.extrasPathFor(file("Movie/Movie.mkv")) is None


@pytest.mark.parametrize(
    "relative, placement",
    [
        ("Featurettes/Animated Shorts/Entanglement.mkv", (None, "Featurettes/Animated Shorts/Entanglement.mkv")),
        ("featurettes/x.mkv", (None, "Featurettes/x.mkv")),
        ("Movie-trailer.mkv", (None, "Trailers/Movie-trailer.mkv")),
        ("Season 02/Deleted Scenes/Cut.mkv", (2, "Deleted Scenes/Cut.mkv")),
        ("Season 02/Show S02E01-deleted.mkv", (2, "Deleted Scenes/Show S02E01-deleted.mkv")),
        ("Show S01E01.mkv", None),
        ("Sample/Featurettes/x.mkv", None),
    ],
)
def test_library_placement_of_a_download_extra(relative, placement):
    root = os.path.join(os.sep, "downloads", "Release")
    result = extras.libraryPlacement(os.path.join(root, *relative.split("/")), root)
    if placement is not None:
        placement = (placement[0], os.path.join(*placement[1].split("/")))
    assert result == placement


@pytest.mark.parametrize(
    "title, base, part",
    [
        ("Spark of Rebellion - Part 1", "Spark of Rebellion", 1),
        ("Spark of Rebellion Pt.2", "Spark of Rebellion", 2),
        ("Spark of Rebellion (Part 2)", "Spark of Rebellion", 2),
        ("Rebels - The Ultimate Guide", "Rebels - The Ultimate Guide", None),
        ("Party Time", "Party Time", None),
    ],
)
def test_part_markers_are_read_from_titles(title, base, part):
    assert extras.partOf(title) == (base, part)


SPECIALS = list(enumerate(rebelsLayout.SPECIAL_TITLES, 100))
EPISODES = list(enumerate(rebelsLayout.EPISODE_TITLES, 1)) + [(100, "Spark of Rebellion")]


@pytest.mark.parametrize(
    "title, special",
    [
        ("Spark of Rebellion - Part 1", (100, 1)),
        ("Spark of Rebellion - Part 2", (100, 2)),
        ("Spark Of Rebelion", (100, None)),
        ("Entanglement", (103, None)),
        ("Property of Ezra Bridger", (104, None)),
        ("The Machine in the Ghost", (101, None)),
        ("Inside Spark of Rebellion", None),
        ("Rebels - The Ultimate Guide", None),
        ("Entanglements", None),
    ],
)
def test_an_extra_titled_like_a_special_holds_it(title, special):
    assert extras.matchSpecial(title, SPECIALS) == special


@pytest.mark.parametrize(
    "title, episodeId",
    [
        ("Inside Droids in Distress", 1),
        ("Inside Idiot's Array", 9),
        ("Inside Spark of Rebellion", 100),
        ("Inside Rise of the Old Masters", 3),
        ("Season 2 A Look Ahead", None),
        ("Rebels Infiltrates Star Wars Celebration 2015", None),
    ],
)
def test_an_extra_links_to_the_episode_its_title_names(title, episodeId):
    assert extras.matchEpisode(title, EPISODES) == episodeId


def test_episode_links_prefer_the_longest_title_and_refuse_ties():
    assert extras.matchEpisode("Inside Rebel Resolve", [(1, "Rebel"), (2, "Rebel Resolve")]) == 2
    assert extras.matchEpisode("Inside Empire Day", [(1, "Empire Day"), (2, "Empire Day")]) is None
    assert extras.matchEpisode("A look at the Empire and its day", [(1, "Empire")]) is None
    numbered = [(1, "Wtst Episode 1"), (2, "Wtst Episode 2")]
    assert extras.matchEpisode("Inside Wtst Episode 2", numbered) == 2


def test_kinora_imports_hardlink_extras_keeping_their_groups(tmp_path, monkeypatch):
    from app.services import jellyfin
    from app.services.file_manager import FileManager
    from app.tasks.download_monitor import _linkExtras

    monkeypatch.setattr(jellyfin, "queueLibraryUpdate", lambda *args, **kwargs: None)
    paths = rebelsLayout.build(str(tmp_path / "downloads"))
    videos = [
        torrent_contents.TorrentFile(f"{rebelsLayout.TORRENT}/{relative}", paths[relative], 10)
        for relative in rebelsLayout.ANIMATED_SHORTS + rebelsLayout.REBELS_RECON[:1]
    ]
    showFolder = tmp_path / "library" / "Star Wars Rebels (2014)"
    _linkExtras(FileManager(use_hardlinks=True), videos, str(showFolder))
    for relative in rebelsLayout.ANIMATED_SHORTS + rebelsLayout.REBELS_RECON[:1]:
        assert os.path.samefile(str(showFolder / relative), paths[relative])
