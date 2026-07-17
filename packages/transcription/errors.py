class TranscriptionError(RuntimeError):
    """Base error for transcription failures."""


class InvalidTranscriptionResultError(TranscriptionError):
    """Raised when a provider violates the internal transcription contract."""


class MalformedTranscriptionResponseError(TranscriptionError):
    """Raised when a provider response cannot form a trustworthy transcript."""


class TranscriptionProviderError(TranscriptionError):
    """Raised when the transcription provider reports a processing failure."""
