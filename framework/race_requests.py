"""Fan out an accepted offline floor into named, hash-bound improvement requests."""
import argparse
import json
from pathlib import Path
import re
import tempfile

import automation
import discovery
import flow
import requests_auto
from round import assemble_task, input_files, require, save


def draft(root, slug, previous, ideas, packages, out, *, screen=None):
    """Create one offline request per hypothesis after replaying a positive screen."""
    require(screen is not None, 'Require a positive discovery screen before drafting alternatives')
    require(isinstance(ideas, dict) and ideas, 'Supply a JSON mapping of names to hypotheses')
    decision, task, checker, instances, _ = automation.describe(root, slug, packages)
    require(not flow.stage1_floor_only(task), 'A floor-only task cannot enter an improvement race')
    require(task.get('checker') and not task.get('checker_assets'), 'Require a standalone checker')
    source = previous.read_bytes().decode('utf8')
    requests_auto.validate_source(source)
    proof = _screen(root, slug, task, decision['files'], source, screen)
    require(decision['files'] == input_files(root, slug), 'Inputs changed during screen verification')
    return _render_requests(decision, task, checker, instances, source, ideas, packages, out,
                            proof=proof, screen_directory=Path(screen).resolve())


def _screen(root, slug, task, files, source, directory):
    base = root / 'inputs' / slug
    with tempfile.TemporaryDirectory() as scratch:
        snapshot = Path(scratch) / 'previous.py'
        snapshot.write_bytes(source.encode('utf8'))
        assembled = snapshot.with_name('solve.py')
        assemble_task(snapshot, task, base, assembled)
        return discovery.verify_screen(
            directory, slug=slug, base_sha256=flow.sha(assembled),
            checker_sha256=files[(base / task['checker']).relative_to(root).as_posix()],
            sense=task['objective'],
        )


def _render_requests(decision, task, checker, instances, source, ideas, packages, out,
                     *, proof=None, screen_directory=None):
    """Render public-task prompts and keep screen metadata in the local request envelope."""
    requests = {}
    for name, hypothesis in ideas.items():
        require(re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,63}', name) and name != 'baseline',
                'Invalid candidate identifier')
        require(isinstance(hypothesis, str) and hypothesis.strip(), 'Empty hypothesis')
        req = requests_auto.build(task, checker, instances, decision['profile'], decision['portfolio'],
                                  packages, decision['files'], decision['framework'], 'candidate', 1, source)
        context = json.loads(req['messages'][1]['content'])
        context.update(hypothesis=hypothesis,
                       experiment='Change only this strategy. Preserve the feasible floor, '
                                  'the instance contract and the resource budget. Never use case IDs.')
        if "worker_policy" in context:
            context["experiment"] += " Follow the worker policy when implementing the hypothesis."
        req['messages'][1]['content'] = json.dumps(context, sort_keys=True)
        req.pop('request_id')
        req['alternative'] = name
        if proof is not None:
            req['screen'] = proof
            req['screen_directory'] = str(screen_directory)
        req['request_id'] = flow.digest(req)
        requests[name] = req
    out.mkdir()
    for name, req in requests.items():
        save(out / name / 'request.json', req)
    return {name: req['request_id'] for name, req in requests.items()}


def record(root, folder, request_id, model, answer):
    """Bind an exact reply and assemble a fresh standalone solve.py under response/."""
    request = flow.read(folder / 'request.json')
    proof = request.get('screen')
    calibration = proof.get('distribution_calibration') if isinstance(proof, dict) else None
    require(isinstance(calibration, str) and re.fullmatch(r'[0-9a-f]{64}', calibration),
            'Draft a new alternative request from a calibrated discovery screen')
    slug = request['task']['slug']
    task, _, _ = automation.read_problem(root, slug)
    require(request['files'] == input_files(root, slug)
            and request['framework'] == automation.framework(), 'Inputs or framework changed')
    reply = dict(request_id=request_id, model=model, source=answer.read_bytes().decode('utf8'))
    _, source = requests_auto.parse_reply(request, reply)
    value = request.get('screen_directory')
    require(isinstance(value, str) and Path(value).is_absolute(), 'Expected calibrated screen directory')
    previous = json.loads(request['messages'][1]['content'])['previous_floor_source']
    require(_screen(root, slug, task, request['files'], previous, Path(value)) == proof,
            'Alternative request distribution calibration changed')
    target = folder / 'response'
    require(not target.exists(), 'Already recorded')
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        stage = Path(scratch) / 'response'
        save(stage / 'reply.json', reply)
        (stage / 'source.py').write_bytes(source.encode('utf8'))
        require(not flow.stage1_floor_only(task), 'A floor-only task cannot enter an improvement race')
        assemble_task(stage / 'source.py', task, root / 'inputs' / slug, stage / 'solve.py')
        require(request['files'] == input_files(root, slug), 'Inputs changed during screen verification')
        receipt = dict(request_id=request_id, model=model, hashes=flow.inventory(stage))
        save(stage / 'receipt.json', receipt)
        stage.rename(target)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    commands = parser.add_subparsers(dest='action', required=True)
    create = commands.add_parser('draft')
    create.add_argument('slug')
    create.add_argument('previous', type=Path)
    create.add_argument('ideas', type=Path)
    create.add_argument('out', type=Path)
    create.add_argument('--screen', type=Path, required=True, metavar='DIR',
                        help='verified positive discovery screen for the assembled previous solver')
    create.add_argument('--package', action='append', default=[])
    accept = commands.add_parser('record')
    accept.add_argument('folder', type=Path)
    accept.add_argument('request_id')
    accept.add_argument('model')
    accept.add_argument('answer', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'draft':
            result = draft(args.root, args.slug, args.previous, flow.read(args.ideas), args.package,
                           args.out, screen=args.screen)
        else:
            result = record(args.root, args.folder, args.request_id, args.model, args.answer)
        print(json.dumps(result, sort_keys=True, indent=2))
    except (OSError, KeyError, ValueError, TypeError, SyntaxError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
