"""
The Discovery rows of the Watch home and their row ids.

Catch Up Today and Up Later follow Next Up. The Because You Watched rows and the quick picks
follow the collections, before the genre rows. Row ids:
- catchup, the next episode of each catch-up plan with episodes due today
- later, the profile's Up Later titles in the library
- because:<mediaType>:<id>, titles like one the profile played recently
- quick:short and quick:unseen:<genre>, the quick picks
"""

from typing import Any, List, Optional, Tuple

from app.services.discovery import catchup, picker, recommend, watchlist
from app.services.watch.cards import Viewer

Row = Tuple[str, str, str, Any]

CATCHUP_ROW = ("catchup", "Catch Up Today", "catchup")
LATER_ROW = ("later", "Up Later", "later")


async def leadingRows(conn, viewer: Viewer) -> List[Row]:
    return [(*CATCHUP_ROW, catchup.rowCards), (*LATER_ROW, watchlist.rowCards)]


async def trailingRows(conn, viewer: Viewer) -> List[Row]:
    rows: List[Row] = []
    if viewer.viewTypes(recommend.SEED_TYPES):
        rows += await recommend.becauseRows(conn, viewer)
        rows += await picker.quickRows(conn, viewer)
    return rows


async def resolve(conn, viewer: Viewer, rowId: str) -> Optional[Tuple[Any, str, str]]:
    """The source, title and kind of a Discovery row id, or None when the id is not one of them."""
    if rowId == CATCHUP_ROW[0]:
        return catchup.rowCards, CATCHUP_ROW[1], CATCHUP_ROW[2]
    if rowId == LATER_ROW[0]:
        return watchlist.rowCards, LATER_ROW[1], LATER_ROW[2]
    if rowId.startswith("because:"):
        found = await recommend.resolveBecauseRow(conn, viewer, rowId)
        return (found[0], found[1], "because") if found else None
    if rowId.startswith("quick:"):
        found = picker.resolveQuickRow(rowId)
        return (found[0], found[1], "pick") if found else None
    return None
