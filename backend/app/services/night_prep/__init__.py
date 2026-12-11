"""
Night prep, shown as prepared copies, an opt-in background pass that makes smaller copies of
large files most devices cannot play as they are, so remote viewing rarely needs a live
conversion, and measures how much bitrate each title needs for the bitrate-by-content rule.

- plan decides which files need a copy, what the copy is and whether a session can play it
- measure reads a title's bitrate need from sample encodes
- store keeps the copies and measurements in the database
- app.tasks.night_prep runs the pass whenever the background work governor has room
- app.stream.night_prep makes the copies in the stream cache, on a compute pool worker when
  one is faster
"""
