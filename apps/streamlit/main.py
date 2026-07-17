from __future__ import annotations

from typing import TYPE_CHECKING

import streamlit as st

from apps.streamlit.client import ApiError, CivicApiClient
from apps.streamlit.presentation import (
    CORPUS_LIMITATION,
    SEARCH_REASON_EXPLANATIONS,
    format_attention,
    format_date_range,
    format_duration,
    format_timestamp_range,
    relevance_label,
    search_reason_label,
)
from apps.streamlit.routing import (
    Route,
    View,
    home_route,
    meeting_route,
    route_from_query,
    route_query,
    route_url,
    search_route,
    topic_route,
)
from apps.streamlit.styles import NEWSROOM_CSS
from packages.civic_domain.config import load_settings

if TYPE_CHECKING:
    from datetime import date

    from apps.streamlit.models import (
        Evidence,
        MeetingDetailResponse,
        SearchHit,
        TopicMeeting,
        TopicSummary,
    )


def main() -> None:
    st.set_page_config(
        page_title="Council Commons | San Diego civic newsroom",
        page_icon=":material/account_balance:",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(NEWSROOM_CSS, unsafe_allow_html=True)
    route = route_from_query(dict(st.query_params))
    client = _api_client()

    _render_masthead(route)
    try:
        if route.view is View.HOME:
            _render_home(client, route)
        elif route.view is View.TOPIC and route.topic is not None:
            _render_topic(client, route, route.topic)
        elif route.view is View.MEETING and route.meeting_id is not None:
            _render_meeting(client, route.meeting_id)
        elif route.view is View.SEARCH and route.query is not None:
            _render_search(client, route, route.query)
    except ApiError as exc:
        st.error(str(exc))
        st.link_button("Return to the front page", route_url(home_route_for(route)))

    _render_footer()


@st.cache_resource
def _api_client() -> CivicApiClient:
    return CivicApiClient.from_settings(load_settings())


def _render_masthead(route: Route) -> None:
    left, right = st.columns([3, 1], vertical_alignment="center")
    with left:
        st.caption("COUNCIL COMMONS  /  SAN DIEGO CIVIC RECORD")
    with right:
        st.link_button("Front page", route_url(home_route_for(route)), use_container_width=True)
    st.divider()


def _render_home(client: CivicApiClient, route: Route) -> None:
    st.title("What held the council's attention?")
    st.markdown(
        "An evidence-first reading of substantive discussion in recent San Diego City Council "
        "meetings. Follow each finding back to the words, timestamp, and public record."
    )
    st.info(CORPUS_LIMITATION)

    start_date, end_date = _render_date_controls(route)
    _render_search_form(start_date=start_date, end_date=end_date, key="home-search")

    response = client.top_topics(start_date=route.start_date, end_date=route.end_date)
    st.header("The five leading discussions")
    st.caption(
        f"EDITION: {format_date_range(response.start_date, response.end_date).upper()}  /  "
        f"{response.corpus_meeting_count} MEETINGS IN RANGE  /  "
        "ATTENTION REFLECTS ESTIMATED DURATION AND SUBSTANTIVE EVIDENCE SPANS"
    )
    if not response.topics:
        st.warning("No ranked topics are available for this date range yet.")
        return

    max_attention = max(topic.total_attention for topic in response.topics)
    _render_topic_card(response.topics[0], route, max_attention=max_attention, rank=1)
    if len(response.topics) > 1:
        columns = st.columns(2)
        for index, topic in enumerate(response.topics[1:], start=2):
            with columns[(index - 2) % 2]:
                _render_topic_card(topic, route, max_attention=max_attention, rank=index)


def _render_date_controls(route: Route) -> tuple[date, date]:
    st.subheader("Choose an edition")
    with st.form("date-range", border=False):
        first, second, action = st.columns([2, 2, 1], vertical_alignment="bottom")
        with first:
            start_date = st.date_input("From", value=route.start_date, max_value=route.end_date)
        with second:
            end_date = st.date_input("Through", value=route.end_date, min_value=start_date)
        with action:
            submitted = st.form_submit_button("Update edition", use_container_width=True)
    if submitted:
        _navigate(home_route(start_date=start_date, end_date=end_date))
    return start_date, end_date


def _render_search_form(*, start_date: date, end_date: date, key: str) -> None:
    st.subheader("Investigate a civic topic")
    st.caption("Search runs only when submitted and reads already-processed meeting evidence.")
    with st.form(key, border=False):
        query = st.text_input(
            "Topic or concept",
            placeholder="Try housing affordability, stormwater, or data centers",
        )
        submitted = st.form_submit_button("Search the record")
    cleaned_query = query.strip()
    if submitted and cleaned_query:
        _navigate(search_route(cleaned_query, start_date=start_date, end_date=end_date))
    if submitted and not cleaned_query:
        st.warning("Enter a topic or concept to search the record.")


def _render_topic_card(
    topic: TopicSummary,
    route: Route,
    *,
    max_attention: float,
    rank: int,
) -> None:
    with st.container(border=True):
        st.caption(f"{rank:02d}  /  TOP DISCUSSION")
        st.subheader(topic.canonical_topic)
        st.write(topic.description or "A neutral topic description is not available yet.")
        attention, duration, meetings = st.columns(3)
        attention.metric("Estimated attention", format_attention(topic.total_attention))
        duration.metric("Estimated discussion", format_duration(topic.total_duration_seconds))
        meetings.metric("Substantive meetings", topic.meeting_count)
        relative_attention = topic.total_attention / max_attention if max_attention else 0.0
        st.progress(relative_attention, text="Relative attention in this edition")
        st.link_button(
            "View discussions",
            route_url(
                topic_route(
                    topic.canonical_topic,
                    start_date=route.start_date,
                    end_date=route.end_date,
                )
            ),
            use_container_width=True,
        )


def _render_topic(client: CivicApiClient, route: Route, canonical_topic: str) -> None:
    detail = client.topic(
        canonical_topic,
        start_date=route.start_date,
        end_date=route.end_date,
    )
    st.caption("TOPIC FILE")
    st.title(detail.canonical_topic)
    st.write(detail.description or "A neutral topic description is not available yet.")
    first, second, third, fourth = st.columns(4)
    first.metric("Estimated attention", format_attention(detail.total_attention))
    second.metric("Estimated discussion", format_duration(detail.total_duration_seconds))
    third.metric("Substantive meetings", detail.meeting_count)
    fourth.metric("Date range", format_date_range(detail.start_date, detail.end_date))
    st.caption(
        "Attention is an inspectable estimate based mainly on discussion duration, with a bounded "
        "contribution from distinct evidence spans. It does not measure support or importance."
    )

    st.header("Meeting chronology")
    if not detail.meetings:
        st.warning("No meeting discussions are available for this topic and date range.")
        return
    for meeting in sorted(detail.meetings, key=lambda item: item.occurred_at):
        _render_topic_meeting(meeting, route)


def _render_topic_meeting(meeting: TopicMeeting, route: Route) -> None:
    with st.container(border=True):
        st.caption(
            f"{meeting.occurred_at:%B %-d, %Y}  /  {relevance_label(meeting.match_type).upper()}"
        )
        st.subheader(meeting.title)
        attention, duration = st.columns(2)
        attention.metric("Meeting attention", format_attention(meeting.attention_score))
        duration.metric(
            "Estimated discussion",
            format_duration(meeting.estimated_duration_seconds),
        )
        _render_evidence(meeting.evidence)
        links = st.columns(3)
        links[0].link_button("Original source", str(meeting.source_url), use_container_width=True)
        if meeting.recording_url is not None:
            links[1].link_button(
                "Open recording", str(meeting.recording_url), use_container_width=True
            )
        links[2].link_button(
            "Read full meeting",
            route_url(
                meeting_route(
                    meeting.meeting_id,
                    start_date=route.start_date,
                    end_date=route.end_date,
                )
            ),
            use_container_width=True,
        )


def _render_meeting(client: CivicApiClient, meeting_id: str) -> None:
    meeting = client.meeting(meeting_id)
    st.caption("MEETING RECORD")
    st.title(meeting.title)
    st.write(
        f"{meeting.city}, {meeting.state} / {meeting.governing_body} / "
        f"{meeting.occurred_at:%B %-d, %Y}"
    )
    source, recording, agenda, minutes = st.columns(4)
    source.link_button("View original source", str(meeting.source_url), use_container_width=True)
    if meeting.recording_url is not None:
        recording.link_button(
            "Watch original recording", str(meeting.recording_url), use_container_width=True
        )
    if meeting.agenda_url is not None:
        agenda.link_button("Read agenda", str(meeting.agenda_url), use_container_width=True)
    if meeting.minutes_url is not None:
        minutes.link_button("Read minutes", str(meeting.minutes_url), use_container_width=True)

    _render_meeting_topics(meeting)
    st.header("Transcript")
    st.caption(
        "The transcript is the analysis source of truth. Speaker labels may be approximate; "
        "use timestamps to verify wording against the recording."
    )
    if not meeting.transcript.segments:
        st.warning("A public transcript is not available for this meeting.")
    for segment in meeting.transcript.segments:
        with st.container():
            speaker = segment.speaker.label if segment.speaker is not None else "Unknown speaker"
            timestamp = format_timestamp_range(segment.start_seconds, segment.end_seconds)
            st.caption(f"{timestamp}  /  {speaker}")
            st.write(segment.text)
            st.divider()


def _render_meeting_topics(meeting: MeetingDetailResponse) -> None:
    st.header("Extracted topics")
    if not meeting.topics:
        st.warning("No substantive topics have been published for this meeting.")
        return
    for topic in sorted(meeting.topics, key=lambda item: item.attention_score, reverse=True):
        with st.expander(
            f"{topic.canonical_topic} / {format_attention(topic.attention_score)}",
            expanded=False,
        ):
            if topic.description is not None:
                st.write(topic.description)
            st.caption(f"Estimated discussion: {format_duration(topic.estimated_duration_seconds)}")
            _render_evidence(topic.evidence)


def _render_search(client: CivicApiClient, route: Route, query: str) -> None:
    response = client.search(query, start_date=route.start_date, end_date=route.end_date)
    start_date = response.start_date or route.start_date
    end_date = response.end_date or route.end_date
    st.caption("SEARCH FILE")
    st.title(f"Results for '{response.query}'")
    st.write(
        f"{response.total_matches} matching discussions in "
        f"{response.meeting_count} meetings across "
        f"{format_date_range(start_date, end_date)}."
    )
    _render_search_legend()
    _render_search_form(
        start_date=start_date,
        end_date=end_date,
        key="refine-search",
    )
    st.header("Evidence-backed matches")
    if not response.results:
        st.warning("No matching discussions were found in this edition of the council corpus.")
        return
    for hit in response.results:
        _render_search_hit(hit, route)


def _render_search_legend() -> None:
    with st.expander("How match reasons work", expanded=True):
        st.write(
            "Every result names one reason it was retrieved so direct evidence is not blurred "
            "together with broader semantic relationships."
        )
        for explanation in SEARCH_REASON_EXPLANATIONS.values():
            st.write(f"- {explanation}")


def _render_search_hit(hit: SearchHit, route: Route) -> None:
    with st.container(border=True):
        st.caption(
            f"{hit.occurred_at:%B %-d, %Y}  /  "
            f"{search_reason_label(hit.primary_match_reason).upper()}"
        )
        st.subheader(hit.canonical_topic)
        st.write(hit.title)
        st.info(SEARCH_REASON_EXPLANATIONS[hit.primary_match_reason])
        st.metric("Meeting attention", format_attention(hit.attention_score))
        _render_evidence(hit.evidence)
        links = st.columns(3)
        links[0].link_button("Original source", str(hit.source_url), use_container_width=True)
        if hit.recording_url is not None:
            links[1].link_button("Open recording", str(hit.recording_url), use_container_width=True)
        links[2].link_button(
            "Read full meeting",
            route_url(
                meeting_route(
                    hit.meeting_id,
                    start_date=route.start_date,
                    end_date=route.end_date,
                )
            ),
            use_container_width=True,
        )


def _render_evidence(evidence_items: tuple[Evidence, ...]) -> None:
    if not evidence_items:
        st.caption("No public evidence excerpt is available.")
        return
    with st.expander(f"Evidence excerpts ({len(evidence_items)})", expanded=True):
        for index, evidence in enumerate(evidence_items, start=1):
            st.caption(
                f"EXCERPT {index}  /  "
                f"{format_timestamp_range(evidence.start_seconds, evidence.end_seconds)}  /  "
                f"{relevance_label(evidence.relevance).upper()}"
            )
            st.write(evidence.excerpt)
            if evidence.recording_timestamp_url is not None:
                st.link_button(
                    "Open recording at excerpt",
                    str(evidence.recording_timestamp_url),
                )
            if index < len(evidence_items):
                st.divider()


def _render_footer() -> None:
    st.divider()
    st.caption("COUNCIL COMMONS  /  EVIDENCE BEFORE INTERPRETATION  /  UPDATED BY DAILY BATCH")
    st.write(CORPUS_LIMITATION)


def home_route_for(route: Route) -> Route:
    return home_route(start_date=route.start_date, end_date=route.end_date)


def _navigate(route: Route) -> None:
    st.query_params.clear()
    st.query_params.update(route_query(route))
    st.rerun()


if __name__ == "__main__":
    main()
