"""Pydantic models for Apple's ContentCachingInformationResponse (macOS 10.15.4+).

Spec: https://developer.apple.com/documentation/devicemanagement/content-caching-information-command
Extra keys are allowed everywhere so new OS fields don't break uploads.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(extra="allow")


class ErrorChainItem(_Base):
    ErrorCode: int
    ErrorDomain: str
    LocalizedDescription: str
    USEnglishDescription: Optional[str] = None


class AlertsItem(_Base):
    className: Literal[
        "AssetCacheLowSpaceAlert",
        "AssetCacheNoSpaceAlert",
        "AssetCacheRegistrationRejectedAlert",
        "AssetCacheRegistrationUnavailableAlert",
        "AssetCacheResourceMissingAlert",
    ]
    postDate: datetime
    cacheLimit: Optional[int] = None
    pathPreventingAccess: Optional[str] = None
    reservedVolumeSpace: Optional[int] = None
    resource: Optional[str] = None


class DataMigrationErrorModel(_Base):
    code: int
    domain: str
    userInfo: Optional[Dict[str, Any]] = None


class CacheItem(_Base):
    """Shared shape of ParentsItem / PeersItem."""

    address: str
    details: Dict[str, Any]
    guid: str
    healthy: bool
    port: int
    version: str
    alert: Optional[Dict[str, Any]] = None


class ParentsItem(CacheItem):
    pass


class PeersItem(CacheItem):
    friendly: bool


class StatusResponseModel(_Base):
    Activated: Optional[bool] = None
    Active: Optional[bool] = None
    ActualCacheUsed: Optional[int] = None
    Alerts: Optional[List[AlertsItem]] = None
    # Keys are indexes into PeerFilterRanges; value shape is undocumented.
    AlertsForPeerFilterRanges: Optional[Dict[str, Dict[str, Any]]] = None
    # Category names are Apple-defined and may change.
    CacheDetails: Optional[Dict[str, int]] = None
    CacheFree: Optional[int] = None
    CacheLimit: Optional[int] = None
    CacheStatus: Optional[Literal["LOWSPACE", "OK"]] = None
    CacheUsed: Optional[int] = None
    DataMigrationCompleted: Optional[bool] = None
    DataMigrationError: Optional[DataMigrationErrorModel] = None
    DataMigrationProgress: Optional[float] = Field(default=None, ge=0, le=1)
    MaxCachePressureLast1Hour: Optional[float] = Field(default=None, ge=0, le=1)
    Parents: Optional[List[ParentsItem]] = None
    Peers: Optional[List[PeersItem]] = None
    PersonalCacheFree: Optional[int] = None
    PersonalCacheLimit: Optional[int] = None
    PersonalCacheUsed: Optional[int] = None
    Port: Optional[int] = None
    PrivateAddresses: Optional[List[str]] = None
    PublicAddress: Optional[str] = None
    RegistrationError: Optional[str] = None
    RegistrationResponseCode: Optional[int] = None
    RegistrationStarted: Optional[datetime] = None
    RegistrationStatus: Optional[Literal[-1, 0, 1]] = None
    RestrictedMedia: Optional[bool] = None
    ServerGUID: Optional[str] = None
    StartupStatus: Optional[Literal["FAILED", "MIGRATING_DATA", "OK", "PENDING"]] = None
    TetheratorStatus: Optional[Literal[-1, 0, 1]] = None
    TotalBytesAreSince: Optional[datetime] = None
    TotalBytesDropped: Optional[int] = None
    TotalBytesImported: Optional[int] = None
    TotalBytesReturnedToChildren: Optional[int] = None
    TotalBytesReturnedToClients: Optional[int] = None
    TotalBytesReturnedToPeers: Optional[int] = None
    TotalBytesStoredFromOrigin: Optional[int] = None
    TotalBytesStoredFromParents: Optional[int] = None
    TotalBytesStoredFromPeers: Optional[int] = None


class ContentCachingInformationResponse(_Base):
    Status: Literal["Acknowledged", "Error", "CommandFormatError", "Idle", "NotNow"]
    CommandUUID: Optional[str] = None
    UDID: Optional[str] = None
    EnrollmentID: Optional[str] = None
    EnrollmentUserID: Optional[str] = None
    ErrorChain: Optional[List[ErrorChainItem]] = None
    NotOnConsole: Optional[bool] = None
    StatusResponse: Optional[StatusResponseModel] = None
    UserID: Optional[str] = None
    UserLongName: Optional[str] = None
    UserShortName: Optional[str] = None
