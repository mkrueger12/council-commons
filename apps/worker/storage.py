from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from threading import RLock
from urllib.parse import quote

from packages.persistence.contracts import (
    ObjectKey,
    ObjectUri,
    StoredObject,
)
from packages.persistence.gcs import parse_gcs_uri, validate_bucket_name, validate_object_key

_LOCAL_BUCKET = "local-council-commons"


class LocalObjectStore:
    """File-backed object store that retains gs:// identities for local provider parity."""

    def __init__(self, root: Path, *, bucket: str = _LOCAL_BUCKET) -> None:
        self._root = root
        self._bucket = validate_bucket_name(bucket)
        self._lock = RLock()

    def put(
        self,
        key: ObjectKey,
        content: bytes,
        *,
        content_type: str | None = None,
    ) -> StoredObject:
        validated_key = validate_object_key(str(key))
        _validate_content_type(content_type)
        path = self._path_for_key(validated_key)
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=path.parent,
                    prefix=f".{path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary_file:
                    temporary_path = Path(temporary_file.name)
                    temporary_file.write(content)
                    temporary_file.flush()
                    os.fsync(temporary_file.fileno())
                temporary_path.replace(path)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
        return StoredObject(
            uri=self.uri_for(validated_key),
            key=validated_key,
            size_bytes=len(content),
            content_sha256=hashlib.sha256(content).hexdigest(),
            content_type=content_type,
        )

    def get(self, uri: ObjectUri) -> bytes:
        location = parse_gcs_uri(str(uri))
        if location.bucket != self._bucket:
            msg = "object URI belongs to a different local bucket"
            raise ValueError(msg)
        with self._lock:
            return self._path_for_key(location.key).read_bytes()

    def exists(self, uri: ObjectUri) -> bool:
        location = parse_gcs_uri(str(uri))
        if location.bucket != self._bucket:
            msg = "object URI belongs to a different local bucket"
            raise ValueError(msg)
        with self._lock:
            return self._path_for_key(location.key).is_file()

    def uri_for(self, key: ObjectKey) -> ObjectUri:
        validated_key = validate_object_key(str(key))
        encoded_key = quote(str(validated_key), safe="/-._~")
        return ObjectUri(f"gs://{self._bucket}/{encoded_key}")

    def _path_for_key(self, key: ObjectKey) -> Path:
        path = self._root.joinpath(*str(key).split("/"))
        if not path.is_relative_to(self._root):
            msg = "object key escaped the local object root"
            raise ValueError(msg)
        return path


def _validate_content_type(value: str | None) -> None:
    if value is not None and (not value or value != value.strip()):
        msg = "content_type must be non-empty and have no surrounding whitespace"
        raise ValueError(msg)
