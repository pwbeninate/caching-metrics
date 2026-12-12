"""Pydantic model for the Content Cache metrics report.

Generated from device-management/openapi/content-cache/metrics_report.json
(CacheServerMetricsReport). Extra keys are allowed so new fields don't break ingest.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict


class ParentCache(BaseModel):
    model_config = ConfigDict(extra="allow")

    address: Optional[str] = None
    port: Optional[int] = None
    guid: Optional[str] = None
    healthy: Optional[bool] = None
    version: Optional[str] = None
    details: Optional[Any] = None  # spec says string; real caches send an object


class PeerCache(BaseModel):
    model_config = ConfigDict(extra="allow")

    address: Optional[str] = None
    port: Optional[int] = None
    guid: Optional[str] = None
    healthy: Optional[bool] = None
    friendly: Optional[bool] = None
    version: Optional[str] = None
    details: Optional[Any] = None  # spec says string; real caches send an object


class CacheServerMetricsReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    version: int
    reportDate: datetime
    creationDate: Optional[datetime] = None
    hostname: str
    hardware: str
    memorySize: Optional[int] = None
    hardwareUUID: Optional[str] = None
    serialNumber: Optional[str] = None
    buildVersion: Optional[str] = None
    connectedClients: Optional[int] = None
    uniqueClients: Optional[int] = None
    peakClients: Optional[int] = None
    numberOfCacheEntries: Optional[int] = None
    transactions: Optional[int] = None
    recentErrors: Optional[str] = None
    cpuLoad: Optional[float] = None
    reportPeriod: Optional[int] = None
    assetsLessThan10M: Optional[int] = None
    assetsFrom10to100M: Optional[int] = None
    assetsFrom100Mto1G: Optional[int] = None
    assetsMoreThan1G: Optional[int] = None
    averageAssetSizeInM: Optional[int] = None
    serverGUID: str
    registrationState: Optional[Literal[-1, 0, 1]] = None
    registrationStarted: Optional[datetime] = None
    registrationError: Optional[int] = None
    actualCacheUsed: Optional[int] = None
    startupStatus: Optional[bool] = None
    restrictedMedia: Optional[bool] = None
    tetheratorStatus: Optional[Literal[-1, 0, 1]] = None
    active: Optional[bool] = None
    activated: Optional[bool] = None
    cacheDetails: Optional[str] = None
    cacheFree: Optional[int] = None
    cacheLimit: Optional[int] = None
    cacheUsed: Optional[int] = None
    publicAddress: Optional[str] = None
    port: Optional[int] = None
    privateAddresses: Optional[str] = None
    parents: Optional[List[ParentCache]] = None
    peers: Optional[List[PeerCache]] = None
    personalCacheFree: Optional[int] = None
    personalCacheUsed: Optional[int] = None
    personalCacheLimit: Optional[int] = None
    allowPersonalCaching: Optional[bool] = None
    allowSharedCaching: Optional[bool] = None
    allowTetheredCaching: Optional[bool] = None
    listenRangesOnly: Optional[bool] = None
    localSubnetsOnly: Optional[bool] = None
    peerLocalSubnetsOnly: Optional[bool] = None
    listenRanges: Optional[str] = None
    parentSelectionPolicy: Optional[Literal['first-available', 'random', 'round-robin', 'sticky-available', 'url-path-hash']] = None
    period: Optional[int] = None
    bytesDropped: Optional[int] = None
    bytesFromCacheToChild: Optional[int] = None
    bytesFromCacheToClient: Optional[int] = None
    bytesFromCacheToPeer: Optional[int] = None
    bytesFromOriginToChild: Optional[int] = None
    bytesFromOriginToClient: Optional[int] = None
    bytesFromOriginToPeer: Optional[int] = None
    bytesFromParentToChild: Optional[int] = None
    bytesFromParentToClient: Optional[int] = None
    bytesFromParentToPeer: Optional[int] = None
    bytesFromPeerToChild: Optional[int] = None
    bytesFromPeerToClient: Optional[int] = None
    bytesImportedByHTTP: Optional[int] = None
    bytesImportedByXPC: Optional[int] = None
    bytesPurgedTotal: Optional[int] = None
    bytesPurgedYoungerThan1Day: Optional[int] = None
    bytesPurgedYoungerThan7Days: Optional[int] = None
    bytesPurgedYoungerThan30Days: Optional[int] = None
    importsByHTTP: Optional[int] = None
    importsByXPC: Optional[int] = None
    repliesFromCacheToChild: Optional[int] = None
    repliesFromCacheToClient: Optional[int] = None
    repliesFromCacheToPeer: Optional[int] = None
    repliesFromOriginToChild: Optional[int] = None
    repliesFromOriginToClient: Optional[int] = None
    repliesFromOriginToPeer: Optional[int] = None
    repliesFromParentToChild: Optional[int] = None
    repliesFromParentToClient: Optional[int] = None
    repliesFromParentToPeer: Optional[int] = None
    repliesFromPeerToChild: Optional[int] = None
    repliesFromPeerToClient: Optional[int] = None
    requestsFromChild: Optional[int] = None
    requestsFromClient: Optional[int] = None
    requestsFromPeer: Optional[int] = None
    requestsRejectedForNoSpace: Optional[int] = None
