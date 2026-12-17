"""Which AgentSuite job types are under the Reliability-controlled boundary."""

from __future__ import annotations

from aip.reliability.settings import reliability_settings

INTEGRATED_JOB_TYPES: frozenset[str] = frozenset(
    {
        "github.create_issue",
        "github.comment_issue",
        "gmail.send_email",
        "calendar.create_event",
    }
)

CONTRACT_VERSIONS: dict[str, str] = {
    # GitHub stays v4 (field set unchanged). Calendar and Gmail are v5 because
    # start/end and body are now part of the observed contract.
    "github.create_issue": "agentsuite/github.create_issue/v4",
    "github.comment_issue": "agentsuite/github.comment_issue/v4",
    "gmail.send_email": "agentsuite/gmail.send_email/v5",
    "calendar.create_event": "agentsuite/calendar.create_event/v5",
}

CONTRACT_FIELDS: dict[str, list[str]] = {
    "github.create_issue": ["receipt", "title", "repo", "operation"],
    "github.comment_issue": ["receipt", "body", "issue_number", "operation"],
    "gmail.send_email": ["receipt", "to", "subject", "operation", "body"],
    "calendar.create_event": ["receipt", "summary", "calendar_id", "operation", "start", "end"],
}


def configured_job_types() -> frozenset[str]:
    raw = (reliability_settings.reliability_job_types or "").strip()
    if not raw:
        return frozenset()
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    return frozenset(INTEGRATED_JOB_TYPES & wanted)


def is_integrated(job_type: str) -> bool:
    return job_type in configured_job_types()