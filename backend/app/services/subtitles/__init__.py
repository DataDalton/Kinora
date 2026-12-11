"""
Subtitles beyond the plain WebVTT path of the player.

tracks names the format of each subtitle track and the key a timing offset is stored under,
lists font attachments and builds sidecar file names. style holds the profile subtitle style.
offsets reads and writes the per profile timing offsets. search lists and downloads
subtitles from the providers through Subliminal. sync aligns a text subtitle to the audio
with ffsubsync. automatic picks the files the nightly download looks at.
"""
