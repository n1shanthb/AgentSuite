"""Integration readiness — never claim live Synapse without E2E."""

from __future__ import annotations

from enum import Enum


class IntegrationReadiness(str, Enum):
    """Operational honesty for Synapse integration.

    ``E2E_VERIFIED`` is the only state that may be presented as live org knowledge.
    """

    CONTRACT_APPROVED = "contract_approved"
    FIXTURE_ONLY = "fixture_only"
    LEGACY_ADAPTER = "legacy_adapter"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"
    E2E_VERIFIED = "e2e_verified"


def allows_production_knowledge(status: IntegrationReadiness) -> bool:
    return status is IntegrationReadiness.E2E_VERIFIED
