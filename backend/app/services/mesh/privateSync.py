"""
Record reconciliation between members of a private mesh.

The mesh node keeps one MeshIndex per private mesh, the ids of the records it may relay there
grouped by author, built from one query and kept for every connected member until a write in
that mesh changes it. Records stored from members are added to it as they arrive. A record
this instance wrote, a membership change or the expiry cleanup makes the node build it again,
since those change what may be relayed.

Two members reconcile with range-based set reconciliation, see rangesync, over the gsync
message on their private connection. Each item is the author key followed by the record id, so
items sort by author and an author's records are one run. A difference of a few records costs a
few small messages however many records either side holds.

The index is a rangesync.ItemSet, which keeps each item's digest and a running XOR over them, so
a round costs no hashing however many records the mesh holds.
"""

import time
from typing import Dict, Iterable, List, Set, Tuple

from app.services.mesh import rangesync
from app.services.mesh.rangesync import Range

# The interval every private reconciliation covers, all items.
LOWEST = "0" * rangesync.ITEM_HEX
HIGHEST = ""


def item(author: str, recordId: str) -> str:
    return author + recordId


def splitItem(value: str) -> Tuple[str, str]:
    return value[:64], value[64:]


class MeshIndex(rangesync.ItemSet):
    """The relayable record ids of one private mesh, by author and as sorted range sync items."""

    def __init__(self, byAuthor: Dict[str, Iterable[str]]) -> None:
        self.byAuthor: Dict[str, Set[str]] = {author: set(ids) for author, ids in byAuthor.items()}
        super().__init__(item(a, i) for a, ids in self.byAuthor.items() for i in ids)
        self.builtAt = time.monotonic()

    def note(self, author: str, recordId: str) -> None:
        """Add one stored record."""
        ids = self.byAuthor.setdefault(author, set())
        if recordId not in ids:
            ids.add(recordId)
            self.insert(item(author, recordId))

    def opening(self) -> List[Range]:
        return [self.describe(LOWEST, HIGHEST)]


respond = rangesync.respond
