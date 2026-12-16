
USE_EXTERNAL = True


def _worker_log(arm, event, **fields):
    import sys

    details = " ".join(f"{key}={value!r}" for key, value in fields.items())
    print(f"solver arm={arm} event={event} {details}".rstrip(), file=sys.stderr, flush=True)


def _require_calls(obj, *names):
    for name in names:
        if not callable(getattr(obj, name, None)):
            raise RuntimeError(f"missing required API {name}")


def _external_result(p, arm, stop):
    from time import monotonic, perf_counter

    if arm == "cp_sat":
        from ortools.sat.python import cp_model

        _require_calls(cp_model, "CpModel", "CpSolver")
        solver = cp_model.CpSolver()
        _require_calls(solver, "solve", "status_name", "value")
        model, decode, scale = formulate(p, cp_model)
        if not callable(decode) or scale <= 0:
            raise RuntimeError("invalid CP-SAT decoder or objective scale")
        remaining = stop - monotonic()
        if remaining <= 0:
            return {"status": "setup_timeout"}
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 41
        solver.parameters.max_time_in_seconds = remaining
        status = solver.solve(model)
        feasible = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        return {
            "status": solver.status_name(status),
            "solution": decode(solver) if feasible else None,
            "objective": solver.objective_value / scale if feasible else None,
        }
    if arm == "highs":
        import highspy

        _require_calls(highspy, "Highs")
        _require_calls(highspy.Highs, "setOptionValue", "run", "getSolution", "getModelStatus")
        started = perf_counter()
        remaining = stop - monotonic()
        if remaining > 0:
            return formulate(p, started, remaining)
        return {"status": "setup_timeout"}
    raise RuntimeError(f"unknown external backend {arm}")


def _run_worker(instance, arm, stop, receiver, sender):
    import json
    import os
    from math import isclose, isfinite
    from time import monotonic

    receiver.close()
    _worker_log(arm, "started", pid=os.getpid(), ppid=os.getppid())
    try:
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[name] = "1"
        import scheduling_craft as sc

        _require_calls(sc, "check")
        p = problem(instance["data"])
        if arm == "native":
            _require_calls(sc, "solve", "Limits")
            remaining = stop - monotonic()
            if remaining <= 0:
                row = {"status": "setup_timeout"}
            else:
                result = sc.solve(
                    p, limits=sc.Limits(seconds=remaining, workers=1, seed=41, max_moves=1_000_000)
                )
                row = {"solution": result.solution, "objective": result.objective,
                       "status": result.status}
        else:
            row = _external_result(p, arm, stop)

        solution = row.get("solution")
        status = row.get("status")
        if solution is None:
            _worker_log(arm, "result", status=status, objective=None, checked=False)
            return
        audit = sc.check(p, solution)
        if not audit.feasible:
            raise ValueError("scheduling-craft rejected the witness")
        objective = float(inspect_cost(p, solution))
        if not isfinite(objective):
            raise ValueError("independent objective is not finite")
        for claim in (audit.objective, row.get("objective")):
            if claim is None or not isclose(objective, claim, abs_tol=1e-6, rel_tol=1e-8):
                raise ValueError("objective disagreement")
        payload = memoryview(json.dumps({"solution": solution, "objective_value": objective},
                                       allow_nan=False, separators=(",", ":")).encode())
        if len(payload) > 16_000_000:
            raise ValueError("witness exceeds evaluator output limit")
        while payload:
            payload = payload[os.write(sender.fileno(), payload):]
        _worker_log(arm, "result", status=status, objective=objective, checked=True)
    except Exception as error:
        _worker_log(arm, "failed", reason=str(error)[:220])

    finally:
        sender.close()


def improve(instance, start, deadline, publish):
    import json
    from multiprocessing import get_context
    from multiprocessing.connection import wait
    import os
    from time import monotonic

    remaining = deadline - monotonic()
    if remaining < 0.25:
        return
    best = floor(instance)["objective_value"]
    arms = ["native"]
    if USE_EXTERNAL and remaining >= 30:
        arms.append(BACKEND)
    else:
        _worker_log(BACKEND, "skipped", reason="short budget" if USE_EXTERNAL else "disabled")
    reserve = min(1.0, remaining * 0.20)
    try:
        context = get_context("fork")
    except (ValueError, RuntimeError) as error:
        _worker_log("native", "failed", reason=str(error)[:220])
        return

    active = {}
    children = []
    try:
        for arm in arms:
            receiver, sender = context.Pipe(duplex=False)
            child = context.Process(target=_run_worker,
                                    args=(instance, arm, deadline - reserve, receiver, sender))
            try:
                child.start()
            except (OSError, RuntimeError) as error:
                receiver.close()
                _worker_log(arm, "failed", reason=str(error)[:220])
                continue
            finally:
                sender.close()
            children.append((child, arm))
            os.set_blocking(receiver.fileno(), False)
            active[receiver] = (arm, bytearray())
        while active:
            timeout = deadline - reserve * 0.5 - monotonic()
            if timeout <= 0:
                break
            for receiver in wait(list(active), timeout):
                arm, payload = active[receiver]
                try:
                    chunk = os.read(receiver.fileno(), 65536)
                except BlockingIOError:
                    continue
                if chunk:
                    payload.extend(chunk)
                    continue
                receiver.close()
                del active[receiver]
                if payload:
                    try:
                        answer = json.loads(payload)
                    except ValueError as error:
                        _worker_log(arm, "failed", reason=str(error)[:220])
                        continue
                    if answer["objective_value"] < best and publish(answer):
                        best = answer["objective_value"]
    finally:
        for receiver in active:
            receiver.close()
        for child, arm in children:
            child.join(timeout=max(0.0, min(0.05, deadline - monotonic())))
            if child.is_alive():
                _worker_log(arm, "timeout")
                child.terminate()
        for child, arm in children:
            child.join(timeout=max(0.0, min(0.05, deadline - monotonic())))
            if child.is_alive():
                child.kill()
        for child, arm in children:
            child.join(timeout=max(0.0, min(0.05, deadline - monotonic())))
            if child.exitcode is not None:
                if child.exitcode != 0:
                    _worker_log(arm, "exited", code=child.exitcode)
                child.close()
