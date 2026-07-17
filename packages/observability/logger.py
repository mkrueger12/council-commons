from __future__ import annotations

import json
import re
from time import monotonic
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from packages.observability.events import PipelineEvent

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_PATTERN = re.compile(
    r"^(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|"
    r"password|passwd|secret|client[_-]?secret|credentials?)$",
    re.IGNORECASE,
)
_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)(\b(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"id[_-]?token|password|passwd|secret|client[_-]?secret|credentials?)\b"
    r"[\"']?\s*[:=]\s*)(?:[\"'][^\"']*[\"']|[^\s,;&}]+)"
)
_AUTHORIZATION_PATTERN = re.compile(r"(?i)\b(Bearer|Basic)\s+[^\s,;]+")
_URL_CREDENTIAL_PATTERN = re.compile(r"(?i)(https?://)[^/@\s]+@")
_GOOGLE_API_KEY_PATTERN = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?-----END [^-\n]*PRIVATE KEY-----",
    re.DOTALL,
)

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


class TextSink(Protocol):
    def write(self, value: str, /) -> object: ...


class MonotonicClock(Protocol):
    def __call__(self) -> float: ...


class OperationTimer:
    """Explicit monotonic timer with an injectable clock and no global state."""

    def __init__(self, clock: MonotonicClock = monotonic) -> None:
        self._clock = clock
        self._started_at = clock()

    def elapsed_seconds(self) -> float:
        elapsed = self._clock() - self._started_at
        if elapsed < 0.0:
            msg = "monotonic clock moved backwards"
            raise RuntimeError(msg)
        return elapsed


class StructuredJsonLogger:
    """Writes one deterministic, redacted JSON object per explicitly emitted event."""

    def __init__(self, sink: TextSink) -> None:
        self._sink = sink

    def emit(self, event: PipelineEvent) -> str:
        serialized = event_to_json(event)
        self._sink.write(f"{serialized}\n")
        return serialized


def redact_secrets(value: str) -> str:
    redacted = _PRIVATE_KEY_PATTERN.sub(REDACTED, value)
    redacted = _AUTHORIZATION_PATTERN.sub(lambda match: f"{match.group(1)} {REDACTED}", redacted)
    redacted = _URL_CREDENTIAL_PATTERN.sub(lambda match: f"{match.group(1)}{REDACTED}@", redacted)
    redacted = _SECRET_ASSIGNMENT_PATTERN.sub(lambda match: f"{match.group(1)}{REDACTED}", redacted)
    redacted = _GOOGLE_API_KEY_PATTERN.sub(REDACTED, redacted)
    return _JWT_PATTERN.sub(REDACTED, redacted)


def event_to_json(event: PipelineEvent) -> str:
    """Serialize an event with sorted keys after recursively redacting its values."""
    payload = cast("JsonObject", json.loads(event.model_dump_json(exclude_none=True)))
    redacted = _redact_object(payload)
    return json.dumps(
        redacted,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _redact_object(value: JsonObject) -> JsonObject:
    return {key: _redact_value(item, key=key) for key, item in value.items()}


def _redact_value(value: JsonValue, *, key: str | None = None) -> JsonValue:
    if key is not None and _SENSITIVE_KEY_PATTERN.fullmatch(key) is not None:
        return REDACTED
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return _redact_object(value)
    return value
