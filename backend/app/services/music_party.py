"""
The song queue of a music party, a watch party whose item is a track.

The queue itself is the party queue of app.services.watch_party.queue, which holds songs,
movies and episodes alike. The music routes use these names for the song side of it.
"""

from app.services.watch_party.queue import (  # noqa: F401
    ADDS_PER_MINUTE,
    MAX_OPEN_PER_MEMBER,
    MAX_QUEUE,
    OPEN_STATUSES,
    SEARCH_LIMIT,
    PartyQueueError,
    addSongs,
    advance,
    announce,
    approvalRequired,
    decide,
    hostProfile,
    isMusicParty,
    removeSong,
    reorder,
    requireMusicParty,
    searchSongs,
    setApprovalRequired,
    snapshot,
)
