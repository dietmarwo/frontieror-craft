"""Floor-only entry points appended after supervisor.py and stage1.py by assemble."""


def _stage1_parent(args):
    soft, hard = elapsed_targets(args.time_limit)
    _log("budget", limit=args.time_limit, soft=soft, hard=hard)
    with tempfile.TemporaryDirectory(prefix=".solve-", dir=args.output.parent,
                                     ignore_cleanup_errors=True) as name:
        work = Path(name)
        try:
            _run_child(args, work, _START + soft, _START + hard, True)
        except Exception as error:
            _log("supervisor_error", reason=repr(error))
        incumbent = work / "incumbent.json"
        if not incumbent.is_file():
            _log("no_valid_incumbent")
            return 1
        os.replace(incumbent, args.output)
        return 0


def _stage1_child(args):
    work = args.supervised_work
    origin = args.parent_start if args.parent_start is not None else _START
    limit = args.portal_limit if args.portal_limit is not None else args.time_limit
    search_end = args.soft_end - finish_allowance(limit, 0.0)

    def remaining_time(extra=0.0):
        if isinstance(extra, (bool, str, bytes)):
            raise ValueError("extra overhead must be finite and nonnegative")
        extra = float(extra)
        if not math.isfinite(extra) or extra < 0:
            raise ValueError("extra overhead must be finite and nonnegative")
        return max(0.0, search_end - monotonic() - extra)

    try:
        instance = json.loads(args.instance.read_bytes())
        environment = dict(__name__="_generated_solver", __file__=__file__, FLOOR_ONLY=True,
                           SOFT_END=search_end, remaining_time=remaining_time)
        exec(compile(_SOLVER_SOURCE, "<generated solver>", "exec"), environment)
        answer = environment["floor"](instance)
        objective = answer.get("objective_value") if isinstance(answer, dict) else None
        if not finite_objective(objective):
            raise ValueError("floor returned no finite objective")
        def encode():
            payload = json.dumps(answer, allow_nan=False, separators=(",", ":")).encode()
            if len(payload) > _OUTPUT_BYTES:
                raise ValueError("output too large")
            return payload

        def check(payload):
            if not _CHECKER_SOURCE:
                # Asset-backed checker remains external. Pass a copy so validate
                # cannot mutate the payload that will be published.
                return environment["validate"](instance, json.loads(payload))
            incoming, report = work / "checking.json", work / "report.json"
            report.unlink(missing_ok=True)
            incoming.write_bytes(payload)
            previous = sys.argv
            try:
                sys.argv = [__file__, "--instance_path", str(args.instance),
                            "--solution_path", str(incoming), "--result_path", str(report)]
                with redirect_stdout(sys.stderr):
                    try:
                        exec(compile(_CHECKER_SOURCE, "<published checker>", "exec"),
                             dict(__name__="__main__", __file__=__file__))
                    except SystemExit as stop:
                        if stop.code not in (0, None):
                            raise
            finally:
                sys.argv = previous
            return read_checker_report(report)

        payload = encode()
        result = check(payload)
        computed = result.get("computed_objective_value") if isinstance(result, dict) else None
        if finite_objective(computed) and computed != objective:
            # As in the standard wrapper: take the checker's recomputation once
            # and recheck the same decisions.
            answer["objective_value"] = objective = computed
            payload = encode()
            result = check(payload)
        evidence = checker_objective_report(result, objective, allow_missing=bool(_CHECKER_SOURCE))
        incoming = work / "incumbent.tmp"
        incoming.write_bytes(payload)
        if monotonic() >= args.soft_end:
            raise ValueError("floor reached its soft deadline")
        os.replace(incoming, work / "incumbent.json")
        now = monotonic()
        _log("published", objective=objective, count=1, objective_evidence=evidence)
        _log("runtime", reason="floor_only", first_s=now - origin, last_s=now - origin,
             search_s=search_end - origin, search_stop_s=now - origin, count=1,
             objective=objective, unused_s=max(0.0, search_end - now))
        return 0
    except (Exception, SystemExit) as error:
        _log("rejected", reason=str(error))
        return 1
