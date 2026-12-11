"""Behavior differences over the union of two source-owned decision partitions.

Source predicates describe the cells, never their expected answers. Every answer
comes from the shared Runtime and real source callable. This module owns no runner.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import cache
import json
import math
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

from flowguard.map.common import MapError, read_source, sha256_bytes, timed_step
from . import cells as C


@dataclass
class Region:
    inputs: dict
    label: str


@dataclass
class Partition:
    regions: list[Region]
    complete: bool
    reasons: list[str]
    representative_points: int


def _atoms(view):
    """Already-read comparisons, with no arbitrary project call during grouping."""
    result, expressions = [], []
    for left, operator, right, _ in C.pairs_of(view.node):
        expressions.append(ast.Compare(left=left, ops=[operator], comparators=[right]))
    # Numeric truth tests cut at zero too (`if days`, `not days`). Leaving them
    # out could merge zero and nonzero although the old predicate distinguishes them.
    expressions.extend(test for node in ast.walk(view.node) for test in C._tests(node))
    seen = set()
    for expression in expressions:
        if not ({n.id for n in ast.walk(expression) if isinstance(n, ast.Name)} & set(view.kinds)):
            continue
        key = ast.dump(expression)
        if key in seen:
            continue
        seen.add(key)
        # Calls are not needed for the common comparison boundary. A readable
        # datetime/constructor atom can safely remain separate grid points here.
        if any(isinstance(n, ast.Call) for n in ast.walk(expression)):
            raise ValueError('comparison contains a call; retain the induced grid')
        code = compile(ast.fix_missing_locations(ast.Expression(expression)), '<anchor partition>', 'eval')
        result.append((ast.unparse(expression), code, view.literal_globals))
    return result


def _key(value):
    return type(value).__module__, type(value).__qualname__, repr(value)


def _smallest(region):
    """The order pytest reports same-name inputs in (`Observations.report`): numbers nearest 0 first, then the rest."""
    return [(0, abs(value), value) if isinstance(value, (int, float)) and not isinstance(value, bool) else (1, 0, C.show(value))
            for _, value in sorted(region.inputs.items())]


def _label(rows, witness, kinds, consts, atoms, truth, points):
    from .signals import class_label
    return class_label(atoms, truth, kinds, witness) if atoms else C.show_cell(witness)


def joint_partition(before, after):
    """One representative per old/new logical class, never grouped by outcomes."""
    kinds = before.kinds
    if kinds != after.kinds:
        raise ValueError('anchor input types changed; no common declared domain')
    readings = [before.reading, after.reading]
    consts = {name: [v for reading in readings for v in reading.consts.get(name, ())] for name in kinds}
    reasons = list(dict.fromkeys([issue.message for view in (before, after) for issue in view.issues]
                               + [why for reading in readings for why in reading.reasons]))
    space = C.build_space(kinds, consts,
                          planes=[p for reading in readings for p in reading.planes],
                          links={link for reading in readings for link in reading.links},
                          reasons=reasons,
                          hints={name: [v for reading in readings for v in reading.hints.get(name, ())] for name in kinds})
    rows = [row for row in space.cells if all(kind.name != 'enum' or row[name] in kind.literals
                                             for name, kind in kinds.items())]
    if not (space.complete and not reasons) and rows:
        rows = _with_representatives(rows, kinds, space.pts, reasons)
    # A finite type retains each real input. Unknown predicates retain their grid;
    # a small sample never becomes an exhaustive behavior-equivalence claim.
    atoms = []
    if space.complete and any(kind.name not in ('bool', 'enum', 'str') for kind in kinds.values()):
        try:
            atoms = _atoms(before) + _atoms(after)
        except ValueError as error:
            reasons.append(str(error))
    group = bool(atoms) and space.complete and not reasons
    groups = {}
    for row in rows:
        if group:
            try:
                truth_values = []
                for _, code, env in atoms:
                    try:
                        truth_values.append(bool(eval(code, {'__builtins__': {}, **env}, row)))
                    except TypeError:
                        if not any(name in kinds and row[name] is None for name in code.co_names):
                            raise
                        # Optional absence is a separate finite input pattern.
                        # An atom in a guarded branch need not be defined there;
                        # its real result/exception still comes from the child.
                        truth_values.append(None)
                truth = tuple(truth_values)
            except (NameError, TypeError, ValueError, AttributeError, ZeroDivisionError, OverflowError) as error:
                reasons.append(f'partition atom unavailable: {type(error).__name__}: {error}')
                group = False
                break
            finite = tuple((name, _key(row[name])) for name, kind in kinds.items()
                           if kind.name in ('bool', 'enum', 'str') or row[name] is None)
            groups.setdefault((finite, truth), []).append(row)
        else:
            groups[(tuple((name, _key(value)) for name, value in sorted(row.items())), ())] = [row]
    if not group:
        groups = {(tuple((name, _key(value)) for name, value in sorted(row.items())), ()): [row] for row in rows}
    regions = []
    for (_, truth), members in groups.items():
        witness = C.smallest(members, space.pts)
        label = _label(members, witness, kinds, consts, atoms, truth, space.pts) if group else C.show_cell(witness)
        regions.append(Region(witness, label))
    regions.sort(key=lambda region: tuple((name, _key(value)) for name, value in sorted(region.inputs.items())))
    return Partition(regions, space.complete and not reasons, list(dict.fromkeys(reasons)), len(rows))


def _with_representatives(rows, kinds, points, reasons, extra=None):
    """An unreadable numeric domain still runs the same fixed representatives on both sides; `extra`
    adds values of its own per input (the literals copy discovery reads from the compared code)."""
    base = C.smallest(rows, points)
    added = 0
    for name, kind in kinds.items():
        for value in [*C.representatives(kind), *(extra or {}).get(name, ())]:
            if not any(_key(row[name]) == _key(value) and all(row[other] == base[other] for other in kinds if other != name)
                       for row in rows):
                rows.append({**base, name: value})
                added += 1
    if added:
        reasons.append(f'numeric classes are not readable here: compared on {len(rows)} representative values '
                       '(boundaries, halves, negatives, non-finite); agreement on them is not a proof')
    return rows


def _result(name, partition, before, after, *, mismatch_is_red=False):
    from .calibration import outcome_equal
    if len(before) != len(partition.regions) or len(after) != len(partition.regions):
        raise ValueError('anchor executor returned the wrong number of observations')
    changes, reasons, checked = [], list(partition.reasons), 0
    for region, old, new in zip(partition.regions, before, after):
        if old.status != 'ok' or new.status != 'ok':
            reasons.extend(old.reasons or (f'old observation is {old.status}',) if old.status != 'ok' else ())
            reasons.extend(new.reasons or (f'new observation is {new.status}',) if new.status != 'ok' else ())
            continue
        checked += 1
        if not outcome_equal(old.value, new.value):
            changes.append(dict(anchor=name, region=region.label,
                                witness={key: C.show(value) for key, value in region.inputs.items()},
                                before=C.show(old.value), after=C.show(new.value)))
    reasons = list(dict.fromkeys(reasons))
    return dict(status='red' if mismatch_is_red and changes else 'grey' if reasons else 'ok',
                total=len(partition.regions), checked=checked,
                unknown=len(partition.regions) - checked, changed=len(changes), changes=changes,
                complete=partition.complete and not reasons, reasons=reasons,
                representative_points=partition.representative_points)


def _compatible(left, right):
    """Omitted short-form labels are unknown, not an invented role conflict."""
    from .anchors import _type_id
    if left.kind != right.kind or tuple(p.name for p in left.parameters) != tuple(p.name for p in right.parameters):
        return False
    known = lambda a, b: not a or not b or a == '?' or b == '?' or a == b
    return (known(left.output, right.output) and known(_type_id(left.output_type), _type_id(right.output_type))
            and all(known(a.unit, b.unit) and known(_type_id(a.source_type), _type_id(b.source_type))
                    for a, b in zip(left.parameters, right.parameters)))


# a JS/TS line that spells a 4.2 comment 5.0 removed, which only the map's reader reads (`anchors.foreign_owners`)
_FOREIGN_REMOVED = re.compile(rb'//\s*flowguard:\s*(?:sensor|owner)\b')


def _source_index(root, get_map):
    """The flowguard comments of the project's Python files that hold one, read without the map (a source slice,
    `anchors.collect_sources`). A removed 4.2 spelling is the map's: its rewrite names the functions it meant in every
    file of the map, and a JS/TS one only the map's reader reads. When a Python comment of the slice or a JS/TS file
    spells one, the map (`get_map()`, an open map the caller closes) is read and the removed reds are its index's
    (`anchors.collect`), as check --static prints them; otherwise the map is not read."""
    from . import anchors
    from flowguard.map.inventory import list_files
    from flowguard.structure import roots
    from flowguard.structure.readers.registry import ECMA, language_for
    from flowguard.structure.store import mapped
    # The map build's file selection (`store.mapped`): [tool.flowguard] exclude applies here too.
    files = mapped(root, list_files(root))
    python = [file for file in files if file.endswith('.py')]
    sources = {file: (root / file).read_bytes() for file in python}
    syspath, unreadable = {}, []
    for file, raw in sources.items():
        if b'sys.path' in raw or b'addsitedir' in raw:
            try:
                syspath[file] = roots.syspath_entries(ast.parse(read_source(root / file, data=raw)), file)
            except SyntaxError as error:
                # Only this file is unknown; the map build reads it the same way.
                unreadable.append(anchors.Issue('grey', 'source-syntax', str(error), file, error.lineno or 0))
    root_diagnostics = []
    detected = roots.detect(root, files, python, syspath, diagnostics=root_diagnostics)
    unreadable.extend(anchors.Issue('grey', 'source-import-roots', error, rel, 0) for rel, error in root_diagnostics)
    names = roots.names(python, detected)[0]
    selected = [(file, names[file][0][0], '/tests/' in '/'+file or Path(file).name.startswith('test_'))
                for file, raw in sources.items() if b'flowguard:' in raw]
    index = anchors.collect_sources(root, selected)

    def foreign_removed():
        """Does a JS/TS file the map reads (selected as the map selects them) spell a removed comment?"""
        return any(language_for(file) in ECMA and _FOREIGN_REMOVED.search((root / file).read_bytes()) for file in files)
    issues = index.issues + anchors.retired_source_issues(root, files)
    if any(issue.code == 'removed' for issue in issues) or foreign_removed():
        issues = tuple(issue for issue in issues if issue.code != 'removed') + tuple(
            issue for issue in anchors.collect(get_map()).issues if issue.code == 'removed')
    known = {issue.file for issue in issues if issue.code == 'source-syntax'}
    return anchors.Index(index.entries, issues + tuple(issue for issue in unreadable if issue.file not in known))


def _compare_pairs(root, pairs, *, answers=False, witnesses=False):
    """Compare current source anchors; historical replay is Runtime's job. With `answers` (same-name copies, the
    reference first in every pair) the result also holds what every compared copy answers on the first input
    where each pair differs, run once more: `answers` [(input shown, [(anchor, value)])]. With `witnesses` it holds
    the inputs ({declared name: value}) of every class where a pair differs, for a comparison elsewhere (`check`
    compares the copies sealed, now and at the baseline, on them)."""
    from .anchors import decision_reading
    from .calibration import execute_many
    prepared_at = time.perf_counter()
    selected, reasons, conflict = [], [], False
    prepared = {}
    for left, right in pairs:
        if not _compatible(left, right):
            conflict |= left.name == right.name
            reasons.append(f'{right.name}: anchor signature or units changed; no common declared input/output role')
            continue
        if left.calibrated_by or right.calibrated_by:
            reasons.append(f'{right.name}: comparison needs both anchors in the same actual call context; '
                           'independent fresh fixtures are not a shared context')
            continue
        for anchor in (left, right):
            if anchor not in prepared:
                prepared[anchor] = decision_reading(root, anchor)
        old, new = prepared[left], prepared[right]
        if old.kinds != new.kinds:
            reasons.append(f'{right.name}: input kinds are unavailable under one common declared domain')
            continue
        partition = joint_partition(old, new)
        if not old.dependencies_complete or not new.dependencies_complete:
            partition.complete = False
            partition.reasons.append(f'{right.name}: helper dependencies are not statically closed; candidate observations only')
        selected.append((left, right, partition))
    partition_seconds = time.perf_counter() - prepared_at
    requests = [(anchor, region.inputs) for left, right, part in selected
                for anchor in (left, right) for region in part.regions]
    start = time.perf_counter()
    with timed_step('same-name native observations'):
        observations = execute_many(root, requests) if requests else []
    if len(observations) != len(requests):
        raise ValueError('anchor executor returned the wrong number of observations')
    items, offset = [], 0
    for left, right, partition in selected:
        size = len(partition.regions)
        item = _result(right.name, partition, observations[offset:offset + size],
                       observations[offset + size:offset + size * 2], mismatch_is_red=True)
        item.update(before_target=left.target, after_target=right.target)
        for change in item['changes']:
            change.update(before_target=left.target, after_target=right.target)
        items.append(item)
        reasons.extend(item['reasons'])
        offset += size * 2
    extra = {}
    if witnesses:
        extra['witnesses'] = [dict(region.inputs) for (_, _, partition), item in zip(selected, items)
                              for region in partition.regions if region.label in {change['region'] for change in item['changes']}]
    if answers:
        # Each pair's smallest input that differs, once per input, smallest first; every copy runs on each.
        regions = {}
        for (left, right, partition), item in zip(selected, items):
            labels = {change['region'] for change in item['changes']}
            if labels:
                region = min((region for region in partition.regions if region.label in labels), key=_smallest)
                regions.setdefault(', '.join(f'{key}={C.show(value)}' for key, value in region.inputs.items()), region)
        regions = dict(sorted(regions.items(), key=lambda entry: _smallest(entry[1])))
        copies = list({anchor.target: anchor for pair in selected for anchor in pair[:2]}.values())
        rerun = [(anchor, region.inputs) for region in regions.values() for anchor in copies]
        observed = execute_many(root, rerun) if rerun else []
        if len(observed) != len(rerun):
            raise ValueError('anchor executor returned the wrong number of observations')
        extra = dict(answers=[(where, [(anchor, seen.value) for anchor, seen in
                                       zip(copies, observed[number * len(copies):(number + 1) * len(copies)])
                                       if seen.status == 'ok'])
                              for number, where in enumerate(regions)])
    return dict(**extra, status='red' if conflict or any(item['changed'] for item in items) else 'grey' if reasons else 'ok',
                total=sum(item['total'] for item in items),
                checked=sum(item['checked'] for item in items), unknown=sum(item['unknown'] for item in items),
                changed=sum(item['changed'] for item in items),
                changes=[change for item in items for change in item['changes']], items=items,
                complete=not reasons and all(item['complete'] for item in items),
                reasons=list(dict.fromkeys(reasons)), selected=len(selected), comparison=True,
                phases={'partition_and_selection': partition_seconds, 'execution': time.perf_counter() - start})


@cache
def _sealed_semantics():
    """The version of the source-only replay and its source/config readers."""
    where = Path(__file__).parent
    implementations = ('runtime.py', 'sites.py', 'owners.py', '../map/common.py', '../structure/paths.py')
    return [sys.version, sys.platform, sys.flags.optimize,
            *(sha256_bytes((where / rel).read_bytes()) for rel in implementations)]


def _valid_copy_proof(runtime, proof):
    """Recheck the sealed resolver's actual file reads, including absent candidates and denied paths."""
    from .runtime import SealedProof

    def relative(path):
        return (isinstance(path, str) and path.endswith('.py') and not Path(path).is_absolute()
                and not Path(path).drive and '..' not in Path(path).parts)

    try:
        paths = proof.get('paths', ())
        files = proof.get('files', ())
        if not files:
            return False
        for path, owned in paths:
            if not relative(path) or runtime._project_file(str(runtime.root / path)) is not owned:
                return False
        for old, path, digest in files:
            if type(old) is not bool or not relative(path) or SealedProof.digest(runtime._text(path, old)) != digest:
                return False
    except (MapError, OSError, UnicodeError, SyntaxError, TypeError, ValueError):
        # A stale proof can lead to files the present replay would never reach. Let the real replay diagnose its own reads.
        return False
    return True


@timed_step('same-name sealed replay')
def sealed_copy_group(copies, witnesses, history, renamed, *, said, took, memos=None, updates=None):
    """Check this invocation's native witnesses with the existing sealed comparer and fresh report membership."""
    from .plugin import _parse_baseline, compare_copies
    from .runtime import Runtime, SealedProof, _module_at

    def json_input(row):
        return all(value is None or type(value) in (bool, int, str) or type(value) is float and math.isfinite(value)
                   for value in row.values())

    recorded = [row for row in witnesses if json_input(row)]
    name = copies[0].name
    stored = (memos or {}).get(name) if updates is not None and recorded else None
    proof = SealedProof() if updates is not None and recorded else None
    previous = SimpleNamespace(get=history._source)
    runtime = Runtime(history.root, history.baseline, previous=previous, proof=proof)
    points = [dict(anchor=anchor, target=anchor.target, file=anchor.file, module=anchor.module, qual=anchor.qual,
                   name=name, kind='sensor', node=None) for anchor in copies]
    places = {anchor.target: f'{anchor.file}:{anchor.target_line}' for anchor in copies}
    # Actual closure fingerprints are a separate part of the proof. The digest of each current marker also
    # binds parameters, units, projection, reference, class/context and its source line for every group member.
    identity = None
    if proof is not None:
        identities = [(anchor.file, anchor.module, anchor.qual, anchor.source_digest, anchor.target_line, anchor.owner,
                       renamed.get(anchor.file)) for anchor in copies]
        identity = sha256_bytes(json.dumps([str(history.root), history.baseline, _sealed_semantics(), identities,
                                             said, took, recorded], separators=(',', ':')).encode())
    saved = {}
    if isinstance(stored, dict) and stored.get('identity') == identity and isinstance(stored.get('answers'), dict):
        observed = Runtime(history.root, history.baseline, previous=previous)
        if isinstance(stored.get('proof'), dict) and _valid_copy_proof(observed, stored['proof']):
            saved = stored['answers']

    def location(point, old):
        file, module = point['file'], point['module']
        if old and file in renamed:
            file, module = renamed[file], _module_at(renamed[file], file, module)
        return file, module

    def source(point, old=False):
        file, _ = location(point, old)
        text = runtime._text(file, old)
        if text is None and not old:
            return read_source(history.root / file)         # the current member's own read failure
        return text

    answers = {}
    def run(point, sample, old=False):
        key = json.dumps([point['target'], old, sample], separators=(',', ':'))
        if key in answers:
            return answers[key]
        previous_answer = saved.get(key)
        if type(previous_answer) is dict and previous_answer.get('status') == 'ok' and 'value' in previous_answer:
            return previous_answer
        text = source(point, old)
        file, module = location(point, old)
        if old and text and (why := _parse_baseline(text)[1]):
            answer = dict(status='unavailable', reason=f'{file} {why}')
        elif text is None:
            answer = dict(status='unavailable', reason='no baseline source')
        else:
            if proof is not None:
                proof.functions.clear()
            answer = runtime.evaluate_sealed(file, module, text, point['qual'], sample['args'], sample['kwargs'],
                                             historical=old)
        if proof is not None:
            if answer['status'] != 'ok' or saved:
                proof.complete = False
            if proof.complete:
                answers[key] = answer
        return answer

    result = compare_copies(name, points, recorded, source, run, places.get,
                            no_inputs='the inputs where its copies differ are not JSON', said=said, took=took)
    if answers and proof.complete:
        observed = Runtime(history.root, history.baseline, previous=previous)
        evidence = proof.inputs()
        if _valid_copy_proof(observed, evidence):
            updates[name] = dict(identity=identity, proof=evidence, answers=answers)
    return result


def display(text, *, file=None):
    """Write human comparison text, escaping only an unrepresentable display.

    The Unicode render and report data stay unchanged. The ASCII fallback keeps
    real LF boundaries and escapes original backslashes so it is reversible.
    """
    stream = sys.stdout if file is None else file
    encoding = getattr(stream, 'encoding', None)
    if encoding:
        try:
            text.encode(encoding)
        except UnicodeEncodeError:
            text = '\n'.join(line.encode('unicode_escape').decode('ascii') for line in text.split('\n'))
    print(text, file=stream)
