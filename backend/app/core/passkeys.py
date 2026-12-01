"""
The site passkeys are bound to. A passkey belongs to the host name the browser used, so the
relying party id and origin come from that request, whether Kinora is reached at localhost,
a LAN address or a public domain behind Caddy.
"""

import json
from typing import Any, Dict, List, Tuple
from urllib.parse import urlsplit

from fastapi import Request

RP_NAME = "Kinora"


def passkeySite(request: Request) -> Tuple[str, str]:
    """The relying party id and the origin for passkey options and verification."""
    origin = request.headers.get("origin")
    if not origin:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        origin = f"{scheme}://{host}"
    origin = origin.rstrip("/")
    return urlsplit(origin).hostname or "localhost", origin


def authenticationOptions(rpId: str, credentialIds: List[str]) -> Tuple[Dict[str, Any], str]:
    """
    Options for navigator.credentials.get that allow the given credentials, given as hex ids,
    as JSON with base64url fields, and the challenge in base64url for the verification step.
    """
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers import bytes_to_base64url
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

    options = generate_authentication_options(
        rp_id=rpId,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=bytes.fromhex(credentialId)) for credentialId in credentialIds
        ],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    return json.loads(options_to_json(options)), bytes_to_base64url(options.challenge)
