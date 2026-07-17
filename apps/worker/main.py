from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal, cast

from apps.worker.composition import build_worker
from packages.civic_domain.models import MeetingId

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apps.worker.models import DailyRunResult
    from packages.civic_domain.models import PipelineRunSummary

type CommandName = Literal["ingest", "transcribe", "enrich", "aggregate", "index", "daily"]


@dataclass(frozen=True, slots=True)
class WorkerCommand:
    name: CommandName
    meeting_id: MeetingId | None = None
    start_date: date | None = None
    end_date: date | None = None
    limit: int | None = None


class _Arguments(argparse.Namespace):
    command: str | None
    meeting_id: str | None
    start_date: date | None
    end_date: date | None
    limit: int | None

    def __init__(self) -> None:
        super().__init__()
        self.command = None
        self.meeting_id = None
        self.start_date = None
        self.end_date = None
        self.limit = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="council-commons-worker",
        description="Run one typed Council Commons offline pipeline stage.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("ingest", help="discover and persist San Diego meetings")

    transcribe = subparsers.add_parser("transcribe", help="stage and transcribe recordings")
    _add_meeting_filter(transcribe)
    _add_limit(transcribe)
    enrich = subparsers.add_parser("enrich", help="extract canonical evidence-backed topics")
    _add_meeting_filter(enrich)
    _add_limit(enrich)
    aggregate = subparsers.add_parser("aggregate", help="persist date-scoped topic aggregates")
    _add_date_filters(aggregate)
    index = subparsers.add_parser("index", help="persist the embedded JSON search index")
    _add_meeting_filter(index)
    _add_limit(index)
    daily = subparsers.add_parser("daily", help="run every stage with failure isolation")
    _add_date_filters(daily)
    return parser


def parse_command(argv: Sequence[str] | None = None) -> WorkerCommand:
    namespace = build_parser().parse_args(
        list(argv) if argv is not None else None,
        namespace=_Arguments(),
    )
    command = namespace.command
    if command not in {"ingest", "transcribe", "enrich", "aggregate", "index", "daily"}:
        msg = "argparse returned an unsupported worker command"
        raise ValueError(msg)
    return WorkerCommand(
        name=cast("CommandName", command),
        meeting_id=MeetingId(namespace.meeting_id) if namespace.meeting_id is not None else None,
        start_date=namespace.start_date,
        end_date=namespace.end_date,
        limit=namespace.limit,
    )


def main(argv: Sequence[str] | None = None) -> int:
    command = parse_command(argv)
    with build_worker() as worker:
        result: PipelineRunSummary | DailyRunResult
        if command.name == "ingest":
            result = worker.ingest()
        elif command.name == "transcribe":
            result = worker.transcribe(meeting_id=command.meeting_id, limit=command.limit)
        elif command.name == "enrich":
            result = worker.enrich(meeting_id=command.meeting_id, limit=command.limit)
        elif command.name == "aggregate":
            result = worker.aggregate(
                start_date=command.start_date,
                end_date=command.end_date,
            )
        elif command.name == "index":
            result = worker.index(meeting_id=command.meeting_id, limit=command.limit)
        else:
            result = worker.daily(
                start_date=command.start_date,
                end_date=command.end_date,
            )
    sys.stdout.write(f"{result.model_dump_json()}\n")
    failed = result.failed
    return 1 if failed else 0


def _add_meeting_filter(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--meeting-id", help="process only one stable meeting identifier")


def _add_date_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--start-date", type=date.fromisoformat, help="inclusive ISO start date")
    parser.add_argument("--end-date", type=date.fromisoformat, help="inclusive ISO end date")


def _add_limit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=_positive_int, help="process at most N newest meetings")


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        msg = "limit must be positive"
        raise argparse.ArgumentTypeError(msg)
    return parsed


if __name__ == "__main__":
    raise SystemExit(main())
