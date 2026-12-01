"""A path counts as inside the root folders only below one of them, after symlinks and dot segments resolve."""

import os

from app.services import library_paths


def test_a_path_below_a_root_is_inside(tmp_path):
    root = tmp_path / "movies"
    (root / "Film").mkdir(parents=True)
    roots = [library_paths.resolvePath(str(root))]
    assert library_paths.isInsideRoots(str(root / "Film"), roots)


def test_the_root_itself_and_paths_beside_it_are_outside(tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    (tmp_path / "movies-other").mkdir()
    roots = [library_paths.resolvePath(str(root))]
    assert not library_paths.isInsideRoots(str(root), roots)
    assert not library_paths.isInsideRoots(str(tmp_path / "movies-other"), roots)
    assert not library_paths.isInsideRoots(os.path.join(str(root), "..", "movies-other"), roots)
    assert not library_paths.isInsideRoots("/app", roots)


def test_a_symlink_inside_a_root_pointing_out_is_outside(tmp_path):
    root = tmp_path / "movies"
    root.mkdir()
    target = tmp_path / "elsewhere"
    target.mkdir()
    (root / "link").symlink_to(target, target_is_directory=True)
    roots = [library_paths.resolvePath(str(root))]
    assert not library_paths.isInsideRoots(str(root / "link"), roots)
