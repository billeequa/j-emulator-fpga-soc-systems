"""Structured acceptance-test record helper for SPEC.md §11 (A01–A13)."""


def record(spec_id, *, configuration, expected, observed, status, limitations=()):
    """Validate and return a structured acceptance-test result entry.

    status must be one of:
      - 'passed': requirement fully satisfied by the executable check.
      - 'partial': core behavior verified; documented limitations remain for later milestones.
      - 'blocked': requirement explicitly blocked on scheduled future milestone work.
    """
    if status not in ("passed", "partial", "blocked"):
        raise ValueError(f"Invalid acceptance status {status!r}")
    if status != "passed" and not limitations:
        raise ValueError(f"{spec_id}: non-passing status must document explicit limitations/blockers")
    return {
        "spec_id": spec_id,
        "configuration": configuration,
        "expected": expected,
        "observed": observed,
        "status": status,
        "limitations": list(limitations),
    }
