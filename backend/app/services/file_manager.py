import os
import shutil
from pathlib import Path
from typing import Optional, Dict


class FileManager:
    """
    Moves, copies and links media files into the library. Names come from
    app.services.naming_tokens.
    """

    def __init__(self, root_path: str = None):
        self.root_path = Path(root_path) if root_path else None

    def organize_file(
        self,
        source_path: str,
        destination_path: str,
        operation: str = "move",  # move, copy, or hardlink
    ) -> bool:
        """
        Organize file to destination
        Supports move, copy, or hardlink operations
        """
        source = Path(source_path)
        destination = Path(destination_path)

        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source}")

        # Create destination directory
        destination.parent.mkdir(parents=True, exist_ok=True)

        try:
            if operation == "move":
                shutil.move(str(source), str(destination))
            elif operation == "copy":
                shutil.copy2(str(source), str(destination))
            elif operation == "hardlink":
                if destination.exists():
                    destination.unlink()
                os.link(str(source), str(destination))
            else:
                raise ValueError(f"Invalid operation: {operation}")

            # Tell Jellyfin about the new file, and about the old location after a move.
            from app.services.jellyfin import queueLibraryUpdate, UPDATE_CREATED, UPDATE_DELETED

            queueLibraryUpdate([str(destination)], UPDATE_CREATED)
            if operation == "move":
                queueLibraryUpdate([str(source)], UPDATE_DELETED)
            return True

        except Exception as e:
            print(f"Error organizing file: {e}")
            return False

    def link_into_library(self, source_path: str, destination_path: str, replace_existing: bool = False) -> str:
        """
        Hardlink a downloaded file into the library and return the path it landed at.

        An existing destination that is already the same file is left alone. Any other
        existing file is kept, and the new file is linked beside it under a numbered name,
        unless replace_existing is set (the upgrade delete_old policy), in which case the
        old file is removed first.
        """
        source = Path(source_path)
        destination = Path(destination_path)
        if not source.exists():
            raise FileNotFoundError(f"Source file not found: {source}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        if destination.exists():
            if os.path.samefile(source, destination):
                return str(destination)
            if replace_existing:
                destination.unlink()
            else:
                destination = Path(self._numbered_path(str(destination)))

        os.link(str(source), str(destination))
        return str(destination)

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
