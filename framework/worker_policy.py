"""Resource policy for newly generated solver workflows."""
from supervisor import elapsed_targets, finish_allowance


def search_cutoff(seconds):
    """The supervisor's initial search deadline, measured from the parent start."""
    if seconds is None or seconds <= 0:
        return None
    return round(elapsed_targets(seconds)[0] - finish_allowance(seconds, 0.0), 2)


def policy(seconds):
    """Return the default allocation. No overlap exceptions are qualified."""
    if seconds is None:
        reason = "The budget class is unknown."
    elif seconds <= 10:
        reason = "The 10-second class omits a second solver."
    else:
        reason = "No concurrent exception is qualified for this model, budget, package combination and resource envelope."
    return {
        "active_processes": 1,
        "native_workers": 1,
        "second_process_reason": reason,
        "latest_search_cutoff_from_start_s": search_cutoff(seconds),
        "instruction": (
            "Publish a checked answer early. Use the supervisor's actual search deadline and call "
            "remaining_time() before every phase, including imports, translation, worker startup, "
            "handoff and publication. Reserve time for validation. Account for all threads and memory "
            "across the supervisor and workers within two vCPUs and 4 GB. Use one search thread in one "
            "active search process. Run CP and HiGHS in separate processes if both are needed, "
            "waiting for the first to exit before starting the next. Compare unrounded checked scores."
        ),
    }


def alternative(declared, seconds, confidence, package, pins, solver, scope, basis, detail="", *, min_seconds=60,
                in_process=False):
    """Explain whether an external phase may be used after checking the floor.

    An in-process phase runs before the kernel in the same search process, so the
    rule that omits a second solver in the 10-second class does not apply to it.
    """
    if seconds is None or (seconds <= 10 and not in_process):
        return f" {solver} omitted. " + policy(seconds)["second_process_reason"]
    if seconds < min_seconds:
        return f" {solver} omitted because the comparison starts at {min_seconds} seconds."
    if confidence != "high":
        return f" {solver} omitted because the model match is uncertain."
    if declared.get(package) not in pins:
        return f" {solver} omitted because the request lacks a qualified {package} pin."
    return (
        f" For {scope}, {solver} is eligible for a bounded sequential phase. {basis} "
        "Use it only if the formulation preserves every active constraint, objective and unit, "
        "and the remaining time covers model construction, solving, decoding and validation. "
        "Keep the better checked answer. "
        + ("" if in_process else policy(seconds)["second_process_reason"]) + detail
    )
