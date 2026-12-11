"""
The built-in player's server side.

decision picks how a file reaches a browser, segments lays out HLS segments, records holds
the play session record shared with the stream service, and active_streams tracks the
files that are being played so deleting them waits until playback ends.
"""
