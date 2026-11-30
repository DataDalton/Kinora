"""The media types Kinora stores, served so clients read labels, scopes and detail pages from one place."""

from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from app.api.v1.endpoints.auth import get_current_user
from app.schemas.user import User
from app.services import media_types

router = APIRouter()


@router.get("/")
async def list_media_types(current_user: User = Depends(get_current_user)) -> Dict[str, List[Dict[str, Any]]]:
    """Every media type in display order, and every library scope with its label."""
    return {
        "media_types": media_types.catalog(),
        "scopes": [
            {
                "id": scope,
                "label": label,
                "path": media_types.SCOPE_PATHS[scope],
                "search_type": media_types.profilePrefix(scope),
            }
            for scope, label in media_types.SCOPE_LABELS.items()
        ],
    }
