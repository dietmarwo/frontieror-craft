"""Bind an offline round to one reviewed image, wheel set and task roster."""
import re
from pathlib import Path
from urllib.parse import urlsplit

import flow
import guide_policy
import local_checker
import portfolio
from round import input_files, require
import testing_probe


def canonical(name):
    return re.sub(r"[-_.]+", "-", name.lower())


def framework_files():
    directory = Path(__file__).resolve().parent
    return {p.name: flow.sha(p) for p in sorted(directory.glob("*.py"))}


def probe_profile(stage, plans):
    """Bind reviewed testing plans to their task slugs in a deployment profile."""
    require(stage == "testing", "Deployment probes require the testing stage")
    by_slug = {}
    for value in plans:
        plan = testing_probe.validate(value)
        slug = plan["slug"]
        require(slug not in by_slug, f"Duplicate testing probe for {slug}")
        by_slug[slug] = plan
    require(bool(by_slug), "Provide at least one testing probe")
    return by_slug


def profile(report, image, image_pins, revision, *, stage=None, testing_probes=None):
    """Reduce a clean pip install report to portable provenance, omitting URLs."""
    env = report["environment"]
    require(env["implementation_name"] == "cpython" and env["sys_platform"] == "linux"
            and env["platform_machine"] == "x86_64", "Expected a Linux x86-64 CPython resolution")
    require(image in ("python-3.12", "python-3.14") and image == "python-" + env["python_version"],
            "Interpreter differs from selected image")
    require(re.fullmatch("[0-9a-f]{40}", revision), "Record the full framework base commit")
    provided = portfolio.package_declarations(image_pins)
    require(all(provided.values()), "Image packages require exact pins")
    wheels, direct = {}, {}
    for entry in report["install"]:
        item, info = entry["metadata"], entry["download_info"]
        name = canonical(item["name"])
        wheel = Path(urlsplit(info["url"]).path).name
        digest = info["archive_info"]["hashes"]["sha256"]
        require(name not in wheels and wheel.endswith(".whl") and re.fullmatch("[a-f0-9]{64}", digest),
                f"Expected one hashed wheel for {name}")
        license_id = item.get("license_expression") or item.get("license") or "Unspecified"
        wheels[name] = {"wheel": wheel, "sha256": digest, "version": item["version"],
                        "license_summary": license_id.splitlines()[0][:160],
                        "license_metadata_sha256": flow.digest(license_id)}
        if entry.get("requested"):
            direct[name] = item["version"]
    require(direct and all(direct.get(k) == v for k, v in provided.items()),
            "Every declared image pin must match an explicit resolution")
    pins = sorted(f"{k}=={v}" for k, v in direct.items())
    portfolio.package_declarations(pins)
    config = {"version": 1, guide_policy.FIELD: guide_policy.CURRENT, "image": image,
              "python": env["python_full_version"], "base_revision": revision,
              "framework": framework_files(), "packages": pins,
              "image_packages": sorted(f"{k}=={v}" for k, v in provided.items()),
              "extras": [p for p in pins if p.partition("==")[0] not in provided], "wheels": wheels,
              local_checker.RESOURCE_FIELD: local_checker.resource_policy(local_checker.DEFAULT_RESOURCES)}
    if testing_probes is not None:
        config[testing_probe.FIELD] = probe_profile(stage, testing_probes)
    return config


def validate(config, *, stage=None):
    if testing_probe.FIELD in config:
        plans = config[testing_probe.FIELD]
        require(isinstance(plans, dict) and plans == probe_profile(stage, plans.values()),
                "Testing probe slugs must match the deployment profile")
    guide_policy.require_current(config)
    local_checker.resource_policy(config.get(local_checker.RESOURCE_FIELD, local_checker.DEFAULT_RESOURCES))
    require(config["version"] == 1 and config["framework"] == framework_files(),
            "Framework differs from the recorded configuration")
    require(config["image"] in ("python-3.12", "python-3.14") and
            config["python"].startswith(config["image"][7:] + "."), "Image differs from interpreter")
    require(re.fullmatch("[0-9a-f]{40}", config["base_revision"]), "Invalid framework base commit")
    for name, wheel in config["wheels"].items():
        require(canonical(name) == name and wheel["wheel"].endswith(".whl") and
                re.fullmatch("[a-f0-9]{64}", wheel["sha256"]) and wheel["license_summary"] and
                re.fullmatch("[a-f0-9]{64}", wheel["license_metadata_sha256"]), "Incomplete wheel record")
    direct = portfolio.package_declarations(config["packages"])
    require(direct and sorted(config["image_packages"] + config["extras"]) == config["packages"],
            "Inconsistent declarations and extras")
    for name, version in direct.items():
        wheel = config["wheels"][name]
        require(version and version == wheel["version"] and re.fullmatch("[a-f0-9]{64}", wheel["sha256"]),
                f"Unresolved pin for {name}")


def roster(root, stage, slugs):
    actual = sorted(p.name for p in (root / "inputs").iterdir() if p.is_dir())
    require(slugs and sorted(slugs) == actual and all(s.isidentifier() for s in actual),
            "Input roster differs from the expected round slugs")
    require(stage in ("testing", "qualification", "final"), "Unknown stage")
    if stage == "testing":
        require(len(actual) == 8, "December Testing requires exactly 8 tasks")
    if stage == "qualification":
        require(len(actual) == 10, "Stage 1 qualification requires exactly 10 tasks")
    tasks = {}
    for slug in actual:
        folder = root / "inputs" / slug
        task = flow.read(folder / "task.json")
        require(task["slug"] == slug, "Mismatched slug")
        require(not flow.stage1_floor_only(task) or stage == "qualification",
                f"{slug}: Stage 1 floor-only requires a qualification deployment")
        if stage in ("qualification", "testing"):
            require(task.get("checker") and (folder / task["checker"]).is_file()
                    and not task.get("checker_mode") and task["instances"],
                    f"{slug} requires organizer instances and checker")
        require(all(flow.plain_name(name) and (folder / name).is_file() for name in task["instances"]),
                f"{slug} has missing or invalid inputs")
        limits = {name: task.get("limits", {}).get(name, task["seconds"]) for name in task["instances"]}
        if stage in ("qualification", "testing"):
            require(set(limits.values()) <= {10, 60, 300}, f"{slug} has an unexpected time limit")
        assets = {k: v for k, v in input_files(root, slug).items()
                  if not k.startswith(f"inputs/{slug}/local-checker/")}
        tasks[slug] = {"inputs_sha256": flow.digest(assets), "limits": limits}
    return tasks


def validate_automatic(config, stage):
    """Probes use the separate Testing renderer. Never silently assemble a default wrapper."""
    validate(config, stage=stage)
    require(testing_probe.FIELD not in config, "Use the separate Testing probe renderer")


def bind(root, settings):
    path = root / "automation" / "deployment.json"
    if not path.exists():
        require("deployment_sha256" not in settings, "Missing bound deployment")
        return None
    require(not path.is_symlink(), "Invalid deployment path")
    record = flow.read(path)
    validate_automatic(record["config"], record["stage"])
    require(settings["packages"] == record["config"]["packages"], "Package set changed")
    require(record["tasks"] == roster(root, record["stage"], list(record["tasks"])), "Task changed")
    return flow.digest(record)
