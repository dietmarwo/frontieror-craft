"""Build-time timing profiles for standalone wrappers."""

from supervisor import elapsed_targets as _default_elapsed_targets

CONSERVATIVE_10S = "conservative_10s"
_CONSERVATIVE_TARGETS = (5.75, 7.25)


def validate_timing_profile(profile):
    if profile is not None and profile != CONSERVATIVE_10S:
        raise ValueError(f"Unknown timing profile {profile!r}")
    return profile


def elapsed_targets(limit, profile=None):
    """Compute soft and hard elapsed limits for framework-side validation."""
    if validate_timing_profile(profile) == CONSERVATIVE_10S and limit == 10:
        return _CONSERVATIVE_TARGETS
    return _default_elapsed_targets(limit)


def render_supervisor(runtime, profile):
    if validate_timing_profile(profile) is None:
        return runtime
    # Keep existing standard wrapper bytes unchanged, including historical hashes.
    original = "    soft_margin, hard_margin = _margins(limit)\n"
    if runtime.count(original) != 1:
        raise ValueError("Could not set elapsed targets in the supervisor")
    soft, hard = _CONSERVATIVE_TARGETS
    selected = f"    if limit == 10:\n        return {soft}, {hard}\n"
    return runtime.replace(original, selected + original)
