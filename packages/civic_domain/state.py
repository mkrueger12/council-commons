from packages.civic_domain.models import ProcessingStatus


class InvalidStateTransitionError(ValueError):
    pass


_TRANSITIONS: dict[ProcessingStatus, frozenset[ProcessingStatus]] = {
    ProcessingStatus.DISCOVERED: frozenset(
        {ProcessingStatus.METADATA_FETCHED, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.METADATA_FETCHED: frozenset(
        {ProcessingStatus.RECORDING_AVAILABLE, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.RECORDING_AVAILABLE: frozenset(
        {ProcessingStatus.TRANSCRIPTION_PENDING, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.TRANSCRIPTION_PENDING: frozenset(
        {ProcessingStatus.TRANSCRIBED, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.TRANSCRIBED: frozenset(
        {ProcessingStatus.ENRICHMENT_PENDING, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.ENRICHMENT_PENDING: frozenset(
        {ProcessingStatus.ENRICHED, ProcessingStatus.FAILED}
    ),
    ProcessingStatus.ENRICHED: frozenset({ProcessingStatus.AGGREGATED, ProcessingStatus.FAILED}),
    ProcessingStatus.AGGREGATED: frozenset({ProcessingStatus.FAILED}),
    ProcessingStatus.FAILED: frozenset(
        {
            ProcessingStatus.DISCOVERED,
            ProcessingStatus.METADATA_FETCHED,
            ProcessingStatus.RECORDING_AVAILABLE,
            ProcessingStatus.TRANSCRIPTION_PENDING,
            ProcessingStatus.TRANSCRIBED,
            ProcessingStatus.ENRICHMENT_PENDING,
            ProcessingStatus.ENRICHED,
        }
    ),
}


def transition(current: ProcessingStatus, target: ProcessingStatus) -> ProcessingStatus:
    if current == target:
        return current
    if target not in _TRANSITIONS[current]:
        msg = f"invalid processing transition: {current.value} -> {target.value}"
        raise InvalidStateTransitionError(msg)
    return target
