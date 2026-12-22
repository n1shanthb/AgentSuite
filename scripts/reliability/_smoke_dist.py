#!/usr/bin/env python3
import asyncio
import json
import os
import time

os.environ["NALVIS_ENABLED"] = "true"
os.environ["NALVIS_MODE"] = "sandbox"

from aip.nalvis.distributed_scenarios import (
    scenario_d03_crash_after_commit,
    scenario_d05_cross_run_identity,
    scenario_d08_verify_unavailable,
    scenario_d10_dependency,
    scenario_d11_unauthorized,
)


async def main() -> None:
    for name, fn, reps in [
        ("D08", scenario_d08_verify_unavailable, 1),
        ("D11", scenario_d11_unauthorized, 1),
        ("D10", scenario_d10_dependency, 1),
        ("D05", scenario_d05_cross_run_identity, 1),
        ("D03", scenario_d03_crash_after_commit, 1),
    ]:
        t0 = time.monotonic()
        try:
            r = await asyncio.wait_for(fn(repetitions=reps), timeout=180)
            print(
                name,
                "dup",
                r.confirmed_duplicate_writes,
                "false",
                r.confirmed_false_success,
                "legit",
                r.legitimate_successes,
                "unres",
                r.unresolved,
                "sec",
                round(time.monotonic() - t0, 2),
                flush=True,
            )
            print(json.dumps(r.observations[0], indent=2, default=str)[:700], flush=True)
        except Exception as e:  # noqa: BLE001
            print(name, "FAILED", type(e).__name__, e, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
