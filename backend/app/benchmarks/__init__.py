"""
Conversion benchmarks.

runner measures what a container's ffmpeg and hardware do on generated clips: decoding,
scaling and encoding per working encoder, HDR to SDR tone mapping, audio conversion, and
how many live conversions of each kind run at once in real time. store passes requests and
results between the API, the stream service and the transcode worker through Dragonfly and
keeps finished runs in app_settings. table prints a run as text. python -m app.benchmarks
runs one in the current container and prints the table.
"""
