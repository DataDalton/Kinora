"""
The wire protocol between mesh nodes.

Connections are TLS 1.3. The server presents a self-signed certificate for an ECDSA key made
fresh whenever the node starts listening and again every CERTIFICATE_ROTATE_SECONDS or when its
public address changes, see identity.tlsFiles. The certificate's names are random and generic,
and its key has nothing to do with the instance's mesh key, so a prober cannot read the mesh key
from it or tie two addresses of one instance together by it. Clients present no certificate.

Peers do not trust the certificate. Each side proves its mesh key by signing the handshake
nonces together with the channel binding, the SHA-256 of the server's certificate in DER form,
the tls-server-end-point binding of RFC 5929. The server hashes the certificate it presents and
the client the one it received, so both sign the same value only when no one terminated TLS in
between. A relay in the middle presents its own certificate to the client, the two bindings
differ and both signatures fail. Python's ssl module offers no keying material exporter, and
tls-unique is not defined for TLS 1.3, so the certificate hash is the binding available.

Until a client proves it knows a mesh id, the server says nothing. It sends no banner, and
a client that stays silent, sends something other than a well formed hello, or names a
mesh the server does not serve sees the same thing, the connection held open and closed at
the handshake timeout. Only the certificate is visible before that.

Every message is one frame, a 4-byte big-endian length followed by that many bytes of
UTF-8 JSON holding an object with a "t" field naming the message type. Each type has a set of
fields, each with a check of its value. A message with an unknown type, a missing field or a
value of the wrong shape ends the connection. Fields a type does not list are dropped before
the message is handled, inside list entries too, so a later version of the same major may add
fields that this version ignores. A field added within a major is marked optional, so a
message from a version without it still passes.

Versions. PROTOCOL_VERSION is the major version. A change that an older version of the same
major cannot read ignoring the fields it does not know bumps it, and nodes on different majors
do not talk at all. New message types go only to a node that said it understands them, by a
capability in ghi on the global mesh or by a record it published in a private mesh. The hello
keeps the same fields and tag in every major, so a node of any major can read it and refuse it
with an error naming its own major, see refusalReason and refusedMajor. Both sides keep the
major a member refused or was refused for, see versions.

After the handshake a frame may be compressed. The top bit of the length is then set, the
rest of the length counts the compressed bytes, and the body is zlib data that inflates to
the JSON. Inflating stops one byte past MAX_FRAME_BYTES, so a frame that would grow larger
ends the connection before it can take more memory than an uncompressed frame. Handshake
frames are never compressed.

Handshake:
- client sends hello with the protocol version, a random nonce, and a tag, the SHA-256 of
  the mesh id with that nonce, so the mesh id itself is never sent
- server sends challenge with a random nonce, its mesh key and its signature over the server
  proof, see serverProof, when the tag matches a mesh it serves, or an error when the version
  is another major
- client checks the key is the member it meant to reach and the signature verifies with the
  binding it computed, then sends auth with the mesh id, its key, its name, a signature over
  the auth string, see authMessage, and an optional invite secret
- server checks the signature with its own binding and sends ok, or error and closes

Sync, run by the member with the smaller key on each link after the handshake and again from
time to time, is range-based set reconciliation over every record of the mesh, see
privateSync:
- gsync carries the ranges of one round, answered by gsync with the ranges that still differ
- want lists the record ids the sender found missing
- records carries the requested records, and also new records pushed as they appear

status says whether the sender takes part in the tracker seeder refresh in this mesh. It is
sent after the handshake and again when the choice changes, so each member splits the
refresh work over the members that take part.

ping and pong keep an idle connection open, and the time between them is the ping time
the node keeps for each member.

probe carries random padding and probed answers it, so the sender can estimate the
throughput of the link. A member answers at most one probe per PROBE_ANSWER_MIN_SECONDS on a
connection and ignores the rest. Versions before probes existed end a connection on a message
type they do not know, so a node sends a probe only to a member that published a peer.address
record, which only versions that understand probes write.

whohas, has and fetch serve mesh peers for downloads, see serve. A node sends them only to a
member whose newest peer.serve record says it serves, which only versions that understand
them write:
- whohas carries a query id and the hashes of torrents the sender downloads, at most
  WHOHAS_MAX_HASHES. The receiver answers only while it lets members of that mesh download
  from it, and counts the hashes against the sender's daily WHOHAS_DAILY_HASHES
- has answers one whohas with its query id, listing which of the asked hashes the receiver
  seeds, downloads, or can re-add from its library. A has for a query the receiver did not
  send, or naming a hash it did not ask about, is dropped
- fetch lists the hashes the sender downloads from the receiver now, at most FETCH_MAX_HASHES,
  so the receiver can raise their upload slots. An empty list says it stopped. Each one counts
  against the sender's daily FETCH_DAILY_MESSAGES

bput, bheld, bget, bblob and bdrop carry the encrypted settings backup, see backup. A node
sends bput, bget and bdrop only to a member of an invite mesh whose newest backup.hold record
says it holds backups, or for bdrop one that held this node's backup, since only versions that
understand them write that record. bheld and bblob only ever answer:
- bput carries the sender's own encrypted backup, at most BACKUP_MAX_BLOB characters, and its
  serial. The receiver keeps it in place of an older one from the same key when it holds
  backups there and has room, and answers with bheld. Each counts against BPUT_DAILY_MESSAGES
- bget asks the receiver for the backup it holds for the sender's own key, answered by bblob
  with the backup or with nulls when it holds none. Each counts against BGET_DAILY_MESSAGES
- bdrop asks the receiver to delete the backup it holds for the sender's key

The global mesh uses the same frames and handshake with GLOBAL_MESH_UID, see globalnet and
globalrecords. Anyone may connect there, and the client sends no name. Its connections carry
only the types in GLOBAL_MESSAGES and error, so no invite mesh message ever reaches a stranger.
Only nodes that answer the global hello ever receive them, since an older node holds silently.
Each side opens with ghi, which lists capability names, and a type added later goes only to
a node that listed it:
- ghi carries the capability names, the sender's listening port and its network coordinate
- gping and gpong keep the link open, and gpong carries the coordinate, see vivaldi
- gfind asks for the nodes nearest a position, and with mode prov or rec also the providers or
  records of an info hash. gfound answers with a query id, or gbusy when the receiver is full
- gprov announces the sender as a provider of some hashes, or with cache carries copies of
  another node's providers for a popular hash. gack answers with how many were held
- grec carries records at key positions the receiver holds, answered by gack when it has a
  query id
- gsync runs range reconciliation over an interval of item keys, see rangesync, and gwant asks
  for the records it found missing, which come back in grec

Types added after the first global version go only to a node whose ghi listed the capability
that names them, see CAPABILITY_MESSAGES:
- serve. gask asks a provider whether the sender may download one torrent from it, with the
  sender's qBittorrent port. gserve answers with the provider's qBittorrent port when it may,
  a retry time in seconds when the provider is busy, or neither when it does not serve that
  torrent to strangers
- istat. gstat tells a connected node the sender's own view of the built-in sites, each
  site's state and when it changed. It is never relayed, see globalnet
- pow. gwork asks for a proof of work challenge for one info hash when its nonce is null, and
  carries the nonce that solves it otherwise. gpow answers with the seed and the difficulty in
  bits this connection must prove, and whether the nonce was accepted, see quota
"""

import asyncio
import hashlib
import json
import math
import re
import ssl
import struct
import time
import zlib
from typing import Any, Callable, Dict, Iterable, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.services.mesh import records

# The major protocol version, see Versions in the module docstring.
PROTOCOL_VERSION = 2

# Largest frame accepted or sent, in bytes, not counting the length prefix.
MAX_FRAME_BYTES = 1024 * 1024

# Set in the length prefix of a compressed frame.
COMPRESSED_FLAG = 0x80000000

# Frames with a body at least this large are sent compressed when that makes them smaller.
COMPRESS_MIN_BYTES = 2048

# Frames at least this large, and every compressed one, are decoded in a worker thread.
THREAD_FRAME_BYTES = 32 * 1024

# Bytes of record items packed into one records message, below MAX_FRAME_BYTES so the
# message wrapper always fits.
RECORDS_FRAME_BUDGET = MAX_FRAME_BYTES - 4096

# Largest frame accepted before the handshake finishes, in bytes.
MAX_HANDSHAKE_FRAME_BYTES = 2048

# Seconds allowed for TLS plus the hello, challenge and auth exchange.
HANDSHAKE_TIMEOUT = 15

# The global mesh dials strangers that may be gone, so its dials and lookup queries carry their
# own shorter limits. Seconds for one global dial with its handshake, and for one lookup query,
# its dial included, before the lookup counts it as failed and moves on.
GLOBAL_HANDSHAKE_TIMEOUT = 8
GLOBAL_QUERY_TIMEOUT = 2.5

# Seconds between keepalive pings on a connection.
PING_INTERVAL = 60

# A connection that receives nothing for this many seconds is closed.
IDLE_TIMEOUT = PING_INTERVAL * 3

# Seconds allowed for a frame to leave the send buffer.
SEND_TIMEOUT = 30

MAX_INBOUND_CONNECTIONS = 64

# Records in one records message.
MAX_BATCH_RECORDS = 500

# Record ids in one want message.
MAX_IDS = 5000

# Per-connection message rate as a token bucket, with the burst size and the refill per second.
RATE_BURST = 200
RATE_PER_SECOND = 20

# Largest probe padding accepted, in hex characters, and the shortest gap between two probes
# a member answers on one connection, in seconds.
PROBE_MAX_PAD = 256 * 1024
PROBE_ANSWER_MIN_SECONDS = 60

# Mesh peers for downloads. Hashes in one whohas, has or fetch message, the hashes one member
# may ask about per day, and the fetch messages one member may send per day.
WHOHAS_MAX_HASHES = 50
WHOHAS_DAILY_HASHES = 5000
FETCH_MAX_HASHES = 50
FETCH_DAILY_MESSAGES = 3000

# Encrypted settings backups. The largest backup in characters, and the bput and bget
# messages one member may send per day.
BACKUP_MAX_BLOB = 256 * 1024
BPUT_DAILY_MESSAGES = 20
BGET_DAILY_MESSAGES = 50

AUTH_CONTEXT = "kinora-mesh-auth|v2|"
SERVER_CONTEXT = "kinora-mesh-server|v2|"
# The hello tag stays the same in every major, so a node of any major recognizes the mesh and
# can refuse the hello with its own major.
HELLO_CONTEXT = "kinora-mesh-hello|v1|"

# Seconds one TLS certificate is used before the node makes a new one.
CERTIFICATE_ROTATE_SECONDS = 6 * 3600

_HEX_KEY = re.compile(r"^[0-9a-f]{64}$")
_HEX_SIGNATURE = re.compile(r"^[0-9a-f]{128}$")
_MESH_UID = re.compile(r"^[0-9a-f]{32}$")


class ProtocolError(Exception):
    """The peer broke the protocol. The connection is closed."""


def _isKey(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX_KEY.match(value))


def _isRecordId(value: Any) -> bool:
    return _isKey(value)


def _isVersion(value: Any) -> bool:
    return value == PROTOCOL_VERSION and not isinstance(value, bool)


def _isAnyVersion(value: Any) -> bool:
    # A hello may name any major, so a peer running another one gets a refusal naming this one.
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


class OptionalField:
    """A field added within a major. A message without it passes, with the field set to None."""

    def __init__(self, check: Callable[[Any], bool]) -> None:
        self.check = check

    def __call__(self, value: Any) -> bool:
        return value is None or self.check(value)


def _isShortText(limit: int) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def _orNone(check: Callable[[Any], bool]) -> Callable[[Any], bool]:
    return lambda value: value is None or check(value)


def _isIdList(value: Any) -> bool:
    return isinstance(value, list) and len(value) <= MAX_IDS and all(_isRecordId(v) for v in value)


def _isRecordItem(value: Any) -> bool:
    # Only the shape is checked here. records.parse checks the content.
    return (
        isinstance(value, dict) and isinstance(value.get("payload"), str) and isinstance(value.get("signature"), str)
    )


_HEX_PAD = re.compile(r"[0-9a-f]*")


def _isPad(value: Any) -> bool:
    return isinstance(value, str) and len(value) <= PROBE_MAX_PAD and bool(_HEX_PAD.fullmatch(value))


def _isRecordItems(value: Any) -> bool:
    return isinstance(value, list) and 0 < len(value) <= MAX_BATCH_RECORDS and all(_isRecordItem(v) for v in value)


_HEX_INFO_HASH = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")


def _isHashes(limit: int, allowEmpty: bool) -> Callable[[Any], bool]:
    """A list of distinct lowercase info hashes, at most limit of them."""

    def check(value: Any) -> bool:
        return (
            isinstance(value, list)
            and (allowEmpty or len(value) > 0)
            and len(value) <= limit
            and all(isinstance(v, str) and bool(_HEX_INFO_HASH.match(v)) for v in value)
            and len(set(value)) == len(value)
        )

    return check


def _isSerial(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value < 2**53


def _isBlob(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= BACKUP_MAX_BLOB and value.isprintable()


def _checkBlob(message: Dict[str, Any]) -> None:
    """A bblob carries a serial and a backup together, or neither."""
    if (message["v"] is None) != (message["blob"] is None):
        raise ProtocolError("bblob message carries a serial without a backup or a backup without a serial")


def _checkHas(message: Dict[str, Any]) -> None:
    """A has names each hash once across its three lists, and no more than a whohas can ask about."""
    listed = message["seeding"] + message["downloading"] + message["reseed"]
    if len(listed) > WHOHAS_MAX_HASHES or len(set(listed)) != len(listed):
        raise ProtocolError("has message names too many hashes or one hash twice")


# The global mesh, see globalnet. Node and provider entries in one answer, record items in one
# grec or gfound, hashes in one gprov, ids in one gwant, ranges in one gsync with the items one
# range may list, capability names in one ghi, and the most providers one gfind may ask for.
GLOBAL_MAX_NODES = 32
GLOBAL_MAX_PROVIDERS = 64
GLOBAL_MAX_RECORDS = 50
GLOBAL_MAX_PROVIDE = 50
GLOBAL_MAX_WANT = 500
GLOBAL_MAX_RANGES = 64
GLOBAL_RANGE_IDS = 64
GLOBAL_MAX_CAPS = 16
GLOBAL_FIND_MODES = ("node", "prov", "rec")
# Site states one gstat may carry, and the most sites it names.
GLOBAL_STATUS_STATES = records.INDEXER_STATES
GLOBAL_MAX_STATUS = 16
# The most difficulty bits one gpow may ask for.
GLOBAL_MAX_WORK_BITS = 32

_IPV4 = re.compile(r"^(25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])){3}$")
_CAP = re.compile(r"^[a-z][a-z0-9.-]{0,23}$")
_ITEM = re.compile(r"^[0-9a-f]{128}$")
_FINGERPRINT = re.compile(r"^[0-9a-f]{32}$")
_NONCE = re.compile(r"^[0-9a-f]{16}$")


def _isPort(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _isCount(high: int) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= high


def _isCoord(value: Any) -> bool:
    """A Vivaldi coordinate as [x, y, height, error], see vivaldi."""
    if not isinstance(value, list) or len(value) != 4:
        return False
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value):
        return False
    return all(abs(v) <= 1_000_000 for v in value[:2]) and 0 <= value[2] <= 1_000_000 and 0 <= value[3] <= 1.5


def _isEntries(fields: Dict[str, Callable[[Any], bool]], limit: int) -> Callable[[Any], bool]:
    def check(value: Any) -> bool:
        return (
            isinstance(value, list)
            and len(value) <= limit
            and all(
                isinstance(entry, dict) and all(f in entry and c(entry[f]) for f, c in fields.items())
                for entry in value
            )
        )

    return check


def _isHost(value: Any) -> bool:
    return isinstance(value, str) and bool(_IPV4.match(value))


_NODE_ENTRY = {"key": _isKey, "host": _isHost, "port": _isPort, "coord": _orNone(_isCoord)}
_PROVIDER_ENTRY = {"key": _isKey, "host": _isHost, "port": _isPort}


def _isBound(value: Any) -> bool:
    return isinstance(value, str) and bool(_ITEM.match(value))


def _isRangeIds(value: Any) -> bool:
    return value is None or (
        isinstance(value, list) and len(value) <= GLOBAL_RANGE_IDS and all(_isBound(v) for v in value)
    )


_RANGE_ENTRY = {
    "lo": _isBound,
    "hi": lambda value: value == "" or _isBound(value),
    "fp": lambda value: isinstance(value, str) and bool(_FINGERPRINT.match(value)),
    "n": _isCount(10_000_000),
    "ids": _isRangeIds,
}


def _isRecordList(limit: int) -> Callable[[Any], bool]:
    return lambda value: isinstance(value, list) and len(value) <= limit and all(_isRecordItem(v) for v in value)


def _isCaps(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= GLOBAL_MAX_CAPS
        and all(isinstance(v, str) and bool(_CAP.match(v)) for v in value)
        and len(set(value)) == len(value)
    )


def _checkFind(message: Dict[str, Any]) -> None:
    """A gfind for providers or records names the info hash its target is the position of."""
    if message["mode"] in ("prov", "rec") and message["hash"] is None:
        raise ProtocolError("gfind for providers or records names no info hash")


def _checkProvide(message: Dict[str, Any]) -> None:
    """A gprov announces the sender for its hashes, or with cache carries copies of providers for one hash."""
    if message["cache"] != bool(message["provs"]):
        raise ProtocolError("gprov carries providers only as a cached copy")
    if message["cache"] and len(message["hashes"]) != 1:
        raise ProtocolError("a cached gprov names one hash")


def _checkServe(message: Dict[str, Any]) -> None:
    """A gserve that names a port admits the asker, so it carries no retry time."""
    if message["port"] is not None and message["retry"] != 0:
        raise ProtocolError("gserve names a port and a retry time")


def _checkStatus(message: Dict[str, Any]) -> None:
    """A gstat names each site once."""
    sites = [entry["site"] for entry in message["items"]]
    if len(set(sites)) != len(sites):
        raise ProtocolError("gstat names one site twice")


_STATUS_ENTRY = {
    "site": _isShortText(32),
    "state": lambda value: isinstance(value, str) and value in GLOBAL_STATUS_STATES,
    "at": lambda value: isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2**40,
}


def _checkSync(message: Dict[str, Any]) -> None:
    """Every range of a gsync lies inside the interval it reconciles."""
    lo, hi = message["lo"], message["hi"]
    for entry in message["ranges"]:
        if entry["lo"] < lo or (hi and (not entry["hi"] or entry["hi"] > hi)):
            raise ProtocolError("gsync range lies outside its interval")


# Allowed fields for each message type, with the check for each value.
MESSAGE_FIELDS: Dict[str, Dict[str, Callable[[Any], bool]]] = {
    "hello": {"v": _isAnyVersion, "nonce": _isKey, "tag": _isKey},
    "challenge": {
        "nonce": _isKey,
        "key": _isKey,
        "sig": lambda value: isinstance(value, str) and bool(_HEX_SIGNATURE.match(value)),
    },
    "auth": {
        "v": _isVersion,
        "mesh": lambda value: isinstance(value, str) and bool(_MESH_UID.match(value)),
        "key": _isKey,
        "name": _orNone(_isShortText(64)),
        "sig": lambda value: isinstance(value, str) and bool(_HEX_SIGNATURE.match(value)),
        "token": _orNone(_isShortText(256)),
    },
    "ok": {},
    "error": {"reason": _isShortText(200)},
    "ping": {},
    "pong": {},
    "want": {"ids": _isIdList},
    "records": {"items": _isRecordItems},
    "status": {"refresh": lambda value: isinstance(value, bool)},
    "probe": {"n": _isKey, "pad": _isPad},
    "probed": {"n": _isKey},
    "whohas": {"q": _isKey, "hashes": _isHashes(WHOHAS_MAX_HASHES, allowEmpty=False)},
    "has": {
        "q": _isKey,
        "seeding": _isHashes(WHOHAS_MAX_HASHES, allowEmpty=True),
        "downloading": _isHashes(WHOHAS_MAX_HASHES, allowEmpty=True),
        "reseed": _isHashes(WHOHAS_MAX_HASHES, allowEmpty=True),
    },
    "fetch": {"hashes": _isHashes(FETCH_MAX_HASHES, allowEmpty=True)},
    "bput": {"v": _isSerial, "blob": _isBlob},
    "bheld": {"v": _isSerial, "held": lambda value: isinstance(value, bool), "reason": _orNone(_isShortText(200))},
    "bget": {},
    "bblob": {"v": _orNone(_isSerial), "blob": _orNone(_isBlob)},
    "bdrop": {},
    "ghi": {"caps": _isCaps, "port": _orNone(_isPort), "coord": _orNone(_isCoord)},
    "gping": {},
    "gpong": {"coord": _orNone(_isCoord)},
    "gfind": {
        "q": _isKey,
        "target": _isKey,
        "hash": _orNone(lambda value: isinstance(value, str) and bool(_HEX_INFO_HASH.match(value))),
        "mode": lambda value: isinstance(value, str) and value in GLOBAL_FIND_MODES,
        "want": _isCount(GLOBAL_MAX_PROVIDERS),
    },
    "gfound": {
        "q": _isKey,
        "nodes": _isEntries(_NODE_ENTRY, GLOBAL_MAX_NODES),
        "provs": _isEntries(_PROVIDER_ENTRY, GLOBAL_MAX_PROVIDERS),
        "recs": _isRecordList(GLOBAL_MAX_RECORDS),
        "popular": lambda value: isinstance(value, bool),
    },
    "gprov": {
        "q": _isKey,
        "hashes": _isHashes(GLOBAL_MAX_PROVIDE, allowEmpty=False),
        "cache": lambda value: isinstance(value, bool),
        "provs": _isEntries(_PROVIDER_ENTRY, GLOBAL_MAX_PROVIDERS),
    },
    "grec": {"q": _orNone(_isKey), "items": _isRecordList(GLOBAL_MAX_RECORDS)},
    "gack": {"q": _isKey, "stored": _isCount(GLOBAL_MAX_WANT)},
    "gbusy": {"q": _orNone(_isKey), "retry": lambda value: _isCount(3600)(value) and value >= 1},
    "gsync": {
        "q": _isKey,
        "lo": _isBound,
        "hi": lambda value: value == "" or _isBound(value),
        "ok": lambda value: isinstance(value, bool),
        "ranges": _isEntries(_RANGE_ENTRY, GLOBAL_MAX_RANGES),
    },
    "gwant": {"q": _isKey, "ids": lambda value: _isIdList(value) and 0 < len(value) <= GLOBAL_MAX_WANT},
    "gask": {
        "q": _isKey,
        "hash": lambda value: isinstance(value, str) and bool(_HEX_INFO_HASH.match(value)),
        "port": _orNone(_isPort),
    },
    "gserve": {
        "q": _isKey,
        "hash": lambda value: isinstance(value, str) and bool(_HEX_INFO_HASH.match(value)),
        "port": _orNone(_isPort),
        "retry": _isCount(3600),
    },
    "gstat": {"items": _isEntries(_STATUS_ENTRY, GLOBAL_MAX_STATUS)},
    "gwork": {
        "q": _isKey,
        "hash": lambda value: isinstance(value, str) and bool(_HEX_INFO_HASH.match(value)),
        "nonce": _orNone(lambda value: isinstance(value, str) and bool(_NONCE.match(value))),
    },
    "gpow": {
        "q": _isKey,
        "seed": _isKey,
        "bits": _isCount(GLOBAL_MAX_WORK_BITS),
        "ok": lambda value: isinstance(value, bool),
    },
}

# Message types that only connections in the global mesh carry. An invite mesh connection
# that receives one ends, and a global connection ends on any invite mesh type but the
# keepalive and the error.
GLOBAL_MESSAGES = frozenset(
    {"ghi", "gping", "gpong", "gfind", "gfound", "gprov", "grec", "gack", "gbusy", "gsync", "gwant"}
)

# Global message types added after the first version, by the capability a node lists in its ghi
# when it understands them. A node sends one only to a node that listed its capability.
CAPABILITY_MESSAGES = {
    "serve": frozenset({"gask", "gserve"}),
    "istat": frozenset({"gstat"}),
    "pow": frozenset({"gwork", "gpow"}),
}

# Every message type a global connection may carry.
GLOBAL_ALL_MESSAGES = GLOBAL_MESSAGES.union(*CAPABILITY_MESSAGES.values())

# The capability each added type needs.
MESSAGE_CAPABILITY = {kind: cap for cap, kinds in CAPABILITY_MESSAGES.items() for kind in kinds}

# Checks across a message's fields that the per-field checks cannot make. Each raises ProtocolError.
MESSAGE_CHECKS: Dict[str, Callable[[Dict[str, Any]], None]] = {
    "has": _checkHas,
    "bblob": _checkBlob,
    "gfind": _checkFind,
    "gprov": _checkProvide,
    "gsync": _checkSync,
    "gserve": _checkServe,
    "gstat": _checkStatus,
}


# The fields kept of each entry in a list field, by message type and field. Entry fields this
# version does not know are dropped like unknown message fields.
_RECORD_KEYS = ("payload", "signature")
ENTRY_FIELDS: Dict[str, Dict[str, Iterable[str]]] = {
    "records": {"items": _RECORD_KEYS},
    "grec": {"items": _RECORD_KEYS},
    "gfound": {"nodes": tuple(_NODE_ENTRY), "provs": tuple(_PROVIDER_ENTRY), "recs": _RECORD_KEYS},
    "gprov": {"provs": tuple(_PROVIDER_ENTRY)},
    "gsync": {"ranges": tuple(_RANGE_ENTRY)},
    "gstat": {"items": tuple(_STATUS_ENTRY)},
}


def validateMessage(message: Any) -> Dict[str, Any]:
    """
    Return the message with only the fields its type lists, when its type is known, every
    listed field is present or optional, and each value passes its check.
    """
    if not isinstance(message, dict):
        raise ProtocolError("message is not an object")
    kind = message.get("t")
    fields = MESSAGE_FIELDS.get(kind) if isinstance(kind, str) else None
    if fields is None:
        raise ProtocolError(f"unknown message type {str(kind)[:32]}")
    cleaned: Dict[str, Any] = {"t": kind}
    for field, check in fields.items():
        if field not in message and not isinstance(check, OptionalField):
            raise ProtocolError(f"{kind} message has no field {field}")
        value = message.get(field)
        if not check(value):
            raise ProtocolError(f"{kind} message field {field} is invalid")
        cleaned[field] = value
    for field, keys in ENTRY_FIELDS.get(kind, {}).items():
        cleaned[field] = [{key: entry[key] for key in keys} for entry in cleaned[field]]
    if kind in MESSAGE_CHECKS:
        MESSAGE_CHECKS[kind](cleaned)
    return cleaned


def encodeFrame(message: Dict[str, Any], compress: bool = False) -> bytes:
    """
    One frame for a message. With compress, a body of at least COMPRESS_MIN_BYTES is sent
    as zlib data when that is smaller. The uncompressed body must fit MAX_FRAME_BYTES either
    way, so the receiver's inflate limit always holds it.
    """
    body = json.dumps(validateMessage(message), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_FRAME_BYTES:
        raise ProtocolError("outgoing frame is too large")
    if compress and len(body) >= COMPRESS_MIN_BYTES:
        packed = zlib.compress(body, 6)
        if len(packed) < len(body):
            return struct.pack(">I", COMPRESSED_FLAG | len(packed)) + packed
    return struct.pack(">I", len(body)) + body


async def packFrame(message: Dict[str, Any]) -> bytes:
    """encodeFrame with compression, run in a worker thread for a message that carries records."""
    if message.get("items") or message.get("recs"):
        return await asyncio.to_thread(encodeFrame, message, True)
    return encodeFrame(message, compress=True)


def _decodeBody(body: bytes, compressed: bool, maxBytes: int) -> Dict[str, Any]:
    if compressed:
        body = inflate(body, maxBytes)
    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as e:
        raise ProtocolError("frame is not UTF-8 JSON") from e
    return validateMessage(message)


def inflate(data: bytes, limit: int = MAX_FRAME_BYTES) -> bytes:
    """Inflate a compressed frame body, refusing one that grows past limit or is not complete zlib data."""
    inflater = zlib.decompressobj()
    try:
        body = inflater.decompress(data, limit + 1)
    except zlib.error as e:
        raise ProtocolError("compressed frame is not valid zlib data") from e
    if len(body) > limit or inflater.unconsumed_tail:
        raise ProtocolError("compressed frame inflates past the frame size limit")
    if not inflater.eof or inflater.unused_data:
        raise ProtocolError("compressed frame is not complete zlib data")
    return body


async def readFrame(
    reader: asyncio.StreamReader, maxBytes: int = MAX_FRAME_BYTES, allowCompressed: bool = False
) -> Dict[str, Any]:
    """Read and validate one message. Raises ProtocolError, or IncompleteReadError at end of stream."""
    header = await reader.readexactly(4)
    (length,) = struct.unpack(">I", header)
    compressed = bool(length & COMPRESSED_FLAG)
    length &= ~COMPRESSED_FLAG
    if compressed and not allowCompressed:
        raise ProtocolError("compressed frames are not allowed here")
    if length == 0 or length > maxBytes:
        raise ProtocolError("frame size is out of range")
    body = await reader.readexactly(length)
    # A small compressed frame may still hold a full size message.
    if compressed or length >= THREAD_FRAME_BYTES:
        return await asyncio.to_thread(_decodeBody, body, compressed, maxBytes)
    return _decodeBody(body, compressed, maxBytes)


def channelBinding(certificateDer: bytes) -> str:
    """The tls-server-end-point binding of a connection, the SHA-256 of the server certificate."""
    return hashlib.sha256(certificateDer).hexdigest()


def peerBinding(writer: asyncio.StreamWriter) -> str:
    """The channel binding a client computes from the certificate the server presented."""
    der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    if not der:
        raise ProtocolError("the server presented no certificate")
    return channelBinding(der)


def serverProof(meshUid: str, helloNonce: str, nonce: str, binding: str) -> bytes:
    """The bytes a server signs to prove its key to one client, for one mesh, on one connection."""
    return (SERVER_CONTEXT + meshUid + "|" + helloNonce + "|" + nonce + "|" + binding).encode("utf-8")


def authMessage(meshUid: str, helloNonce: str, nonce: str, serverKey: str, binding: str) -> bytes:
    """The bytes a client signs to prove its key to one server, for one mesh, on one connection."""
    return "|".join((AUTH_CONTEXT + meshUid, helloNonce, nonce, serverKey, binding)).encode("utf-8")


def verifySignature(key: str, signature: str, message: bytes) -> bool:
    """Whether a hex Ed25519 signature by a hex public key verifies over message."""
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(bytes.fromhex(signature), message)
    except InvalidSignature, ValueError:
        return False
    return True


_RUNS_VERSION = re.compile(r"This node runs version (\d{1,5})")


def refusalReason(version: int) -> str:
    """The error a node sends for a hello of another major. Every major words it the same."""
    return f"protocol version {version} is not supported. This node runs version {PROTOCOL_VERSION}"


def refusedMajor(reason: str) -> Optional[int]:
    """The major a refusal of this node's hello names, or None when it refused for another reason."""
    found = _RUNS_VERSION.search(reason or "")
    if not found:
        return None
    major = int(found.group(1))
    return major if major != PROTOCOL_VERSION else None


def helloTag(meshUid: str, nonce: str) -> str:
    """The tag a hello carries, which shows the client knows the mesh id without sending it."""
    return hashlib.sha256((HELLO_CONTEXT + meshUid + "|" + nonce).encode("utf-8")).hexdigest()


def chunks(items: List[Any], size: int) -> List[List[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def recordBatches(items: List[Dict[str, str]]) -> List[List[Dict[str, str]]]:
    """
    Split record items into records messages that each fit RECORDS_FRAME_BUDGET and
    MAX_BATCH_RECORDS. A record of a bundle kind is up to records.MAX_ANY_RECORD_BYTES, so a
    message holds as many as fit by size rather than a fixed count.
    """
    batches: List[List[Dict[str, str]]] = []
    current: List[Dict[str, str]] = []
    used = 0
    for item in items:
        # The exact size the item takes inside the message, with its separating comma.
        cost = len(json.dumps(item, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1
        if current and (used + cost > RECORDS_FRAME_BUDGET or len(current) >= MAX_BATCH_RECORDS):
            batches.append(current)
            current, used = [], 0
        current.append(item)
        used += cost
    if current:
        batches.append(current)
    return batches


def serverContext(certPath: str, keyPath: str) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(certPath, keyPath)
    return context


def clientContext() -> ssl.SSLContext:
    """
    Accepts any certificate during the TLS handshake. The server proves its mesh key in the
    challenge with a signature over the channel binding, see serverProof.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


class RateLimiter:
    """Token bucket counting received messages on one connection."""

    def __init__(self, burst: int = RATE_BURST, perSecond: float = RATE_PER_SECOND):
        self.burst = burst
        self.perSecond = perSecond
        self.tokens = float(burst)
        self.updated = time.monotonic()

    def allow(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.updated) * self.perSecond)
        self.updated = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True
