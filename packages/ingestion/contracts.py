from __future__ import annotations

from datetime import datetime  # noqa: TC003 - Pydantic resolves this runtime annotation.
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, model_validator

from packages.civic_domain.models import (  # noqa: TC001 - Pydantic resolves these at runtime.
    Meeting,
    MeetingId,
    ProcessingFailure,
)

_NO_KNOWN_MEETINGS: frozenset[MeetingId] = frozenset()


class MeetingDiscoveryResult(BaseModel):
    """Validated output from one meeting source discovery pass."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    meetings: tuple[Meeting, ...]
    failures: tuple[ProcessingFailure, ...] = ()
    observed_at: datetime

    @model_validator(mode="after")
    def require_timezone(self) -> MeetingDiscoveryResult:
        if self.observed_at.tzinfo is None:
            msg = "observed_at must be timezone-aware"
            raise ValueError(msg)
        return self


@runtime_checkable
class MeetingSourceAdapter(Protocol):
    """Reusable boundary for deterministic meeting source discovery."""

    @property
    def adapter_name(self) -> str: ...

    def discover(
        self,
        *,
        observed_at: datetime | None = None,
        known_meeting_ids: frozenset[MeetingId] = _NO_KNOWN_MEETINGS,
    ) -> MeetingDiscoveryResult: ...
