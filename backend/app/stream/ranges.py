"""HTTP Range parsing for direct play."""

from typing import Optional, Tuple


class RangeNotSatisfiable(Exception):
    """The Range header names no byte of the file."""


def parseRange(header: Optional[str], size: int) -> Optional[Tuple[int, int]]:
    """
    The first byte range of a Range header as inclusive (start, end) offsets, or None when
    the header is absent, malformed or names several ranges, which is answered with the
    whole file. Raises RangeNotSatisfiable for a range past the end of the file.
    """
    if not header:
        return None
    unit, _, spec = header.strip().partition("=")
    if unit.strip().lower() != "bytes" or not spec or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash:
        return None
    first, last = first.strip(), last.strip()
    if not all(part == "" or (part.isascii() and part.isdigit()) for part in (first, last)):
        return None
    try:
        if first == "":
            if last == "":
                return None
            length = int(last)
            if length <= 0 or size <= 0:
                raise RangeNotSatisfiable()
            return max(0, size - length), size - 1
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        return None
    if start >= size:
        raise RangeNotSatisfiable()
    if start < 0 or end < start:
        return None
    return start, min(end, size - 1)
