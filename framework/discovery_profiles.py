"""Resolve named host settings and role-specific review adapters before a run."""
from pathlib import Path
import sys

from discovery_reviews import ROLES


def resolve(config, profiles, name):
    if not isinstance(profiles, dict) or name not in profiles:
        raise ValueError(f"unknown discovery profile {name!r}")
    settings = profiles[name]
    allowed = {"review_command", "implement_command", "review_workers", "discovery_model",
               "discovery_effort", "implementation_model", "implementation_effort",
               "roles", "host_cpus", "job_mib", "timeout"}
    if not isinstance(settings, dict) or set(settings) - allowed:
        raise ValueError("unknown profile fields or invalid profile")
    cfg = dict(config, **settings, profile=name)
    bridge = str(Path(__file__).resolve().with_name("discovery_cli.py"))

    def expand(command):
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("expected command argument list")
        tokens = {"{python}": sys.executable, "{bridge}": bridge}
        return [tokens.get(token, token) for token in command]

    for key in ("review_command", "implement_command"):
        if key in cfg:
            cfg[key] = expand(cfg[key])
    roles = cfg.get("roles", {})
    if not isinstance(roles, dict) or set(roles) - set(ROLES):
        raise ValueError("unknown review role")
    cfg["roles"] = {}
    for role, raw in roles.items():
        if not isinstance(raw, dict) or set(raw) - {"command", "model", "reasoning_effort"}:
            raise ValueError(f"unknown role setting for {role}")
        spec = raw.copy()
        if "command" in spec:
            spec["command"] = expand(spec["command"])
        cfg["roles"][role] = spec
    return cfg
