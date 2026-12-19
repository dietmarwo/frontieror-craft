"""Fan out an accepted offline floor into named, hash-bound improvement requests."""
import argparse
import json
from pathlib import Path
import re
import tempfile

import automation
import flow
import requests_auto
from round import assemble_task, input_files, require, save


def draft(root, slug, previous, ideas, packages, out):
    """Create one offline request per hypothesis, without leaking evaluation fixtures."""
    require(isinstance(ideas, dict) and ideas, 'Supply a JSON mapping of names to hypotheses')
    decision, task, checker, instances, _ = automation.describe(root, slug, packages)
    require(not flow.stage1_floor_only(task), 'A floor-only task cannot enter an improvement race')
    require(task.get('checker') and not task.get('checker_assets'), 'Require a standalone checker')
    source = previous.read_bytes().decode('utf8')
    requests_auto.validate_source(source)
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
        req['request_id'] = flow.digest(req)
        requests[name] = req
    out.mkdir()
    for name, req in requests.items():
        save(out / name / 'request.json', req)
    return {name: req['request_id'] for name, req in requests.items()}


def record(root, folder, request_id, model, answer):
    """Bind an exact reply and assemble a fresh standalone solve.py under response/."""
    request = flow.read(folder / 'request.json')
    slug = request['task']['slug']
    task, _, _ = automation.read_problem(root, slug)
    require(request['files'] == input_files(root, slug)
            and request['framework'] == automation.framework(), 'Inputs or framework changed')
    reply = dict(request_id=request_id, model=model, source=answer.read_bytes().decode('utf8'))
    _, source = requests_auto.parse_reply(request, reply)
    target = folder / 'response'
    require(not target.exists(), 'Already recorded')
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        stage = Path(scratch) / 'response'
        save(stage / 'reply.json', reply)
        (stage / 'source.py').write_bytes(source.encode('utf8'))
        require(not flow.stage1_floor_only(task), 'A floor-only task cannot enter an improvement race')
        assemble_task(stage / 'source.py', task, root / 'inputs' / slug, stage / 'solve.py')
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
    create.add_argument('--package', action='append', default=[])
    accept = commands.add_parser('record')
    accept.add_argument('folder', type=Path)
    accept.add_argument('request_id')
    accept.add_argument('model')
    accept.add_argument('answer', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'draft':
            result = draft(args.root, args.slug, args.previous, flow.read(args.ideas), args.package, args.out)
        else:
            result = record(args.root, args.folder, args.request_id, args.model, args.answer)
        print(json.dumps(result, sort_keys=True, indent=2))
    except (OSError, KeyError, ValueError, TypeError, SyntaxError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
