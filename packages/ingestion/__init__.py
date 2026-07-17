"""Meeting source discovery and ingestion adapters."""

from packages.ingestion.contracts import MeetingDiscoveryResult, MeetingSourceAdapter
from packages.ingestion.granicus import SanDiegoGranicusAdapter
from packages.ingestion.media import (
    GRANICUS_MEDIA_HOSTS,
    AcquiredMedia,
    InvalidMediaContentError,
    MediaAcquisitionError,
    MediaDownloadConfig,
    MediaDownloader,
    MediaDownloadRequest,
    MediaHttpStatusError,
    MediaProbeObservation,
    MediaProbeRequest,
    MediaProbeResult,
    MediaResponseTooLargeError,
    SecureMediaDownloader,
    UnsafeMediaUrlError,
    acquired_media_uri,
    media_object_key,
)
from packages.ingestion.source_client import SourceClientConfig, SourceHttpClient

__all__ = [
    "GRANICUS_MEDIA_HOSTS",
    "AcquiredMedia",
    "InvalidMediaContentError",
    "MediaAcquisitionError",
    "MediaDownloadConfig",
    "MediaDownloadRequest",
    "MediaDownloader",
    "MediaHttpStatusError",
    "MediaProbeObservation",
    "MediaProbeRequest",
    "MediaProbeResult",
    "MediaResponseTooLargeError",
    "MeetingDiscoveryResult",
    "MeetingSourceAdapter",
    "SanDiegoGranicusAdapter",
    "SecureMediaDownloader",
    "SourceClientConfig",
    "SourceHttpClient",
    "UnsafeMediaUrlError",
    "acquired_media_uri",
    "media_object_key",
]
