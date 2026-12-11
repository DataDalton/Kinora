import errno
import os
import shutil
import uuid
from pathlib import Path
from typing import Optional, Dict

from app.services.playback.active_streams import keepAsideIfPlayingSync


class FileManager:
    """
    Moves, copies and links media files into the library. Names come from
    app.services.naming_tokens.
    """

    def __init__(self, root_path: str = None, use_hardlinks: bool = True):
        self.root_path = Path(root_path) if root_path else None
        # The profile's use_hardlinks setting. When off, files are copied into the library.
        self.use_hardlinks = use_hardlinks

    def organize_file(
        self,
        source_path: str,
        destination_path: str,
        operation: str = "move",  # move, copy, or hardlink
    ) -> bool:
        """
        Move, copy or hardlink a file to the destination. Raises when the operation fails.
        A hardlink never replaces a different file already at the destination and raises
        FileExistsError instead.
        """
        source = Path(source_path)
        destination = Path(destination_path)

        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source}")

        destination.parent.mkdir(parents=True, exist_ok=True)

        if operation == "move":
            shutil.move(str(source), str(destination))
        elif operation == "copy":
            self._placeFile(source, destination, False)
        elif operation == "hardlink":
            if destination.exists():
                if not os.path.samefile(source, destination):
                    raise FileExistsError(f"A different file already exists at {destination}")
            else:
                os.link(str(source), str(destination))
        else:
            raise ValueError(f"Invalid operation: {operation}")

        # Tell Jellyfin about the new file, and about the old location after a move.
        from app.services.jellyfin import queueLibraryUpdate, UPDATE_CREATED, UPDATE_DELETED

        queueLibraryUpdate([str(destination)], UPDATE_CREATED)
        if operation == "move":
            queueLibraryUpdate([str(source)], UPDATE_DELETED)
        return True

    def link_into_library(self, source_path: str, destination_path: str, replace_existing: bool = False) -> str:
        """
        Place a downloaded file into the library and return the path it landed at. The file
        is hardlinked, or copied when use_hardlinks is off or when the library sits on a
        different filesystem than the download, where a hardlink is impossible.

        An existing destination that is already the same file is left alone. Any other
        existing file is kept, and the new file is placed beside it under a numbered name,
        unless replace_existing is set (the upgrade delete_old policy), in which case the
        new file takes its place once it is complete.
        """
        source = Path(source_path)
        destination = Path(destination_path)
        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        if destination.exists():
            if self.is_same_file(source, destination):
                return str(destination)
            if not replace_existing:
                destination = Path(self._numbered_path(str(destination)))
            else:
                keepAsideIfPlayingSync(str(destination))

        self._placeFile(source, destination, self.use_hardlinks)
        return str(destination)

    @staticmethod
    def _placeFile(source: Path, destination: Path, hardlink: bool) -> None:
        """
        Write the source to a temporary name in the destination folder, hardlinked when
        hardlink is set and the filesystems allow it and copied otherwise, then rename it
        over the destination. A failed copy, such as on a full disk, leaves no partial file
        behind, and a file already at the destination stays until the new one replaces it.
        """
        temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.partial")
        try:
            linked = False
            if hardlink:
                try:
                    os.link(str(source), str(temporary))
                    linked = True
                except OSError as e:
                    if e.errno != errno.EXDEV:
                        raise
                    print(f"Copying {source.name} because the library is on another filesystem than the download")
            if not linked:
                shutil.copy2(str(source), str(temporary))
            os.replace(str(temporary), str(destination))
        except BaseException:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanupError:
                print(f"Could not remove the partial file {temporary} because of {cleanupError}")
            raise

    @staticmethod
    def is_same_file(source: Path, destination: Path) -> bool:
        """
        Whether the destination already holds the source file, as a hardlink of it or as a
        copy made by copy2, which keeps the size and the modification time in nanoseconds.
        """
        if os.path.samefile(source, destination):
            return True
        sourceStat = source.stat()
        destinationStat = destination.stat()
        return sourceStat.st_size == destinationStat.st_size and sourceStat.st_mtime_ns == destinationStat.st_mtime_ns

    @staticmethod
    def _numbered_path(path: str) -> str:
        """A free path beside the given one, numbered before the extension."""
        base, ext = os.path.splitext(path)
        counter = 2
        while os.path.exists(f"{base}.{counter}{ext}"):
            counter += 1
        return f"{base}.{counter}{ext}"

    def get_disk_space(self, path: str) -> Dict[str, int]:
        """
        Get disk space information for path
        """
        stat = shutil.disk_usage(path)

        return {
            "total": stat.total,
            "used": stat.used,
            "free": stat.free,
            "percent_used": (stat.used / stat.total) * 100,
        }

    def has_sufficient_space(self, path: str, required_bytes: int, buffer_gb: int = 5) -> bool:
        """
        Check if path has sufficient disk space
        Includes buffer for safety
        """
        buffer_bytes = buffer_gb * 1024 * 1024 * 1024
        space = self.get_disk_space(path)

        return space["free"] > (required_bytes + buffer_bytes)


def create_file_manager(root_path: Optional[str] = None) -> FileManager:
    """
    Factory function to create FileManager with config
    """
    from app.core.config import settings

    path = root_path or settings.MEDIA_ROOT
    return FileManager(path)
