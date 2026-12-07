"""Which AgentSuite job types are under the Nalvis-controlled boundary."""

from __future__ import annotations

from aip.nalvis.settings import nalvis_settings

# Pilot order: create_issue first; comment_issue for downstream dependency demo.
INTEGRATED_JOB_TYPES: frozenset[str] = frozenset(
    {
        "github.create_issue",
        "github.comment_issue",
    }
)

CONTRACT_VERSIONS: dict[str, str] = {
    "github.create_issue": "agentsuite/github.create_issue/v1",
    "github.comment_issue": "agentsuite/github.comment_issue/v1",
}

# Effect fields independently observed (not just resource existence).
CONTRACT_FIELDS: dict[str, list[str]] = {
    "github.create_issue": ["receipt", "title", "repo", "operation"],
    "github.comment_issue": ["receipt", "body", "issue_number", "operation"],
}


def configured_job_types() -> frozenset[str]:
    raw = (nalvis_settings.nalvis_job_types or "").strip()
    if not raw:
        return frozenset()
    wanted = {part.strip() for part in raw.split(",") if part.strip()}
    return frozenset(INTEGRATED_JOB_TYPES & wanted)


def is_integrated(job_type: str) -> bool:
    return job_type in configured_job_types()
