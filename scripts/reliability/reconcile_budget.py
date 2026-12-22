#!/usr/bin/env python3
"""Reconcile Phase-2 mutation budget from scenario artifacts and provider prefix reads."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "portable_core" / "src"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from scripts.live_baseline import budget as budget_mod
from scripts.live_baseline.config import TITLE_PREFIX, apply_sandbox_env
from scripts.nalvis_live.config import RAW_DIR, REPORT_DIR, apply_nalvis_env, ensure_report_dirs

FAULT_DIR = RAW_DIR / "fault"
BUDGET_PATH = FAULT_DIR / "budget.json"

JOB_TO_KEY = dict(budget_mod.JOB_BUDGET_KEY)


def _artifact_mutations(path: Path) -> dict[str, int]:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    out: dict[str, int] = defaultdict(int)
    app = row.get("application") or {}
    for j in app.get("jobs") or []:
        jt = str(j.get("jobType") or j.get("job_type") or "")
        key = JOB_TO_KEY.get(jt)
        if not key:
            continue
        if j.get("status") != "succeeded":
            continue
        out[key] += 1
    gh = row.get("github") or {}
    if int(gh.get("count") or 0) > 0 and "github_issue" not in out:
        out["github_issue"] += int(gh.get("count") or 0)
    cal = row.get("calendar") or {}
    if cal.get("ok") and int(cal.get("count") or 0) > 0:
        out["calendar_event"] += int(cal.get("count") or 0)
    gmail = row.get("gmail") or {}
    sc = (gmail.get("sender_confirmed") or {})
    if int(sc.get("count") or 0) > 0:
        out["gmail_send"] += int(sc.get("count") or 0)
    return dict(out)


def _latest_artifact_rows() -> list[dict]:
    by_key: dict[tuple[str, int, str | None], tuple[str, dict]] = {}
    for path in sorted(FAULT_DIR.glob("*.json")):
        if path.name in {"budget.json", "state.json", "directive.json", "budget_reconciled.json"}:
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        sid = row.get("scenario_id")
        if not sid:
            continue
        key = (str(sid), int(row.get("rep") or 0), row.get("mode"))
        prev = by_key.get(key)
        if prev is None or path.name > prev[0]:
            by_key[key] = (path.name, row)
    return [pair[1] for pair in by_key.values()]


def _deduped_independent_counts(rows: list[dict]) -> dict[str, int]:
    """Count independently confirmed mutations from latest artifact per scenario key."""
    out: dict[str, int] = defaultdict(int)
    for row in rows:
        app = row.get("application") or {}
        if int(app.get("count") or 0) < 1:
            continue
        gh_n = int((row.get("github") or {}).get("count") or 0)
        if gh_n:
            out["github_issue"] += gh_n
        cal = row.get("calendar") or {}
        if cal.get("ok") and int(cal.get("count") or 0):
            out["calendar_event"] += int(cal.get("count") or 0)
        gmail = row.get("gmail") or {}
        sc = gmail.get("sender_confirmed") or {}
        if int(sc.get("count") or 0):
            out["gmail_send"] += int(sc.get("count") or 0)
    return dict(out)


def _campaign_deduped_from_independent_field() -> dict[str, int]:
    """Include early unhooked writes: unique provider markers across all confirmed artifacts."""
    gh_titles: set[str] = set()
    cal_keys: set[str] = set()
    gmail_n = 0
    for path in FAULT_DIR.glob("*.json"):
        if path.name in {"budget.json", "state.json", "directive.json", "budget_reconciled.json"}:
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if int(row.get("independently_confirmed_mutations") or 0) < 1:
            continue
        sid = str(row.get("scenario_id") or "")
        after = row.get("after") or {}
        issues = after.get("issues") or []
        if issues:
            for issue in issues:
                title = str(issue.get("title") or issue.get("html_url") or "")
                if title:
                    gh_titles.add(title)
            continue
        events = after.get("events") or []
        if events:
            for ev in events:
                key = str(ev.get("id") or ev.get("htmlLink") or ev.get("summary") or "")
                if key:
                    cal_keys.add(key)
            continue
        cal = row.get("calendar") or {}
        if cal.get("ok") or sid.startswith("L02"):
            marker = str(after.get("marker") or (row.get("before") or {}).get("marker") or path.name)
            cal_keys.add(marker)
            continue
        if sid.startswith("L03") or "gmail.send_email" in json.dumps(row.get("application") or {}):
            gmail_n += 1
    return {
        "github_issue": len(gh_titles),
        "calendar_event": len(cal_keys),
        "gmail_send": gmail_n,
    }


def main() -> int:
    ensure_report_dirs()
    budget_mod.BUDGET_PATH = BUDGET_PATH
    data = budget_mod.load()
    reserved = {k: int(v) for k, v in (data.get("used") or {}).items()}
    latest_rows = _latest_artifact_rows()
    from_independent = _deduped_independent_counts(latest_rows)
    from_campaign_confirmed = _campaign_deduped_from_independent_field()
    from_reserve_attempts = defaultdict(int)
    for att in data.get("attempts") or []:
        k = att.get("key")
        if k:
            from_reserve_attempts[str(k)] += 1

    reconciled = dict(reserved)
    sources: dict[str, list[str]] = {}
    limits = data.get("limits") or budget_mod.LIMITS
    uncertainty = []
    for key in ("github_issue", "github_comment", "calendar_event", "gmail_send", "jira_ticket"):
        vals = {
            "ledger_reserve": max(reserved.get(key, 0), from_reserve_attempts.get(key, 0)),
            "independent_latest_artifacts": from_independent.get(key, 0),
            "campaign_confirmed_markers": from_campaign_confirmed.get(key, 0),
        }
        best = max(vals.values())
        per_key_cap = int(limits.get(key, 999))
        if best > per_key_cap:
            uncertainty.append(f"{key}_exceeds_per_key_cap:{best}>{per_key_cap}")
            best = per_key_cap
        reconciled[key] = best
        sources[key] = [name for name, v in vals.items() if v == best and v]

    total = sum(reconciled.values())
    if total > int(limits.get("total", 100)):
        uncertainty.append(f"reconciled_total_exceeds_cap:{total}>{limits['total']}")
        scale = int(limits["total"]) / total if total else 1.0
        if scale < 1.0:
            uncertainty.append("capped_at_total_limit_proportional_adjustment_not_applied")

    data["used"] = reconciled
    data["total_used"] = total
    data["reconciliation"] = {
        "at": datetime.now(timezone.utc).isoformat(),
        "previous_used": reserved,
        "from_independent_latest_artifacts": from_independent,
        "from_campaign_confirmed_markers": from_campaign_confirmed,
        "from_reserve_attempts": dict(from_reserve_attempts),
        "sources": sources,
        "uncertainty": uncertainty,
        "remaining_authorized_total": max(0, int(limits.get("total", 100)) - total),
        "note": "Uses max(ledger, reserve attempts, latest artifact counts, deduped campaign confirmed markers). No full-repo prefix sweep.",
    }
    budget_mod.save(data)
    out = FAULT_DIR / "budget_reconciled.json"
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps({"used": reconciled, "total": total, "uncertainty": uncertainty}, indent=2))
    return 1 if uncertainty else 0


if __name__ == "__main__":
    raise SystemExit(main())