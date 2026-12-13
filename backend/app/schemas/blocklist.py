from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field, computed_field

from app.services import media_types


class BlocklistBase(BaseModel):
    """Base blocklist schema"""

    media_type: str = Field(..., max_length=50)
    media_id: int
    release_title: str = Field(..., max_length=1000)
    reason: Optional[str] = Field(None, max_length=500)


class BlocklistCreate(BlocklistBase):
    """Schema for creating a blocklist entry"""

    pass


class BlocklistEntry(BlocklistBase):
    """Schema for blocklist entry response"""

    id: int
    blocked_at: datetime
    info_hash: Optional[str] = None
    scope: str = "item"
    # Title of the library item the entry belongs to, filled in by the list endpoints.
    media_title: Optional[str] = None

    model_config = {"from_attributes": True}

    @computed_field
    @property
    def media_label(self) -> Optional[str]:
        """The display name of the entry's media type."""
        return media_types.labelOf(self.media_type)

    @computed_field
    @property
    def item_url(self) -> Optional[str]:
        """The detail page of the library item the entry belongs to."""
        return media_types.itemPath(self.media_type, self.media_id)
