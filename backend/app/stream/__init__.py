"""
The stream service. A small RSGI app run by Granian in its own container that serves play
sessions to the browser: the file itself for direct play, HLS playlists and fragmented MP4
segments produced by ffmpeg for everything else, and WebVTT subtitles. It reads play session
records from Dragonfly, verifies stream tokens with the signing key file and reads media
read-only, with no database access.
"""
