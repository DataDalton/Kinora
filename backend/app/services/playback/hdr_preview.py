"""
Side by side preview of HDR tone mapping for the profile settings.

previewCommand renders one frame of a file at a position as a PNG of two halves. The left
half is a plain 8-bit conversion that reads the HDR picture as if it were SDR, which is what
a screen shows without tone mapping. The right half is tone mapped with the chosen curve.

The API renders previews on its own CPU, so the curves of the CPU tone mapper run as the
zscale and tonemap chain the lookup tables are made from, and the libplacebo curves run on a
Vulkan device of the API container, a software one when it has no GPU. A Dolby Vision
profile 5 frame has its RPU applied first, as the stream service does.
"""

import asyncio
import os
from typing import List, Optional

from app.services.ffmpeg_hardware import (
    DOLBY_VISION_TAGS,
    DOLBY_VISION_TO_HDR10,
    FFMPEG,
    HDR_TRANSFERS,
    PQ_TRANSFER,
    TONE_MAP_METHODS,
)

PREVIEW_WIDTH = 640
PREVIEW_TIMEOUT_SECONDS = 60
# Previews render one at a time, so a burst of clicks can't fill the API container's CPU.
_previewLock = asyncio.Semaphore(1)

CPU_CURVES = TONE_MAP_METHODS["zscale+tonemap"]
PLAIN_CHAIN = "format=yuv420p,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def cpuToneMapChain(sourceHdrType: str, curve: str) -> str:
    transfer = HDR_TRANSFERS.get(sourceHdrType, PQ_TRANSFER)
    return (
        f"zscale=tin={transfer}:min=bt2020nc:pin=bt2020:rin=tv:t=linear:npl=100,format=gbrpf32le,"
        f"zscale=p=bt709,tonemap=tonemap={curve}:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
    )


def libplaceboChain(curve: str, dolbyVision: bool) -> str:
    return (
        f"libplacebo=format=yuv420p:tonemapping={curve}:colorspace=bt709:color_primaries=bt709"
        f":color_trc=bt709:range=tv:apply_dolbyvision={1 if dolbyVision else 0}"
    )


def previewCommand(
    path: str,
    position: float,
    sourceHdrType: str,
    curve: str,
    *,
    dolbyVisionProfile5: bool = False,
    vulkanDevice: str = "0",
    ffmpeg: str = FFMPEG,
) -> List[str]:
    """The ffmpeg run that writes the preview PNG to stdout."""
    usesVulkan = curve not in CPU_CURVES or dolbyVisionProfile5
    if curve in CPU_CURVES:
        mapped = cpuToneMapChain("HDR10" if dolbyVisionProfile5 else sourceHdrType, curve)
        if dolbyVisionProfile5:
            mapped = f"{DOLBY_VISION_TO_HDR10},{mapped}"
    else:
        mapped = libplaceboChain(curve, dolbyVisionProfile5)
    tags = f"{DOLBY_VISION_TAGS}," if dolbyVisionProfile5 else ""
    graph = (
        f"[0:v:0]{tags}scale={PREVIEW_WIDTH}:-2,split=2[plain][hdr];"
        f"[plain]{PLAIN_CHAIN}[left];"
        f"[hdr]{mapped}[right];"
        "[left][right]hstack=inputs=2,format=rgb24[out]"
    )
    args = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error"]
    if usesVulkan:
        args += ["-init_hw_device", f"vulkan=vk:{vulkanDevice}", "-filter_hw_device", "vk"]
    args += ["-ss", f"{max(0.0, position):.3f}", "-i", path, "-filter_complex", graph, "-map", "[out]"]
    args += ["-frames:v", "1", "-c:v", "png", "-f", "image2pipe", "-"]
    return args


class PreviewError(Exception):
    pass


async def renderPreview(args: List[str]) -> bytes:
    """Run a preview command and return the PNG. Raises PreviewError with ffmpeg's last line."""
    async with _previewLock:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, errors = await asyncio.wait_for(process.communicate(), timeout=PREVIEW_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise PreviewError("Rendering the preview took too long.")
    if process.returncode != 0 or not output:
        lines = [line for line in errors.decode("utf-8", "replace").splitlines() if line.strip()]
        raise PreviewError(lines[-1] if lines else "ffmpeg could not render the preview.")
    return output


def fileExists(path: Optional[str]) -> bool:
    return bool(path) and os.path.isfile(path)
