from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import dataclass
from typing import Protocol, cast
from urllib.parse import quote, unquote_to_bytes, urlsplit

from google.cloud import storage

from packages.persistence.contracts import ObjectKey, ObjectUri, StoredObject

_BUCKET_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]")
_CONTROL_CHARACTER_PATTERN = re.compile(r"[\x00-\x1f\x7f]")
_MAX_OBJECT_KEY_BYTES = 1024


class _BlobApi(Protocol):
    def upload_from_string(
        self,
        data: bytes,
        *,
        content_type: str,
        timeout: float,
    ) -> None: ...

    def download_as_bytes(self) -> bytes: ...

    def exists(self, *, client: _StorageClientApi) -> bool: ...


class _BucketApi(Protocol):
    def blob(self, blob_name: str) -> _BlobApi: ...


class _StorageClientApi(Protocol):
    def bucket(self, bucket_name: str) -> _BucketApi: ...


@dataclass(frozen=True, slots=True)
class GcsLocation:
    bucket: str
    key: ObjectKey


def validate_bucket_name(bucket: str) -> str:
    if _BUCKET_PATTERN.fullmatch(bucket) is None:
        msg = "GCS bucket name is invalid"
        raise ValueError(msg)
    if ".." in bucket or ".-" in bucket or "-." in bucket:
        msg = "GCS bucket name contains an ambiguous separator"
        raise ValueError(msg)
    try:
        ipaddress.ip_address(bucket)
    except ValueError:
        return bucket
    msg = "GCS bucket name must not be an IP address"
    raise ValueError(msg)


def validate_object_key(key: str) -> ObjectKey:
    if not key or key.startswith("/") or key.endswith("/"):
        msg = "object key must be a non-empty relative path"
        raise ValueError(msg)
    if len(key.encode()) > _MAX_OBJECT_KEY_BYTES:
        msg = "object key exceeds the GCS 1024-byte limit"
        raise ValueError(msg)
    if "\\" in key or _CONTROL_CHARACTER_PATTERN.search(key) is not None:
        msg = "object key contains an unsafe character"
        raise ValueError(msg)
    segments = key.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        msg = "object key contains an empty or traversal segment"
        raise ValueError(msg)
    return ObjectKey(key)


def parse_gcs_uri(uri: str) -> GcsLocation:
    try:
        parsed = urlsplit(uri)
    except ValueError as error:
        msg = "GCS URI is malformed"
        raise ValueError(msg) from error
    if parsed.scheme != "gs" or not parsed.netloc:
        msg = "object URI must use gs:// with a bucket"
        raise ValueError(msg)
    if parsed.query or parsed.fragment or not parsed.path.startswith("/"):
        msg = "GCS URI must not contain query or fragment data"
        raise ValueError(msg)
    bucket = validate_bucket_name(parsed.netloc)
    try:
        decoded_key = unquote_to_bytes(parsed.path[1:]).decode("utf-8")
    except UnicodeDecodeError as error:
        msg = "GCS URI key must contain valid UTF-8"
        raise ValueError(msg) from error
    key = validate_object_key(decoded_key)
    canonical_path = quote(str(key), safe="/-._~")
    if canonical_path != parsed.path[1:]:
        msg = "GCS URI key must use canonical percent encoding"
        raise ValueError(msg)
    return GcsLocation(bucket=bucket, key=key)


class GCSObjectStore:
    """Google Cloud Storage adapter that exposes only vendor-neutral values."""

    def __init__(
        self,
        *,
        bucket: str,
        project: str | None = None,
        upload_timeout_seconds: float = 600.0,
    ) -> None:
        if upload_timeout_seconds <= 0:
            msg = "GCS upload timeout must be positive"
            raise ValueError(msg)
        self._bucket = validate_bucket_name(bucket)
        self._project = project
        self._upload_timeout_seconds = upload_timeout_seconds
        self._client_instance: _StorageClientApi | None = None

    def put(
        self, key: ObjectKey, content: bytes, *, content_type: str | None = None
    ) -> StoredObject:
        validated_key = validate_object_key(str(key))
        if content_type is not None and (not content_type or content_type != content_type.strip()):
            msg = "content_type must be non-empty and have no surrounding whitespace"
            raise ValueError(msg)
        blob = self._blob(validated_key)
        blob.upload_from_string(
            content,
            content_type=content_type or "application/octet-stream",
            timeout=self._upload_timeout_seconds,
        )
        return StoredObject(
            uri=self.uri_for(validated_key),
            key=validated_key,
            size_bytes=len(content),
            content_sha256=hashlib.sha256(content).hexdigest(),
            content_type=content_type,
        )

    def get(self, uri: ObjectUri) -> bytes:
        location = self._location_for(uri)
        return self._blob(location.key).download_as_bytes()

    def exists(self, uri: ObjectUri) -> bool:
        location = self._location_for(uri)
        return self._blob(location.key).exists(client=self._client())

    def uri_for(self, key: ObjectKey) -> ObjectUri:
        validated_key = validate_object_key(str(key))
        encoded_key = quote(str(validated_key), safe="/-._~")
        return ObjectUri(f"gs://{self._bucket}/{encoded_key}")

    def _location_for(self, uri: ObjectUri) -> GcsLocation:
        location = parse_gcs_uri(str(uri))
        if location.bucket != self._bucket:
            msg = "object URI belongs to a different bucket"
            raise ValueError(msg)
        return location

    def _client(self) -> _StorageClientApi:
        if self._client_instance is None:
            vendor_client = storage.Client(project=self._project)
            self._client_instance = cast("_StorageClientApi", vendor_client)
        return self._client_instance

    def _blob(self, key: ObjectKey) -> _BlobApi:
        return self._client().bucket(self._bucket).blob(str(key))
