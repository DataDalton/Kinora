"""
Features that tie the library to playback and the mesh.

- release_files remembers which torrent each imported video came from.
- file_health counts the playback problems players report per file and flags a release past
  a threshold, so an admin can download a replacement.
- arriving lists the downloads of monitored items still on their way, with the time left.
- partial lets a user play a release while it downloads, see partial.
- imports runs the steps above that follow an import.
"""
