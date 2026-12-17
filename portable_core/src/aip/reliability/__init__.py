"""AgentSuite reliability layer.

The claim/observe engine is imported only from this package.
"""

from aip.reliability.operation_id import ensure_business_operation_id, resolve_business_operation_id
from aip.reliability.registry import INTEGRATED_JOB_TYPES

try:
    from aip.reliability.controlled import execute_via_reliability, is_reliability_job_type
except ImportError:  # wheel extra not installed

    def execute_via_reliability(*_args: object, **_kwargs: object) -> dict:
        raise ImportError("install the reliability extra to execute claim/observe jobs")

    def is_reliability_job_type(_job_type: str) -> bool:
        return False

__all__ = [
    "INTEGRATED_JOB_TYPES",
    "ensure_business_operation_id",
    "execute_via_reliability",
    "is_reliability_job_type",
    "resolve_business_operation_id",
]
