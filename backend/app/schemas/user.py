from datetime import datetime
from typing import Dict, Optional, List, TYPE_CHECKING
from pydantic import BaseModel, Field, ConfigDict

from app.core.permissions import MEDIA_PERMISSION_PREFIX, canApproveRequestsWith, canRequestMediaWith
from app.core.two_factor import BACKUP_CODE_LENGTH, TOTP_CODE_LENGTH

if TYPE_CHECKING:
    from app.schemas.permission import PermissionGroupSimple

# Length limits for usernames and passwords, served to the frontend by GET /auth/account-rules.
USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 50
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 100


class PermissionGroupSimpleInline(BaseModel):
    """Inline permission group schema to avoid circular imports"""

    id: int
    name: str
    displayName: str = Field(validation_alias="display_name")
    color: Optional[str] = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class UserBase(BaseModel):
    """Base user schema"""

    username: str = Field(..., min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH)


class UserCreate(UserBase):
    """Schema for creating a new user"""

    password: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class UserUpdate(BaseModel):
    """Schema for updating a user"""

    username: Optional[str] = Field(None, min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH)
    password: Optional[str] = Field(None, min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    is_active: Optional[bool] = None


class UserAdminCreate(UserBase):
    """Schema for creating a user by an administrator with group assignments"""

    password: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    groupIds: List[int] = Field(default_factory=list, description="List of group IDs to assign")
    isActive: bool = Field(default=True)


class UserAdminUpdate(BaseModel):
    """Schema for updating a user by an administrator"""

    username: Optional[str] = Field(None, min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH)
    password: Optional[str] = Field(None, min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    isActive: Optional[bool] = None
    groupIds: Optional[List[int]] = Field(None, description="List of group IDs to assign")


class UserPasswordReset(BaseModel):
    """Schema for admin resetting a user's password"""

    password: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class PasswordChange(BaseModel):
    """Schema for user changing their own password"""

    currentPassword: str = Field(..., min_length=1)
    newPassword: str = Field(..., min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)


class UserGroupsUpdate(BaseModel):
    """Schema for setting user group assignments"""

    groupIds: List[int] = Field(..., description="List of group IDs to assign to the user")


class User(UserBase):
    """Schema for user response"""

    id: int
    isActive: bool = Field(validation_alias="is_active")
    groups: List[PermissionGroupSimpleInline] = []
    permissions: List[str] = []
    createdAt: datetime = Field(validation_alias="created_at")
    updatedAt: datetime = Field(validation_alias="updated_at")

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class UserLogin(BaseModel):
    """Schema for user login"""

    username: str
    password: str


class Token(BaseModel):
    """Schema for authentication token"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class LoginResponse(BaseModel):
    """Schema for login response with optional 2FA requirement"""

    requires_2fa: bool = False
    totp_enabled: bool = False
    webauthn_enabled: bool = False
    # Random token of the pending second step, sent back to /auth/verify-2fa with the code.
    login_token: Optional[str] = None
    # navigator.credentials.get options with base64url fields, set when a security key is registered.
    webauthn_options: Optional[dict] = None
    # Lengths of the two code forms the 2FA prompt accepts, set when requires_2fa is true.
    totp_code_length: Optional[int] = None
    backup_code_length: Optional[int] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    """Schema for exchanging a refresh token for a new token pair"""

    refresh_token: str


class TokenData(BaseModel):
    """Schema for token payload data"""

    username: Optional[str] = None
    user_id: Optional[int] = None


class UserAuthProvider(BaseModel):
    """Schema for linked authentication provider"""

    id: int
    user_id: int
    provider_type: str
    provider_name: Optional[str] = None
    provider_subject: str
    provider_username: Optional[str] = None
    linked_at: datetime
    last_used_at: datetime

    model_config = ConfigDict(from_attributes=True)


class OIDCProviderConfig(BaseModel):
    """Schema for OIDC provider configuration"""

    id: Optional[int] = None
    name: str = Field(..., min_length=1, max_length=100)
    provider_url: str = Field(..., min_length=1)
    client_id: str = Field(..., min_length=1)
    client_secret: str = Field(..., min_length=1)
    redirect_uri: str = Field(..., min_length=1)
    scopes: str = Field(default="openid profile")
    enabled: bool = Field(default=True)
    button_text: Optional[str] = Field(default=None)


class OIDCProviderUpdate(OIDCProviderConfig):
    """Schema for editing an OIDC provider. An empty client secret keeps the stored one."""

    client_secret: str = Field(default="")


class OIDCProviderAdmin(BaseModel):
    """Schema for an OIDC provider in the admin list. The client secret is never returned."""

    id: int
    name: str
    provider_url: str
    client_id: str
    has_client_secret: bool
    redirect_uri: str
    scopes: str
    enabled: bool
    button_text: Optional[str] = None


class OIDCProviderPublic(BaseModel):
    """Schema for public OIDC provider info (without secrets)"""

    id: int
    name: str
    enabled: bool
    button_text: Optional[str] = None


class OIDCCallbackRequest(BaseModel):
    """Schema for OIDC callback with authorization code. The state names the provider."""

    code: str
    state: str


class OIDCCallbackResult(BaseModel):
    """
    Result of an OIDC callback. A sign-in returns a token pair. A link started from a signed-in
    account returns linked set and no tokens.
    """

    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    linked: bool = False


# 2FA Schemas


class TOTPSetupResponse(BaseModel):
    """Schema for TOTP setup response"""

    secret: str
    qr_code_url: str
    backup_codes: List[str]


class TOTPVerifyRequest(BaseModel):
    """Schema for verifying TOTP code"""

    code: str


class TOTPStatusResponse(BaseModel):
    """Schema for TOTP status"""

    enabled: bool
    created_at: Optional[datetime] = None
    verified_at: Optional[datetime] = None


class WebAuthnCredential(BaseModel):
    """Schema for WebAuthn credential"""

    id: int
    credential_id: str
    name: Optional[str] = None
    created_at: datetime
    last_used_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class WebAuthnRegisterRequest(BaseModel):
    """Schema for WebAuthn registration start"""

    name: Optional[str] = None


class WebAuthnRegisterResponse(BaseModel):
    """Schema for WebAuthn registration response"""

    options: dict


class WebAuthnRegisterVerifyRequest(BaseModel):
    """Schema for verifying WebAuthn registration"""

    credential: dict
    name: Optional[str] = None


class WebAuthnAuthRequest(BaseModel):
    """Schema for WebAuthn authentication start"""

    username: str


class WebAuthnAuthResponse(BaseModel):
    """Schema for WebAuthn authentication response"""

    options: dict
    challenge: str


class WebAuthnAuthVerifyRequest(BaseModel):
    """Schema for verifying WebAuthn authentication"""

    username: str
    credential: dict
    challenge: str


class TwoFactorChallengeRequest(BaseModel):
    """Schema for 2FA challenge after password login"""

    username: str
    login_token: str
    code: Optional[str] = None
    credential: Optional[dict] = None


class TwoFactorStatusResponse(BaseModel):
    """Schema for user's 2FA status"""

    totp_enabled: bool
    webauthn_enabled: bool
    webauthn_credentials_count: int
    # Lengths of the two code forms the TOTP verify and disable forms accept.
    totp_code_length: int = TOTP_CODE_LENGTH
    backup_code_length: int = BACKUP_CODE_LENGTH


class PermissionGroup(BaseModel):
    """Schema for permission group in user context"""

    id: int
    name: str
    displayName: Optional[str] = Field(default=None, validation_alias="display_name")
    description: Optional[str] = None
    color: Optional[str] = None
    priority: Optional[int] = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class UserWithPermissions(UserBase):
    """Schema for user response with permissions data"""

    id: int
    isActive: bool = Field(validation_alias="is_active")
    groups: List[PermissionGroup] = []
    permissions: List[str] = []
    createdAt: datetime = Field(validation_alias="created_at")
    updatedAt: datetime = Field(validation_alias="updated_at")
    # The sign-in session the request's token belongs to. None for tokens issued without one.
    sessionId: Optional[str] = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class CurrentUser(UserWithPermissions):
    """The signed in user as GET /auth/me returns it, with capabilities derived from the permissions."""

    canApproveRequests: bool
    canRequestMedia: bool
    # Media type name to permission prefix, the map the backend checks media permissions with.
    mediaPermissionPrefixes: Dict[str, str]
    # The email address a linked sign-in provider reported, when one did.
    email: Optional[str] = None

    @classmethod
    def fromUser(cls, user: UserWithPermissions, email: Optional[str] = None) -> "CurrentUser":
        return cls(
            **user.model_dump(),
            canApproveRequests=canApproveRequestsWith(user.permissions),
            canRequestMedia=canRequestMediaWith(user.permissions),
            mediaPermissionPrefixes=MEDIA_PERMISSION_PREFIX,
            email=email,
        )


class AccountRules(BaseModel):
    """Username and password length limits that account forms check before submitting."""

    usernameMinLength: int = USERNAME_MIN_LENGTH
    usernameMaxLength: int = USERNAME_MAX_LENGTH
    passwordMinLength: int = PASSWORD_MIN_LENGTH
    passwordMaxLength: int = PASSWORD_MAX_LENGTH


class UserPreferences(BaseModel):
    """Per-user preferences. A key the user never set reads as the default here."""

    notificationSounds: bool = True
    # Play a release while it downloads, see app.services.library_tie_ins.partial.
    playWhileDownloading: bool = False


class UserPreferencesUpdate(BaseModel):
    """Partial preferences update. Only the fields sent are changed."""

    notificationSounds: Optional[bool] = None
    playWhileDownloading: Optional[bool] = None


class UserPermissionsResponse(BaseModel):
    """Schema for effective permissions response"""

    userId: int
    permissions: List[str] = []


class UserSessionInfo(BaseModel):
    """A signed-in device as the devices list shows it."""

    id: str
    deviceName: str
    browser: str
    os: str
    ipAddress: Optional[str] = None
    kind: str
    createdAt: datetime
    lastSeenAt: datetime
    # True for the session the request itself was made from.
    current: bool = False


class SessionRevokeResult(BaseModel):
    """How many sessions a sign-out request ended."""

    revoked: int


class LogoutRequest(BaseModel):
    """Optional refresh token for signing out when the access token has already expired."""

    refresh_token: Optional[str] = None
