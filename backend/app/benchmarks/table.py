"""A benchmark run as plain text tables, for the command line."""

from typing import Any, Dict, List

GROUP_LABELS = {"decode": "Decode", "video": "Encode", "tonemap": "Tone map", "audio": "Audio"}


def _columns(rows: List[List[str]]) -> str:
    widths = [max(len(row[index]) for row in rows) for index in range(len(rows[0]))]
    lines = []
    for number, row in enumerate(rows):
        lines.append("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
        if number == 0:
            lines.append("  ".join("-" * width for width in widths))
    return "\n".join(lines)


def _number(value, suffix: str = "") -> str:
    return "" if value is None else f"{value:g}{suffix}"


def formatRun(result: Dict[str, Any]) -> str:
    hardware = result.get("hardware") or {}
    header = [
        f"Benchmark {result.get('runId')} on {result.get('host')} ({result.get('target')})",
        f"ffmpeg {result.get('ffmpegVersion')}",
        f"CPU {result.get('cpu', {}).get('model')} with {result.get('cpu', {}).get('threads')} threads",
        f"GPU {result.get('gpu') or 'none'}, {hardware.get('kind')} pipeline, tone mapping with "
        f"{hardware.get('toneMapFilter') or 'nothing'}",
    ]
    if hardware.get("encoderSessionLimit"):
        header.append(f"GPU encoder session limit {hardware['encoderSessionLimit']}")
    rows = [["Group", "Test", "Detail", "Encoder", "fps", "Real time"]]
    for test in result.get("tests") or []:
        rows.append(
            [
                GROUP_LABELS.get(test["group"], test["group"]),
                test["name"],
                test["detail"],
                test.get("encoder") or "",
                _number(test.get("fps")),
                _number(test.get("realtime"), "x") if not test.get("error") else f"failed: {test['error'][:60]}",
            ]
        )
    parts = ["\n".join(header), _columns(rows)]
    capacity = result.get("capacity") or []
    if capacity:
        needed = result.get("realtimeNeeded")
        capacityRows = [["Kind", "Encoder", "Viewers at once", "Trials (streams: slowest, total)"]]
        for entry in capacity:
            trials = ", ".join(
                f"{trial['streams']}: {trial['minSpeed']:g}x, {trial['totalSpeed']:g}x" for trial in entry["trials"]
            )
            viewers = f"{entry['streams']}{' or more' if entry.get('atLeast') else ''}"
            capacityRows.append([entry["label"], entry.get("encoder") or "", viewers, trials])
        parts.append(f"Each viewer needs {needed:g}x real time.\n" + _columns(capacityRows))
    return "\n\n".join(parts) + "\n"
