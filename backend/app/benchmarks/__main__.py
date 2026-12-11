"""
Run the conversion benchmark in this container and print the result.

    python -m app.benchmarks [--quick] [--seconds N] [--json]

--quick leaves out the capacity test. The run uses the hardware detection of the container
it runs in, so run it in kinora-stream for playback and in kinora-celery-transcode for batch
conversion.
"""

import argparse
import asyncio
import json
import sys

from app.benchmarks import runner
from app.benchmarks.table import formatRun


async def main(arguments) -> int:
    from app.services.ffmpeg_hardware import _probeHardware

    hw = await _probeHardware()

    async def progress(text: str, fraction: float) -> None:
        print(f"[{fraction * 100:3.0f}%] {text}", file=sys.stderr, flush=True)

    result = await runner.runBenchmark(
        hw,
        target="command line",
        progress=progress,
        videoSeconds=arguments.seconds,
        audioSeconds=max(arguments.seconds, runner.AUDIO_SECONDS),
        capacity=not arguments.quick,
    )
    print(json.dumps(result, indent=1) if arguments.json else formatRun(result))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m app.benchmarks", description="Kinora conversion benchmark")
    parser.add_argument("--quick", action="store_true", help="skip the test of how many conversions run at once")
    parser.add_argument("--seconds", type=int, default=runner.VIDEO_SECONDS, help="length of the video clips")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    sys.exit(asyncio.run(main(parser.parse_args())))
