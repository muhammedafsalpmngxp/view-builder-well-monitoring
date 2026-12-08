"""finalize (code, design 8.9): picks the best attempt, decides VERIFIED, writes out/<run-id>/."""
from __future__ import annotations

from sqlviewbuilder import log
from sqlviewbuilder.checks.model import FAIL, fails
from sqlviewbuilder.nodes.common import SERIOUS, Deps, all_checks, review_passed


def pick_best(attempts: list[dict]) -> int:
    """Index of the best attempt, -1 when there is none. An attempt with queries beats one without; SQL the validator
    accepted beats SQL it refused; then the fewest FAILs, a verifier pass, the fewest high and medium issues, and
    the latest."""
    if not attempts:
        return -1

    def key(i: int):
        a = attempts[i]
        review = a.get("review") or {}
        refused = any(c.get("status") == FAIL for c in a.get("validation", []))
        serious = sum(1 for x in review.get("issues", []) if x.get("severity") in SERIOUS)
        return (bool(a.get("queries")), not refused, -len(fails(all_checks(a))), review_passed(review), -serious, i)

    return max(range(len(attempts)), key=key)


def run(state: dict, deps: Deps) -> dict:
    attempts = state.get("attempts", [])
    best = pick_best(attempts)
    chosen = attempts[best] if best >= 0 else {}
    verified = (bool(chosen.get("queries")) and not fails(all_checks(chosen))
                and review_passed(chosen.get("review") or {}) and not state.get("no_run"))
    update = {"best": best, "verified": verified, "attempt_open": False,
              "usage": dict(getattr(deps.llm, "usage", {}) or {}), "out_dir": ""}
    if deps.write is not None:
        update["out_dir"] = deps.write({**state, **update})
    reason = state.get("stop_reason", "")
    why = state.get("error") or reason
    log.panel("VERIFIED" if verified else "NOT VERIFIED",
              f"stop: {reason}\nbest attempt: {best + 1 if best >= 0 else '-'} of {len(attempts)}"
              + (f"\n{why}" if why and why != reason else "")
              + (f"\nfiles: {update['out_dir']}" if update["out_dir"] else ""),
              "green" if verified else "red")
    update["_summary"] = f"{'VERIFIED' if verified else 'NOT VERIFIED'} · stop: {reason} · best attempt {best + 1}"
    update["_status"] = "ok" if verified else "stop"
    return update
