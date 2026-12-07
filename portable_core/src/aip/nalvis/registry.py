"""Which AgentSuite job types are under the Nalvis-controlled boundary."""

from __future__ import annotations

from aip.nalvis.settings import nalvis_settings

INTEGRATED_JOB_TYPES: frozenset[str] = frozenset(
    {
        "github.create_issue",
        "github.comment_issue",
        "gmail.send_email",
        "calendar.create_event",
    }
)

CONTRACT_VERSIONS: dict[str, str] = {
    # v2: live observe adapters + raw connector repo normalization (binding manifest bump).
    "github.create_issue": "agentsuite/github.create_issue/v2",
    "github.comment_issue": "agentsuite/github.comment_issue/v2",
    "gmail.send_email": "agentsuite/gmail.send_email/v2",
    "calendar.create_event": "agentsuite/calendar.create_event/v2",
}

CONTRACT_FIELDS: dict[str, list[str]] = {
    "github.create_issue": ["receipt", "title", "repo", "operation"],
    "github.comment_issue": ["receipt", "body", "issue_number", "operation"],
    "gmail.send_email": ["receipt", "to", "subject", "operation"],
    "calendar.create_event": ["receipt", "summary", "calendar_id", "operation"],
}


def configured_job_types() -> frozenset[str]:
    raw = (nalvis_settings.nalvis_job_types or "").strip()
    if not raw:
        return frozenset()
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    return frozenset(INTEGRATED_JOB_TYPES & wanted)


def is_integrated(job_type: str) -> bool:
    return job_type in configured_job_types()