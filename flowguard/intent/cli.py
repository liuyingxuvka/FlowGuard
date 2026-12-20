"""A short screen and one pytest check route over generated structure and intent."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack, closing
import fnmatch
import io
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import sys
import time
import tomllib
import typing

from flowguard import __version__
from flowguard.map.common import ClosedOutputPipe, MapError, command_steps, document_text, git_files, git_read_scope, timed_step
from flowguard.map.records import NO_ORIGINAL_FACT
from flowguard.map.requests import (REQUEST_ID, owner_words, read_offer_bytes, read_request_bytes, request_checkout_lines,
                                    request_state, retire_request, store_choice, store_request, uncertain_retirement)
from flowguard.structure import build
from flowguard.structure.query import may_share, tokens
from flowguard.structure.store import RemovedConfigKey
from . import cache
from .config import INIT_MARK, NPM_PACKAGE_PROBE, RECORDED_PYTHON, find_root, load_config
from .docs import RULES_START
from .run_report import (BASELINE_FAMILIES as BASELINE_FAMILIES, BRIEF_WIDTH as BRIEF_WIDTH, KNOWN_ORDER as KNOWN_ORDER, KNOWN_WORDS,
                         _brief_backlog_details, _brief_line, _brief_reds, _brief_selection, _catalog_result, _failed_tail, _finding_line,
                         _finding_state, _kept_lines, _known_brief, _known_line, _known_order, _last_reds,
                         _past_ledger_tail, _past_static_ledger, _red_tail, _rule_colour, _rule_line, _run_lines, _when)


# The collection test init writes, in the style black and ruff format leave as it is. init accepts a file whose syntax
# tree (its docstring included, `_sentinel_tree`) is this one's or an earlier release's (`EARLIER_SENTINELS`), so a
# formatter's rewrite of either passes, and writes it only when the file is missing or holds an earlier tree.
SENTINEL = '''"""Fail when declared FlowGuard intent was not collected."""


def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel

    sentinel(request.config)
'''
# The sentinel FlowGuard 2.0 to 5.0.1 wrote; its tree equals SENTINEL's.
EARLIER_SENTINELS = ('''"""Fail when declared FlowGuard intent was not collected."""
def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel
    sentinel(request.config)
''',)

PROJECT_RULES = '''<!-- flowguard:start -->
## FlowGuard rules for the project agent
1. Pipe the task verbatim to `python -m flowguard new-task -`. For a small tweak or awkward quoting, use `python -m flowguard new-task`. Read the brief before editing.
2. Run the project's tests. FlowGuard prints last; when the output was cut, read it with `python -m flowguard show --last`. `python -m flowguard show NAME` explains any name.
3. `red` means your change broke a recorded agreement: fix the code. An `except=`, a removed flowguard comment or a `.flowguard/known.toml` edit that clears it loosens the agreement, which is the owner's decision. Include every `loosened` and `recorded:` line in your report to the owner.
4. `known` and `before` were there before your task; after `->` each line says what is known and who decides. `standing backlog` is non-blocking. Work on unrelated historical files only when the owner asks for that cleanup. You choose when to raise an open question with the owner.
5. `changed` means a function with an agreement (a `flowguard: same NAME` mark or a rule's home) returned a different result for the input shown. Fix it or explain the intended change. `impact`, `not compared` and `not checked in this run` do not fail tests. Before handing over, test or inspect each agreement or ledger file the last two kinds name: nothing verified it.
6. When you find two places that must agree, mark each with `flowguard: same NAME` in the same change; record a problem only the owner can decide in `.flowguard/known.toml` with `act = "ask"` (`known add` writes one). Keep a one-place bug fix covered by an ordinary regression test, outside FlowGuard agreements.
7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text. When the owner picks from options you offered, store the reply with them (`--offer FILE --picked TEXT`), the options as your words and the pick as the owner's. Keep `.flowguard/rules.toml` current, each rule's source quoting those words.
<!-- flowguard:end -->
'''


# The commands and the line `--help` gives each.
COMMANDS = {
    'show': 'Find agreements, writers, readers, copies and rules of a name or of "what it decides"',
    'check': 'Recheck the affected rules and tests with pytest; --static runs the map checks without tests',
    'init': 'Wire FlowGuard into this project: pytest plugin, sentinel, CI fragment, rules block, npm test files',
    'new-task': 'Start the next task: record HEAD as the task baseline, then print the brief',
    'ledger': 'The fallback ledger: handlers that may end without raising',
    'req': "Store, list or retire the owner's own words, byte for byte",
    'docs': 'Rewrite the generated regions of Markdown files (<!-- flowguard: generate ... -->) from the map',
    'known': 'Record an open matter in .flowguard/known.toml: known add FINDING --act ACT --why TEXT',
}

# The commands 5.0 removed, by their first word, each with the name its usage line gave it; what a project used them
# for is done by NEW_COMMANDS (`Removed`). The removed options are `_RemovedOption`s of their command's parser.
NEW_COMMANDS = 'python -m flowguard new-task, check or show NAME'
REMOVED_COMMANDS = {'anchor': 'anchor draft', 'model': 'model draft', 'try': 'try', 'watch': 'watch',
                    'compare': 'compare'}
# The top-level commands of FlowGuard 0.70 to 1.4: the releases that had each (`ERAS`, which init names in an AGENTS.md
# that still asks for one), the release that removed it, and the command that now does what a project used it for.
# `main` refuses each as it refuses REMOVED_COMMANDS (PEMEL17-22: a skill bundled with 0.7x told agents to run
# `read --find`); 5.0.1 gave argparse's `invalid choice` for most, and `status` and `where` exited 0 with a note.
EARLIER_COMMANDS = {
    'read': ('0.70-0.75', '1.0', 'python -m flowguard show "words"'),
    'change': ('0.70-0.75', '1.0', 'python -m flowguard check'),
    'map': ('0.70-0.75', '1.0', 'python -m flowguard show NAME or check --static'),
    'target': ('0.70-0.75', '1.0', 'python -m flowguard new-task or check'),
    'template': ('0.70-1.4', '2.0', 'python -m flowguard init'),
    'release': ('0.70-1.4', '2.0', 'python -m flowguard check --all'),
    'status': ('0.71-1.4', '2.0', 'python -m flowguard, which prints the brief'),
    'where': ('0.71-1.4', '2.0', 'python -m flowguard show "words"'),
    'decide': ('0.75-1.4', '2.0', 'python -m flowguard req add FILE --id R<n>'),
    'draft': ('1.2-1.4', '2.0', 'python -m flowguard show NAME'),
}


class Removed(ValueError):
    """A command or option a FlowGuard release removed (5.0, or for EARLIER_COMMANDS 1.0 or 2.0): `main` exits 2 with
    the one line `flowguard: <what> was removed in <release> -> <replacement>` on stderr. The removed command never
    runs: its use is neither ignored nor read as another command."""
    def __init__(self, what, replacement, release='5.0'):
        super().__init__(f'{what} was removed in {release} -> {replacement}')


class _RemovedOption(argparse.Action):
    """An option a release removed (hidden from --help): naming it, with or without a value, raises `Removed`, whatever
    else the command line holds. `what` may hold `{value}`, the value given."""
    def __init__(self, option_strings, dest, *, what, replacement, release='5.0', nargs='?', **options):
        super().__init__(option_strings, dest, nargs=nargs, help=argparse.SUPPRESS, **options)
        self.what, self.replacement, self.release = what, replacement, release

    def __call__(self, parser, namespace, values, option_string=None):
        raise Removed(self.what.format(value=values if isinstance(values, str) else '').strip(),
                      self.replacement, self.release)


class _KindOption(_RemovedOption):
    """`req add --kind KIND` (hidden): 4.3 announced only `glossary` and `adoption` for removal, which raise `Removed`;
    `request`, the 4.3 default and the only kind 5.0 stores, is accepted and changes nothing. Any other value is no
    kind, as in 4.3."""
    def __init__(self, option_strings, dest, **options):
        super().__init__(option_strings, dest, nargs=None, **options)

    def __call__(self, parser, namespace, values, option_string=None):
        if values in ('glossary', 'adoption'):
            super().__call__(parser, namespace, values, option_string)
        elif values != 'request':
            parser.error(f"argument --kind: invalid choice: {values!r} (choose from 'request')")


def _spelled(word):
    """One word of a printed command: bare when every shell reads it as it is, else in double quotes, which
    cmd.exe, PowerShell and POSIX shells all read (README: `show "what it decides"`); single quotes are not
    quotes in cmd.exe."""
    return word if re.fullmatch(r'[\w.:/@=,+%-]+', word) else json.dumps(word, ensure_ascii=False)


def _limit(lines, budget, more='show RULE for the complete result'):
    """The first `budget` lines; the last says how many lines and red lines (a line that starts as one)
    are left out and the command `more` that prints them."""
    if len(lines) <= budget:
        return lines
    kept = lines[:max(0, budget - 1)]
    hidden = lines[len(kept):]
    reds = sum(line.startswith(('red ', 'red: ')) for line in hidden)
    return kept + [f'... {len(hidden)} more lines' + (f' ({reds} red)' if reds else '') + ': ' + more]


def _map_notice(graph):
    coverage = graph.capabilities()
    foreign = {name: row for name, row in coverage.get('languages', {}).items() if name != 'python'}
    unsupported = coverage.get('unsupported_files', [])
    root_diagnostics = coverage.get('root_diagnostics', [])
    if not foreign and not unsupported and not root_diagnostics:
        return ''
    parts = [f'{name} {row["parsed"]}/{row["files"]} parsed' for name, row in sorted(foreign.items())]
    if unsupported:
        parts.append(f'{len(unsupported)} unsupported source files (first: {unsupported[0]})')
    lines = ['Map: ' + '; '.join(parts) + '; static facts, foreign native-home execution not verified.'] if parts else []
    lines.extend(f'Map import roots: {row["subject"]}: {row["error"]}' for row in root_diagnostics)
    return '\n'.join(lines)


BRIEF_LINES = 8            # design 4.7: the one FlowGuard output an agent surely reads before it writes code
BRIEF_RULES = 4
BRIEF_KNOWN = 2


def brief_layout(*, head, rules, instructions, records, facts, known, budget=BRIEF_LINES):
    """Choose the space each producer gets without rendering text or reading project data."""
    available = dict(head=head, rules=rules, instructions=instructions, records=records, facts=facts, known=known)
    slots = dict.fromkeys(available, 0)
    # The first rule competes only with the baseline heading, followed by instructions and records. Extra
    # startup notes share the priority of other facts but still appear next to the heading.
    for group, limit in (('head', 1), ('rules', 1), ('instructions', 1), ('records', 1),
                         ('head', max(0, head - 1)), ('facts', facts), ('known', BRIEF_KNOWN), ('rules', BRIEF_RULES - 1)):
        used = min(budget, limit, available[group] - slots[group])
        slots[group] += used
        budget -= used
    return slots


def _brief(cfg, data, baseline, note, *, runs, structure=(), records='', notices=(),
           past_ledger=None, current_ledger=None, budget=BRIEF_LINES, compare_questions=None, parsed_catalog=None,
           task=''):
    """Describe the baseline, recorded rules, open matters, current instructions and last results in eight lines."""
    from . import docs
    from .sources import catalog, catalog_matches, rule_wordings
    version = '.'.join(__version__.split('.')[:2])
    first = f'FlowGuard {version} brief, baseline {baseline[:12] if baseline else "none (no Git commit)"}'
    if baseline:
        first += " (the change is this whole working tree's difference from it)"
    head = [first + ('; ' + note.removeprefix('baseline: ') if note else ''), *notices]
    found = catalog(cfg) if parsed_catalog is None else parsed_catalog
    waiting = _known_order(entry for entry in found.known.values() if entry.act not in ('ignore', 'reviewed'))
    last = next((run for run in runs if run['scope'] in (cache.REPO, cache.PARTIAL) and run['stamp'] is not None), None)
    if note.startswith('baseline: task start,') and last and (metrics := last.get('timing')):
        head.append(_covered(metrics, last['seconds']))
    reds, failed = _brief_reds(cfg, data)
    before, still = _last_reds(cfg, baseline, runs, data['collection'], reds['result_rules'], past_ledger=past_ledger)
    selection, current = _brief_selection(last, data['attempt'], failed)
    tail = [f'{before} red from the previous task are now before'] if before else []
    tail += [text for text in (_red_tail(still, runs, last, reds, data['collection']), _failed_tail(current, runs)) if text]
    if history := _past_ledger_tail(past_ledger, current_ledger):
        tail.append(history)
    has_last_run_fact = bool(tail)
    fact_commands = ['python -m flowguard show --last'] if has_last_run_fact else []
    if history:
        fact_commands.append('python -m flowguard ledger check')
    if found.issues:
        fact_commands.append('python -m flowguard show rules')
        tail.append(f'{len(found.issues)} invalid entries in .flowguard/rules.toml or known.toml: python -m flowguard show rules')
    elsewhere = request_checkout_lines(cfg.root)
    facts = []
    if elsewhere:
        location = elsewhere[0]
        if len(location.splitlines()) > 1:
            location = repr(location)
        if len(elsewhere) > 1:
            location += f' (+{len(elsewhere) - 1} other locations: python -m flowguard req list)'
        facts.append((location, 'archive location', 'python -m flowguard req list'))
    facts.extend((line, 'structure note', 'python -m flowguard check --static --all') for line in structure)
    if selection:
        facts.append((selection, 'last-run fact', 'python -m flowguard show --last'))
    if tail:
        facts.append(('; '.join(tail), 'last-run fact' if has_last_run_fact else 'catalog error',
                      '; '.join(fact_commands)))

    instruction_files = _project_rule_files(cfg)
    stale, unreadable = _stale_rules(cfg, instruction_files=instruction_files)
    instructions = [(f'{error}; its FlowGuard rules block is not compared', f'python -m flowguard show {file}')
                    for file, error in unreadable.items()]
    if stale:
        changed = sorted({number for numbers in stale.values() for number in numbers})
        plural = len(stale) > 1
        subject = ' and '.join(stale) + (' hold FlowGuard rules blocks' if plural else ' holds a FlowGuard rules block')
        verb = 'differ' if plural else 'differs'
        rewrite = 'python -m flowguard init rewrites ' + ('them' if plural else 'it')
        if len(changed) > 1:
            detail = f'({version}, rules {",".join(map(str, changed))}): {rewrite}'
        else:
            detail = f'from the one FlowGuard {version} writes: {rewrite}'
            if changed:
                detail += f'; rule {changed[0]} differs'
        instructions.append((f'{subject} that {verb} {detail}',
                             '; '.join(f'python -m flowguard show {file}' for file in stale)))
    if _partial_installation(cfg, instruction_files=instruction_files):
        instructions.append((NO_RULES_BLOCK, 'python -m flowguard show AGENTS.md'))

    delivered_rules = ()
    wordings = tuple(rule_wordings(found.rules.values(), cfg, brief=True)) if budget > 1 else ()
    agents = instruction_files['AGENTS.md']
    if agents is None or agents[0] is not None:
        owner = docs.read_owner_region('' if agents is None else agents[0][0])
        notice, delivered_rules = docs.owner_instruction(cfg, found.rules.values(), owner, wordings=wordings)
        if notice:
            message, step = notice
            instructions.insert(0, (f'{docs.OWNER_INSTRUCTIONS}: {message} -> {step}',
                                    'python -m flowguard check --static --all'))
    if any(rule.every_task for rule in found.rules.values()):
        if notice := _claude_import_notice(cfg, instruction_files['CLAUDE.md']):
            instructions.append((notice, 'python -m flowguard show AGENTS.md'))

    priority, broken, ordinary = [], [], []
    for said in wordings:
        if said.rule.every_task:
            if said.rule.id not in delivered_rules or said.holds is False:
                priority.append(said)
        elif said.source.rids and said.holds is False and not said.unverified:
            broken.append(said)
        else:
            ordinary.append(said)
    invalid = sum(issue.name.startswith('rules-entry:') for issue in found.issues)
    rule_count = len(found.rules) + invalid
    invalid_note = f' ({invalid} invalid)' if invalid else ''
    visible_rules = priority + broken
    slots = brief_layout(head=len(head), rules=len(visible_rules) + len(ordinary) or bool(rule_count), instructions=len(instructions),
                         records=bool(records), facts=len(facts), known=len(waiting), budget=budget)
    rule_slots = slots['rules']
    # Never let a match take a slot from a warning or from another section of the brief.
    tentative = set()
    if task and len(visible_rules) < rule_slots:
        matched = catalog_matches((said.rule for said in ordinary), task, cfg, brief_wordings=ordinary)
        tentative = {said.rule.id for said in matched}
        visible_rules.extend(matched)
    visible_rules.extend(said for said in ordinary if said.rule.id not in tentative)
    shown = [_rule_line(said, rule_count - rule_slots if index == rule_slots - 1 else 0,
                        invalid_note if index == rule_slots - 1 else '', every_task=said.rule.every_task,
                        tentative=said.rule.id in tentative)
             for index, said in enumerate(visible_rules[:rule_slots])]
    if rule_slots and not shown:
        shown = [f'{rule_count} owner rules: python -m flowguard show rules{invalid_note}']
    known_slots = slots['known']
    visible = waiting[:known_slots]
    ask = [entry for entry in visible if entry.act == 'ask']
    aged = compare_questions(ask, found.known_bytes) if ask and compare_questions is not None else ()
    known = [_brief_line(' '.join(_known_brief(entry, runs).splitlines()),
                         len(waiting) - known_slots if index == known_slots - 1 else 0,
                         before_suffix=' (code changed)' if entry.id in aged else '')
             for index, entry in enumerate(visible)]
    heading = head[:slots['head']]
    if slots['head'] < len(head):
        # The reason for recording the baseline and its context may be visible only during this brief.
        heading[-1] += '; ' + '; '.join(head[slots['head']:])
    lines = [*heading, *shown, *known]
    if slots['records']:
        lines.append('records: ' + records)
    lines.extend(line for line, _, _ in facts[:slots['facts']])
    hidden_instructions = instructions[slots['instructions']:]
    instruction_commands = '; '.join(dict.fromkeys(command for _, command in hidden_instructions))
    if slots['instructions']:
        suffix = f' (+{len(hidden_instructions)} more: {instruction_commands})' if hidden_instructions else ''
        lines.append(instructions[0][0] + suffix)

    hidden = Counter((label, command) for _, label, command in facts[slots['facts']:])
    omitted = [
        (rule_count if not rule_slots else 0, 'owner rule', 'python -m flowguard show rules'),
        (len(waiting) if not known_slots else 0, 'known', 'python -m flowguard show rules'),
        (bool(records) - slots['records'], 'records note', 'python -m flowguard check --static --all'),
        (len(hidden_instructions) if not slots['instructions'] else 0, 'instruction', instruction_commands),
        *((count, label, command) for (label, command), count in hidden.items()),
    ]
    total = sum(count for count, _, _ in omitted)
    if total:
        details = ', '.join(f'{count} {label}{"s" if count != 1 and label != "known" else ""} ({command})'
                            for count, label, command in omitted if count)
        lines[-1] += f'; +{total} more: {details}'
    return [' '.join(line.splitlines()) for line in lines]


def _covered(metrics, seconds):
    """The size of the last measured run as its receipt counted it (`signals.COUNTED`): the changed agreement functions
    it observed; a receipt written before 7.0 counted every changed function its comparison observed, in its words."""
    from .signals import COUNTED
    changed, files = metrics['changed'], metrics['files']
    if metrics.get('counted') != COUNTED:
        return f'the last run covered {changed} changed functions in {files} files in {seconds:.1f} s'
    return (f'the last run covered {changed} changed agreement function{"s" * (changed != 1)} in {files} '
            f'file{"s" * (files != 1)} in {seconds:.1f} s')


@timed_step('baseline preview')
def _baseline_preview(cfg, baseline, *, task_summary=None, ledger_recheck=None, keep_graph=None, inventory=True):
    """Record source evidence for the brief and name a few sites without running application code."""
    from ..structure.extract import OptionalReaderUnavailable
    from . import anchors, ledger, owners
    try:
        with ExitStack() as opened:
            graph = opened.enter_context(closing(build(cfg.root, roots=cfg.roots)))
            if not inventory:
                keep_graph(graph, opened)
                return []
            evidence = _task_preview_proof(cfg, baseline, graph.con) if task_summary is not None else None
            found = owners.static_findings(cfg, graph, anchors.collect(graph), baseline)
            examples = ledger.fallback_preview(cfg, graph, limit=3, unregistered=True, include_empty=False)
            if examples:
                found.summary['unregistered_example'] = examples[0].strip()
            checked_ledger = ledger.evaluate(cfg, graph, baseline=baseline) if ledger_recheck is not None and evidence else None
            stable = evidence is not None and _task_preview_proof(cfg, baseline, graph.con) == evidence
            if stable and checked_ledger is not None:
                ledger_recheck.append(checked_ledger)
            with graph.con:
                cache.save_structure(graph.con, found.summary)
                if stable and (not evidence.startswith('tree:') or found.summary['backlog_clean']):
                    cache.save_task_preview(graph.con, found.summary, evidence)
            if task_summary is not None:
                task_summary.update(found.summary)
            if keep_graph is not None:
                keep_graph(graph, opened)
    except OptionalReaderUnavailable as error:
        return [f'Baseline preview unavailable: {error}']
    issues = {issue.name: issue for issue in found.issues}
    structure = []
    for name, short in found.summary['backlog'][:3]:
        issue = issues.get(name)
        places = [location for _, place, _, _ in issue.parts
                  for location in (place if isinstance(place, tuple) else (place,)) if location] if issue else []
        structure.append(_brief_line(f'  {short}' + (f' ({", ".join(places[:2])})' if places else '')))
    if not (structure or examples):
        return []
    return ['Existing risks in the baseline preview. Recorded risks do not make current tests red.', *structure,
            *(['Existing unregistered fallback examples. Run python -m flowguard ledger init to record them.',
               *map(_brief_line, examples)] if examples else [])]


def _preview_revision(root, baseline, direct_inputs):
    """Use a Git tree across commits, or bind a proved working-tree preview to this exact commit."""
    from ..map.common import git_renames, git_run
    overrides = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_REPLACE_REF_BASE',
                 'GIT_GRAFT_FILE', 'GIT_SHALLOW_FILE')
    if not baseline or any(name in os.environ for name in overrides):
        return None
    metadata = os.fsdecode(git_run(root, 'rev-parse', 'HEAD', '--is-shallow-repository', '--git-common-dir',
                                   '--show-prefix').stdout)
    if len(parts := metadata.splitlines()) != 4:
        return None
    head, shallow, common, prefix = parts
    if head != baseline or shallow not in ('true', 'false') or (root / common / 'info/grafts').exists():
        return None
    if git_run(root, 'for-each-ref', '--format=%(refname)', 'refs/replace').stdout:
        return None
    status = git_run(root, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=none',
                     '--ignored=matching', '--no-renames').stdout
    caches = {b'__pycache__', b'.pytest_cache', b'.mypy_cache', b'.ruff_cache', b'node_modules', b'.venv'}
    changes, changed_paths = [], set()
    for entry in filter(None, status.split(b'\0')):
        kind, path = entry[:3], entry[3:]
        if kind == b'!! ' and (path.startswith(b'.flowguard/cache/') or caches.intersection(path.split(b'/'))):
            continue
        # A resolver can consult an ignored file (e.g. tsconfig.json). Only accept ignored inputs read below.
        name = os.fsdecode(path)
        if prefix or (kind == b'!! ' and name not in direct_inputs):
            return None
        changes.append(entry)
        changed_paths.add(name)
    # Git omits assume-unchanged/sparse paths from ordinary status.
    flags = git_run(root, 'ls-files', '-v', '-z').stdout.split(b'\0')
    if any(entry and entry[:2] != b'H ' for entry in flags):
        return None
    if not changes and shallow == 'false':
        tree = git_run(root, 'rev-parse', '--verify', baseline + '^{tree}').stdout.decode('ascii').strip()
        return ('tree', tree), changed_paths, False
    boundaries = b''
    if shallow == 'true':
        path = root / os.fsdecode(git_run(root, 'rev-parse', '--git-path', 'shallow').stdout).rstrip('\r\n')
        if not path.is_file() or not (boundaries := path.read_bytes()):
            return None
    renames = sorted(git_renames(root, baseline).items()) if changes else ()
    return ('worktree', baseline, sorted(changes), renames, boundaries), changed_paths, shallow == 'true'


@timed_step('baseline preview proof')
def _task_preview_proof(cfg, baseline, con):
    """Tie the small rendered inventory to a Git tree and its live analysis inputs."""
    try:
        return _task_preview_inputs(cfg, baseline, con)
    except (OSError, MapError) as error:
        print(f'FlowGuard cannot verify saved baseline preview: {error}', file=sys.stderr)
        return None


def _task_preview_inputs(cfg, baseline, con):
    from ..map.common import sha256_bytes
    from ..structure import store
    from . import deps, ledger, sources
    direct_inputs = {sources.RULES, sources.KNOWN, ledger.LEDGER, 'pyproject.toml'}
    revision = _preview_revision(cfg.root, baseline, direct_inputs)
    if revision is None:
        return None
    identity, changed_paths, shallow = revision
    disk = store._files(cfg.root)
    inventory = {name: digest for name, digest in con.execute('SELECT path,sha FROM file')}
    current_reader = con.execute("SELECT v FROM meta WHERE k='reader_digest'").fetchone()
    if inventory != disk['shas'] or current_reader != (disk['tool'],):
        return None
    plan = store._plan(con, cfg.root, disk, cfg.roots, False, {'syspath': {}, 'installed': {}})
    if plan['changes'] or plan['root_diagnostics']:
        return None

    # Git clean filters can hide changes to raw checkout bytes. Also read the conventional inputs
    # used outside the file list and verify the actual authority of every live catalog citation.
    root = cfg.root
    files = {file for file in disk['files'] if file.endswith('.md') or Path(file).name in store.rootmod.CONFIGS}
    files.update(direct_inputs | changed_paths)
    inputs = []
    catalog_bytes = {}
    for file in sorted(files):
        path = root / file
        value = None
        raw = None
        if path.is_file():
            if not path.resolve().is_relative_to(root):
                return None
            raw = disk['blobs'].get(file)
            if raw is None:
                # Unknown changed binaries are outside the cheap preview proof if large.
                if file in changed_paths and path.stat().st_size > 4 * 1024 * 1024:
                    return None
                raw = path.read_bytes()
            value = sha256_bytes(raw)
        elif file in changed_paths and path.is_dir():
            return None
        inputs.append((file, value))
        if file in (sources.RULES, sources.KNOWN):
            catalog_bytes[file] = raw
    catalog = sources._read_catalog(cfg, None, contents=catalog_bytes)
    citations = [sources.parse(entry.source, strict=True) for entry in (*catalog.rules.values(), *catalog.known.values())
                 if entry.source]
    request_citations = [source.rids[0] for source in citations if source.kind in ('request', 'picked')]
    if shallow and request_citations:
        return None  # The tree alone cannot establish the archived words' first addition.
    if citations:
        archive = sources.shared_archive(root)
        archive.read(request_citations)
        if any(sources._problem(source, cfg, archive, baseline=baseline) is not None for source in citations):
            return None
    # This route reads source without executing it. Distinguish tool revisions and parser versions,
    # not unrelated interpreter flags (a direct caller and python -B produce the same preview).
    package = Path(__file__).resolve().parents[1]
    engine = [(file.relative_to(package).as_posix(), deps.file_digest(file)) for file in sorted(package.rglob('*.py'))]
    proof = (identity, sys.version, __version__, engine, disk['tool'], sorted(disk['shas'].items()), disk['files'],
             inputs, plan['found_roots'], tuple(map(str, cfg.roots)))
    return identity[0] + ':' + deps.digest(proof)


def _baseline_risk_line(inventory, legacy, example):
    """Use the full inventory count and fit whole names from different kinds of risk."""
    from .owners import _counted

    start = 'Baseline risks: '
    end = ' -> recorded risks do not block tests'
    structure = _counted(len(inventory), 'historical structure issue') if inventory else ''
    fallback = ''
    if legacy['total']:
        fallback = f'{_counted(legacy["total"], "unreviewed legacy fallback")} ({legacy["example"]})'
    elif example:
        fallback = f'unregistered fallback example {example}'
    if not (structure or fallback):
        return []
    kinds = {}
    for name, short in inventory:
        kinds.setdefault(name.partition(':')[0], short)
    representatives = [kinds.get('declarations'),
                       next((short for kind, short in kinds.items() if kind not in ('declarations', 'writers')), None),
                       kinds.get('writers'), *kinds.values()]
    names = []
    limit = BRIEF_WIDTH - len(start + end + ', '.join(filter(None, (structure, fallback)))) - len(' ()')
    for name in dict.fromkeys(filter(None, representatives)):
        if len(', '.join([*names, name])) <= limit:
            names.append(name)
    if names:
        structure += ' (' + ', '.join(names) + ')'
    return [_brief_line(start + ', '.join(filter(None, (structure, fallback))), tail=end)]


def _task_backlog(cfg, baseline, *, refresh, scope, keep_graph, ledger_recheck=None):
    from . import ledger, sources
    from ..structure.api import MapHandle
    summary = cache.structure_summary(cfg) or {}
    ledger_enabled = ledger.path(cfg).is_file()
    has_inventory = 'backlog' in summary
    if not refresh and (not has_inventory or cache.structure_baseline(summary) != baseline):
        return (), False, False, None
    parsed_catalog = None
    preview_needed = refresh and (has_inventory or ledger_enabled or (cfg.root / 'tests/test_flowguard_intent.py').is_file())
    if refresh and not preview_needed and (cfg.root / sources.KNOWN).is_file():
        parsed_catalog = sources.catalog(cfg)
        preview_needed = any(entry.act == 'reviewed' for entry in parsed_catalog.known.values())
    if refresh and not preview_needed:
        from .docs import documents
        preview_needed = bool(documents(cfg.root, references=True, first=True))
    if preview_needed:
        parsed_catalog = None  # The brief reads live records after checking or reusing the preview.
        held = cache.reuse_task_preview(cfg, baseline, lambda con: _task_preview_proof(cfg, baseline, con), scope)
        if held is None:
            summary = {}
            preview = _baseline_preview(cfg, baseline, task_summary=summary, keep_graph=keep_graph,
                                        ledger_recheck=ledger_recheck if ledger_enabled else None)
            if 'backlog' not in summary or cache.structure_baseline(summary) != baseline:
                return preview, False, True, None
        else:
            summary, con = held
            keep_graph(MapHandle(cfg.root, cfg.cache / 'map.sqlite', {}, _read_connection=con))
    inventory = summary.get('backlog', ())
    legacy = ledger.unreviewed_production(cfg)
    example = summary.get('unregistered_example') if not ledger_enabled else ''
    return _baseline_risk_line(inventory, legacy, example), 'backlog' in summary, False, parsed_catalog


def screen(cfg, *, new_task=False, task=''):
    """The brief. It keeps the task baseline while HEAD descends from it, and on a detached HEAD moves or records
    none; `new_task` (`new-task`) starts the next task at HEAD, a detached one too."""
    from .health import brief_content
    from .history import known_pins
    from ..structure.store import MapCacheError
    map_upgrade, task_notice = [], []
    with timed_step('task baseline'):
        try:
            baseline, note = cache.remember_baseline(cfg, new_task=new_task, map_upgrade=map_upgrade, notice=task_notice)
        except MapCacheError as error:
            if new_task and error.corrupt and error.path.name == 'map.sqlite':
                raise MapError(f'{error} -> delete .flowguard/cache/map.sqlite (rebuilt on the next run; '
                               'the task start and last runs are in task.sqlite), then python -m flowguard new-task') from error
            raise
    vacuum = cache._vacuum_map(cfg) if new_task and baseline is not None else ''
    with timed_step('task brief'):
        with ExitStack() as scope:
            graph = None

            def keep_graph(value, opened=None):
                nonlocal graph
                graph = value
                if opened is not None:
                    scope.enter_context(opened.pop_all())

            def changed_questions(entries, raw):
                if baseline is None or preview_unavailable:
                    return ()
                if graph is None:
                    _baseline_preview(cfg, baseline, keep_graph=keep_graph, inventory=False)
                if graph is None:
                    return ()
                generation = cache.map_generation(graph) if not graph._read_only else None
                pins = known_pins(cfg, graph, entries, raw=raw)
                if not graph._read_only and (generation is None or cache.map_generation(graph) != generation):
                    return ()
                return {identifier for identifier, pin in pins.items() if pin.state == 'stale'}

            data, runs = cache.read(cfg), cache.read_runs(cfg)
            past_ledger = _past_static_ledger(runs, baseline)
            ledger_recheck = [] if past_ledger is not None else None
            risks, merged, preview_unavailable, parsed_catalog = _task_backlog(
                cfg, baseline, refresh=new_task, scope=scope, keep_graph=keep_graph, ledger_recheck=ledger_recheck)
            structure, records = brief_content(cfg, include_structure=not merged)
            notices = cache.cache_notices(cfg, upgraded_from=next(iter(map_upgrade), None)) + task_notice
            lines = _brief(cfg, data, baseline, note, runs=runs, structure=(*risks, *structure), records=records,
                           notices=notices, past_ledger=past_ledger,
                           current_ledger=ledger_recheck[0] if ledger_recheck else None,
                           compare_questions=changed_questions if new_task else None, parsed_catalog=parsed_catalog,
                           task=task)
        from .differences import display
        display('\n'.join(lines))
    if vacuum:
        print(vacuum, file=sys.stderr)
    return int(bool(data['summary']['errors']))


def _candidate(candidate, full):
    if full:
        return json.dumps(candidate, ensure_ascii=False)
    return f'{candidate["id"]} {candidate.get("file", "")}:{candidate.get("line", "?")}: {candidate.get("reason", "source similarity only")}'


def _candidate_lines(found, full, prefix):
    candidates = found['candidates']
    visible = candidates if full else candidates[:3]
    result = [prefix + _candidate(candidate, full) + (' [lead]' if not full else '') for candidate in visible]
    if len(visible) < len(candidates):
        result.append(f'{len(candidates) - len(visible)} more source candidates; show --full for all pointers')
    return result


def _anchor_targets(index, references, graph=None):
    found = {}
    for reference in references:
        canonical = graph.canonical(reference) if graph is not None and ':' in reference else reference
        for anchor in index.entries:
            if reference == anchor.name or anchor.target in (reference, canonical):
                found[anchor.name, anchor.target, anchor.kind] = anchor
    return sorted(found.values(), key=lambda a: (a.name, a.file, a.target_line, a.kind))


AGREEMENT_KINDS = ('sensor', 'literal', 'owner')      # same (and ref), writers, together


def _field_agreement(anchor):
    """Whether a source anchor is a writers or together agreement on a field: it marks no function."""
    return anchor.kind == 'owner' and not anchor.qual


def _calibration_inputs(graph, anchors):
    """Calibration input places and static lookup gaps, resolved once per distinct selector."""
    from .sources import named_test

    problems = {}
    for anchor in anchors:
        selector = anchor.calibrated_by
        if selector:
            if selector not in problems:
                _, problems[selector] = named_test(graph, selector)
            if problem := problems[selector]:
                yield f'{anchor.file}:{anchor.line}', problem


def _linked_tests(graph, index, node):
    """Exact declared links. A stale selector remains visible alongside its diagnostic."""
    linked = [a for a in index.entries if a.calibrated_by and a.target == node['id']]
    if not linked:
        return
    yield from dict.fromkeys(f'test link at {a.file}:{a.line}: calibrated_by={a.calibrated_by} (name only)'
                             for a in linked)
    for place, reason in _calibration_inputs(graph, linked):
        yield f'input problem at {place}: calibrated_by {reason}'


def _test_link_lines(entries, selector, *, query=None):
    labels = [f'rule.{key}' for key, tests in entries.test_links.items() if selector in tests]
    if labels and query and '::' in query:
        from .sources import parse_test_name
        test, problem = parse_test_name(query)
        if not problem and test.param is not None:
            return [f'test function {selector} links to {label} (name only; check this input separately)'
                    for label in labels]
    return [f'test link for {label} (name only)' for label in labels]


def _declared_test_cases(graph, index, query, full):
    """Suggest selectors to look up without assigning any case's agreement to the whole test."""
    from ..structure.readers.registry import language_for
    from .sources import named_test, parse_test_name

    family, problem = parse_test_name(query)
    if problem or family.param is not None or language_for(family.path) != 'python':
        return []
    candidates = {}
    for anchor in index.entries:
        selector = anchor.calibrated_by
        if selector and '[' in selector:
            case, issue = parse_test_name(selector)
            if not issue and case.param is not None and case.names == family.names:
                candidates.setdefault(case.path, set()).add(selector)
    if not candidates:
        return []
    target, problem = named_test(graph, query)
    cases = candidates.pop(family.path, set())
    if target:
        for names in candidates.values():
            alias, _ = named_test(graph, min(names))
            if alias and alias['id'] == target['id']:
                cases.update(names)
    if not cases:
        return []
    lines = [f'declared case (name only): {case}' for case in sorted(cases)]
    notice = [f'input problem at {query}: {problem}'] if problem else []
    return notice + (lines if full else _limit(lines, 4, f'python -m flowguard show {_spelled(query)} --full'))


def _test_link_target(graph, index, entries, query, *, full=False):
    """Follow a printed selector exactly. A declaration cannot prove collection or an assertion."""
    from ..structure.readers.registry import language_for
    from .sources import named_test

    matches = [a for a in index.entries if a.calibrated_by == query]
    rules = _test_link_lines(entries, query)
    if not matches and not rules:
        return None, _declared_test_cases(graph, index, query, full)
    lines = list(dict.fromkeys(f'test link for {a.name} at {a.file}:{a.qual} (name only)' for a in matches))
    if language_for(query.partition('::')[0]) != 'python':
        return None, lines + rules
    target, problem = named_test(graph, query)
    if problem:
        lines.append(f'input problem at {query}: {problem}')
        lines.extend(rules)
    return target, lines


def _source_pointers(index, references, graph, *, full=False):
    from ..structure.readers.registry import ECMA, language_for
    anchors = _anchor_targets(index, references, graph)
    lines = []
    for anchor in anchors:
        # A writers or together agreement marks no function: its place alone, not the map's module id with an empty
        # symbol (`typescript/backend/src/services/x.ts: backend/src/services/x.ts:205`).
        target = '' if _field_agreement(anchor) else anchor.target + ' '
        lines.append(f'anchor {anchor.name} -> {target}{anchor.file}:{anchor.target_line or anchor.line}'
                     + (f'; calibrated_by={anchor.calibrated_by}' if anchor.calibrated_by else ''))
        if full:
            lines.append(f'  {anchor.kind}; source comment L{anchor.line}; '
                         + ', '.join(f'{p.name}: {p.source_type} [{p.unit}]' for p in anchor.parameters))
    for reference in references:
        if reference.startswith('unresolved:'):
            lines.append('navigation unknown: ' + reference)
        elif not _anchor_targets(index, [reference], graph):
            lines.append(f'anchor {reference}: not found in the current source index')
    # Rules and the anchors they name can share a name. Keep both views of a group consistent.
    for name in dict.fromkeys(a.name for a in anchors if a.kind == 'sensor' and a.name in references):
        copies = [a for a in index.named(name, 'sensor') if a.qual and a.source_role == 'production']
        if (len({a.target for a in copies if a.file.endswith('.py')}) >= 2
                or len({a.target for a in copies if language_for(a.file) in ECMA}) >= 2):
            lines.append(f'Input limits for same {name}: comparison does not vary string lengths or nested numbers '
                         'in recorded inputs. If relevant, test just below, at and above the limit against the rule.')
    lines.extend(f'input problem at {place}: calibrated_by {problem}' for place, problem in _calibration_inputs(graph, anchors))
    names = {a.name for a in anchors}
    issues = [i for i in index.issues if i.name in names] + [i for a in anchors for i in a.issues]
    lines.extend(dict.fromkeys(f'{issue.level} anchor {issue.name}: {issue.message}' for issue in issues))
    return anchors, lines


def _copy_pointers(graph, index, anchors, homes, words, full):
    excluded = set(homes) | {a.target for a in anchors}
    targets = list(dict.fromkeys([*homes, *(a.target for a in anchors
                 if a.source_role == 'production' and a.kind in {'sensor', 'event'})]))
    candidates, lines = {}, []
    for target in targets:
        # An anchor's target is bound already: its reason not to search names no binding step (a rule's home keeps it).
        found = graph.search_homes(target, not_same=excluded, words=words, k=None,
                                   bound=target in {anchor.target for anchor in anchors})
        if not found['searched']:
            lines.append(found['reason'])
        from .owners import look_alikes      # static copy candidates, the same ones check runs for an owner
        registered = {a.target for a in index.entries if a.kind == 'sensor'}
        alike = look_alikes(load_config(graph.root), graph, target, excluded | registered, notices=lines)
        for candidate in [*found['candidates'], *alike]:
            node = graph.node(candidate['id'])
            if node:
                candidate = dict(candidate, file=node['file'], line=node['line'])
            old = candidates.get(candidate['id'])
            rank = lambda row: (row.get('strength') == 'strong', row.get('score', 0))   # a site match over a look-alike
            if old is None or rank(candidate) > rank(old):
                candidates[candidate['id']] = candidate
    found = dict(candidates=sorted(candidates.values(), key=lambda row: (-row.get('score', 0), row['id'])))
    return _unsearched(lines) + _candidate_lines(found, full, 'lead unbound candidate ')


UNREAD_SITES = re.compile(r'copies not searched: the map reads no decision sites in (\S+) code')


def _unsearched(reasons):
    """The copy search's reasons, each once, those of the languages whose decision sites the map does not read as one
    line that names them all (gate-6: `copies not searched: the map reads no decision sites in typescript and tsx
    code` for an agreement on a TS and a TSX copy), where the first of them stood."""
    languages = list(dict.fromkeys(found[1] for reason in reasons if (found := UNREAD_SITES.fullmatch(reason))))
    named = ', '.join(languages[:-1]) + ' and ' + languages[-1] if len(languages) > 1 else ''.join(languages)
    said = f'copies not searched: the map reads no decision sites in {named} code'
    return list(dict.fromkeys(said if UNREAD_SITES.fullmatch(reason) else reason for reason in reasons))


def _unmodelled(index, summary, *, root=None):
    references = {ref for item in summary['rules'].values() for ref in item.get('anchors', [])}
    def identity(anchor):
        return (anchor.name, anchor.target, anchor.file, anchor.source_digest,
                anchor.kind, anchor.target_line, anchor.parameters)
    used = {identity(a) for a in _anchor_targets(index, references)}
    return sorted({a.name for a in index.entries if a.source_role == 'production' and identity(a) not in used})


def _silent_lines(cfg, index, rid, full, limit=10):
    """Show the case classes that the rule and its decision peers leave undecided."""
    from .engine import Engine
    from .loader import load
    model = load(cfg, anchor_index=index)
    if model.errors or rid not in model.rules:
        return []           # the load errors are printed by show and the load item
    rule = model.rules[rid]
    key = Engine(model).check_key(rule.decides)
    silent, gaps = key['silent'].get(rid, []), key['gaps'] or {}
    if not silent:
        return []
    def listed(values):
        shown = values if full else values[:limit]
        return '; '.join(shown) + (f'; plus {len(values) - len(shown)} classes: show --full {rid} lists all' if len(shown) < len(values) else '')
    lines = [f'undecided: rule {rid} has no result for {len(silent)} classes (total {key["cells"]} classes): {listed(silent)}']
    undecided = [cell for cell in gaps.get('cells', ()) if cell in silent]
    if undecided and len(undecided) < len(silent):
        lines.append(f'of these, {len(undecided)} classes also have no result from another rule: {listed(undecided)}')
    return lines


def show_last(cfg, full=False):
    """`show --last`: the last run of each visible slot (`cache.read_runs`), newest first, each as `_run_lines`
    prints it, then what the brief counts
    besides their lines (`_kept_lines`). Read from the cache (`cache.read_runs`, `cache.read`), without building the
    map."""
    from ..structure.store import MapCacheError, _cache_space
    from .ledger import handler_report
    from .differences import display
    runs, kept = cache.read_runs(cfg), _kept_lines(cfg, cache.read(cfg))
    notices = cache.cache_notices(cfg, runs=runs)
    if full:
        for name in ('map.sqlite', 'task.sqlite'):
            path = cfg.cache / name
            if path.is_file():
                notices.append(f'cache {name}: {_cache_space(path)}')
    installation = [NO_RULES_BLOCK] if _partial_installation(cfg) else []
    backlog, locations = [], {}
    try:
        locations = cache.saved_line_locations(cfg, runs)
        backlog = _brief_backlog_details(cfg, runs)
    except MapCacheError as error:
        notices.append(str(error))
    handlers = handler_report(cfg, runs=runs, full=full)
    if not runs and not kept and not notices and not installation and not backlog and not handlers:
        print('FlowGuard: no last run recorded')
        return 0
    has_full = any(run['scope'] == cache.REPO and run['stamp'] is not None for run in runs)
    display('\n'.join([*installation, *(['FlowGuard: no last run recorded'] if not runs else []),
                       *(line for run in runs for line in _run_lines(run, full, locations=locations, has_full=has_full)),
                       *notices, *backlog, *kept, *handlers]))
    return 0


def _source_lines(source, valid, reason, archive, *, label_quote=False):
    """Display the source verdict and how the archive protects the cited bytes. An invalid source is shown
    as entered for repair. Verified rule quotes name whose words they are."""
    from .sources import CHOICE_NOTE, quote_label
    row = archive.row(source.rids[0]) if source.kind in ('request', 'picked') else None
    if uncertain_retirement(row):
        later = ', '.join(row['superseded_by'])
        note = f'; superseded by {later}' if later else ''
        return [f'    source: {row["id"]} ({row["retire_note"]}{note})']
    if not valid:
        verdict = f'(does not hold: {reason})'
    elif row and row['unverified']:
        label = 'picked option' if source.kind == 'picked' else 'quote'
        verdict = f'({label} found in {row["id"]}; original unverifiable here)'
    elif source.kind == 'picked':
        note = '' if label_quote else f': {CHOICE_NOTE}'
        verdict = f'(quote found in the option {source.rids[0]} picked{note})'
    elif source.kind == 'request':
        verdict = f'(quote found in {source.rids[0]})'
    else:
        verdict = f'(sentence found in {source.path})'
    label = quote_label(source) if valid and label_quote and not (row and row['unverified']) else source.text
    lines = [f'    source: {label} {verdict}']
    if row and valid:
        if row['protection'] and not row['unverified']:
            lines.append(f'    original: {row["protection"]}')
        lines.extend(f'    {notice}' for notice in row['notices'])
    return lines


def _literal_rows(item, full):
    rows = [row['inputs'] for row in item.get('row_records', ()) if row['inputs'] and not row['retired']]
    if not rows:
        return ''
    if full or len(rows) <= 3:
        return 'rows: ' + ', '.join(rows)
    return 'rows: ' + ', '.join(rows[:3]) + f' (+{len(rows) - 3})'


STALE_RESULTS = 'cached results are stale or unverified -> run check'


def _checked_result(saved, now, receipt='', state=None):
    """A known change supersedes the receipt. Unresolved inputs never warrant a pass."""
    from .deps import changed_inputs
    from .signals import _ranked_reasons, _reason_summary
    if not saved or not saved.get('dependencies'):
        return STALE_RESULTS
    if changed_inputs(saved, now):
        return STALE_RESULTS + ' (inputs changed)'
    if reasons := saved.get('reasons'):
        notice = f'inputs unverified ({_reason_summary(_ranked_reasons([reasons]))})'
        return f'{receipt}, {notice}' if state == 'provisional' else notice
    return receipt


def show_catalog(cfg, query, full=False, *, found=None):
    """List rules and their scope, known entries and input problems. `--full` includes each rule's source and
    citing checks. `show rule.<id>` and `show known.<id>` explain one entry. Exit 1 when an input problem is
    listed or the entry is missing."""
    from .differences import display
    from .sources import KNOWN, RULES, catalog, catalog_authority, catalog_sites, citing, parse, shared_archive, wording
    if found is None:
        found = catalog(cfg)
    table, _, wanted = query.partition('.')
    entry = found.known.get(wanted) if table == 'known' else None
    if entry is not None and entry.act == 'reviewed':
        return _show_review(cfg, entry.finding, (entry,))
    compact = query == 'rules' and not full
    rules = [rule for rule in found.rules.values() if query == 'rules' or table == 'rule' and rule.id == wanted]
    entries = [entry for entry in found.known.values() if query == 'rules' or table == 'known' and entry.id == wanted]
    archive = shared_archive(cfg.root)
    cited_words = [parse(item.source, strict=True) for item in [*rules, *entries] if item.source]
    rids = [source.rids[0] for source in cited_words if source.kind in ('request', 'picked')]
    checks, errors, cited, pending = {}, [], {}, {}
    if rules and not compact:
        data = cache.read(cfg)
        cited = citing(data['summary']['rules'])
        errors = data['summary']['errors']
        for rule in rules:
            for item in cited.get(rule.id, ()):
                name = item['id']
                checks[name], state = _catalog_result(data, item)
                if state:
                    saved = data['deps'].get(name)
                    if saved and saved.get('dependencies'):
                        pending[name] = saved, state
                        rids.extend(key.partition(':')[2] for key in saved['dependencies'] if key.startswith('authority:'))
                    else:
                        checks[name] = STALE_RESULTS
    archive.read(rids)
    resolved, unresolved, pins = [], [], {}
    from .sources import may_have_pointers
    if found.known or pending or rules and may_have_pointers(cfg):
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            if rules:
                from .sources import linked_catalog
                found, _ = linked_catalog(cfg, graph, found)
                rules = [found.rules[rule.id] for rule in rules]
            if found.known:
                from .owners import Change, baseline
                resolved, unresolved = catalog_sites(graph, found.known.values(), Change(cfg, graph, baseline(cfg)))
                if entry is not None and entry.act == 'ask':
                    from .history import known_pins
                    pins = known_pins(cfg, graph, (entry,))
            if pending:
                from .deps import Now
                now = Now(cfg, graph, archive=archive)
                for name, (saved, state) in pending.items():
                    checks[name] = _checked_result(saved, now, checks[name], state)
    sites = {entry.id: entry for entry in resolved}
    problems = [*found.issues, *unresolved]
    if query != 'rules':     # the entry's own problem, and its file's (an entry of an invalid file is not read)
        problems = [issue for issue in problems if issue.subject in (query, RULES if table == 'rule' else KNOWN)]
    lines = [f'FlowGuard rules: {len(found.rules)} in {RULES}, {len(found.known)} known in {KNOWN}, '
             f'{len(problems)} input problems'] if query == 'rules' else []
    if errors:
        lines.append('intent test links are incomplete')
        lines.extend(f'red load {error["file"]}:{error["line"]}: {error["msg"]} -> fix the intent file' for error in errors)
    for rule in rules:
        source = parse(rule.source, strict=True)
        valid, reason = catalog_authority(source, cfg, archive)
        said = wording(rule, source, valid, archive)
        if compact:
            lines.append(said.compact(BRIEF_WIDTH))
            continue
        lines.append(f'rule.{rule.id}:')
        lines.append('    ' + said.shown())
        lines.extend(_source_lines(source, valid, reason, archive, label_quote=True))
        if rule.every_task:
            lines.append('    scope: every task')
        lines.extend(f'    site {site}' for site in rule.sites)
        lines.extend(f'    test link {test} (name only)' for test in found.test_links.get(rule.id, ()))
        declarations = cited.get(rule.id, ())
        if not declarations and not errors:
            if rule.sites:
                lines.append('    no direct intent citation found (an edit of governed code names this rule)')
            else:
                lines.append('    no direct intent citation found (ordinary tests may still cover it)')
        for item in declarations:
            lines.append(f'    cited by {item["file"]}:{item["line"]} {item["id"]}')
            lines.append('      ' + checks[item['id']])
            if rows := _literal_rows(item, full):
                lines.append('      ' + rows)
    if compact and rules:
        lines.append('python -m flowguard show rules --full lists sources and checks')
        if 'rules' in found.rules:
            lines.append('also a catalog rule: python -m flowguard show rule.rules')
    runs = cache.read_runs(cfg) if any(item.finding and item.act != 'reviewed' for item in entries) else {}
    for entry in entries:
        act = (f'ask, asked on {entry.asked}' if entry.asked else 'ask, not asked yet') if entry.act == 'ask' else entry.act
        lines.append(f'known.{entry.id}: act {act}')
        lines.extend(f'    {key}: {getattr(entry, key)}' for key in ('why', 'ask', 'fix', 'evidence', 'reviewed_at')
                     if getattr(entry, key))
        for site in entry.sites:
            lines.append(f'    site {site}' + ('' if entry.id in sites or entry.act == 'reviewed'
                                              else ' (see the input problem below)'))
        if pin := pins.get(entry.id):
            lines.append('    ' + pin.text)
            lines.extend('    ' + detail for detail in pin.detail)
        if entry.finding:
            state = (f'python -m flowguard show {entry.finding} checks the review now' if entry.act == 'reviewed'
                     else _finding_state(runs, entry))
            lines.append(f'    finding {entry.finding}: {state}')
        if entry.source:
            source = parse(entry.source, strict=True)
            valid, reason = catalog_authority(source, cfg, archive)
            lines.extend(_source_lines(source, valid, reason, archive))
    for issue in problems:
        _, (place,), what, step = issue.parts[0]
        if issue.name.startswith('rule-site:') and what.startswith(place + ' '):
            lines.append(f'input {issue.subject}: {what} -> {step}')
        else:
            lines.append(f'input {issue.name}: {place} {what} -> {step}')
    if query != 'rules' and not rules and not entries and not problems:
        lines.append(f'{query} is not in {RULES if table == "rule" else KNOWN}: python -m flowguard show rules lists every entry')
        display('\n'.join(lines))
        return 1
    display('\n'.join(lines))
    return int(bool(problems or errors))


def _named(symbol, query, spellings):
    """How `symbol` (a site's symbol, an agreement's field or NAME, a finding's subject, an anchor's name) names the
    casefolded `query`: 'exact' when it is the query or a member of it in any spelling the map gives it
    (`owners.field_spellings`: `ProjectRequest.status` names `ProjectRequest.status`, `project_requests.status`,
    `ProjectRequest` and `project_requests`; `ProjectMember.*` names every field of `ProjectMember`), 'part' when
    only its last dotted part is the query (`capacityService.updateCalendarEntry` for `updatecalendarentry`), else ''.
    Names compare casefolded, as the facts branch of `show` ranks them."""
    names = {name.casefold() for name in spellings.get(symbol.casefold(), ())} or {symbol.casefold()}
    if any(name == query or name.startswith(query + '.') or name.endswith('.*') and query.startswith(name[:-1])
           and '.' not in query[len(name) - 1:] for name in names):
        return 'exact'
    return 'part' if any('.' in name and name.rpartition('.')[2] == query for name in names) else ''


FINDINGS_SHOWN = 5          # the last run's lines the first block of `show` lists without --full


KNOWN_ADD = 'python -m flowguard known add '
RECORDING_RUN = 'python -m flowguard check --static --all'      # the run whose last lines `known add` reads every finding of


def _structure_line(cfg, issue):
    """A `structure:` line of `show NAME`: a finding's text and its step; when a known.toml entry names the finding,
    the step that entry gives it, as the block's known line says (`known.role-abbreviations: left as it is on purpose;
    ...`), not the step that would record one (H3-2). Show computes the finding now, and `known add` reads the
    finding from the last run, which an ordinary run leaves without an old finding (R99): a step that records one
    first names the run that reports it (pt-smoke-5: `after python -m flowguard check --static --all, python -m
    flowguard known add labels:... --act leave --why TEXT records that`)."""
    from .signals import _known_step
    from .sources import catalog
    def step(entry):
        if entry.act == 'fix':          # the block's fix step adds `as this change does`: show is no change
            return 'marked to fix when its code changes'
        return KNOWN_WORDS['ignore'] if entry.act == 'ignore' else _known_step(entry)
    naming = [entry for entry in catalog(cfg).known.values() if entry.finding == issue.name and entry.act != 'reviewed']
    if not naming:
        return f'structure: {issue.text} -> ' + issue.step.replace(KNOWN_ADD, f'after {RECORDING_RUN}, {KNOWN_ADD}')
    return f'structure: {issue.text} -> ' + '; '.join(f'known.{entry.id}: {step(entry)}' for entry in naming)


def _governed(found, navigation, path, ident, site):
    def direct(place, declarations):
        if path is not None:
            file = place.partition(':')[0]
            return file == path or path == '.' or file.startswith(path + '/')
        return place == site or ident in declarations

    governed = {}
    for name, places in navigation.items():
        if name.startswith('rule.'):
            matched = sum(direct(place, declarations) for place, declarations in places.items())
            if matched:
                governed[name] = matched, len(set(found.rules[name.removeprefix('rule.')].sites))
    return governed


def _catalog_site_context(graph, found, path, node, site):
    """Exact governing rule sites, and catalog sites one proved call away from a displayed file or function."""
    from .sources import site_navigation, site_neighbors
    if path is None and node is None and site is None:
        return {}, {}
    navigation = site_navigation(graph, found)
    if not navigation:
        return {}, {}
    ident = node['id'] if node else None

    governed = _governed(found, navigation, path, ident, site)
    if path is not None and (graph.root / path).is_file():
        targets = [row[0] for row in graph.con.execute(
            "SELECT id FROM node WHERE file = ? AND kind IN ('function', 'method')", (path,))]
    else:
        targets = [ident] if node and node['kind'] in ('function', 'method') else []
    related = {}
    if targets:
        callees, callers = site_neighbors(graph.resolved_calls(), targets)
        for name, places in navigation.items():
            for label, neighbors in (('calls', callees), ('called by', callers)):
                matched = [place for place, declarations in places.items() if declarations & neighbors]
                if matched:
                    related.setdefault(name, []).append(f'{label} {", ".join(matched)}')
    return governed, related


def _governing_rule_lines(cfg, found, governed):
    from .signals import _rule_site_quote
    from .sources import catalog_authority, parse, shared_archive, wording
    archive = shared_archive(cfg.root)
    rows = [(name, found.rules[name.removeprefix('rule.')], counts) for name, counts in governed.items()]
    sources = [parse(rule.source, strict=True) for _, rule, _ in rows]
    archive.read([source.rids[0] for source in sources if source.rids])
    for (name, rule, (here, total)), source in zip(rows, sources):
        holds = catalog_authority(source, cfg, archive)[0]
        quote = _rule_site_quote(wording(rule, source, holds, archive), name).exact
        count = f' ({here} of {total} places)' if total > 1 else ''
        yield f'{name} governs this{count}: {quote}'
        if not holds and source.rids and (row := archive.row(source.rids[0])):
            yield from _request_links(cfg, row, full=False)
        for selector in found.test_links.get(rule.id, ()):
            yield f'test link {selector} (name only)'


def _concerning(cfg, data, graph, index, query, *, found, path, node=None, anchored=(), symbol=None, also=(), full=False,
                hidden=None, described=(), site=None):
    """The first lines of `show NAME` and `show PATH` (`path` is the query's file or folder when it names one, else
    None; `node` the map node of a site query `path:symbol`, `symbol` the symbol of one that names no node, compared
    in its place; `also` a rule's anchors, whose known entries its view lists too), the ids of the intent rules
    among them and the ids of the known entries among them.

    A site query whose symbol names no node answers only for that file and symbol (K2-0): a site, an agreement's
    function or a last run's place counts only in that file, and a name written without a file (a field, a finding's
    subject, an anchor's name, a why or ask) only when that file declares the symbol (`_declares`: the Prisma schema
    of `schema.prisma:PspElement.hierarchyLevel`), never a function of that name in another file
    (`absence.service.ts:create` lists nothing of `project.service.ts:create`). An agreement with a comment in that
    file concerns the query whenever it names the symbol as its field, a partner or a `same` copy's NAME, each of its
    lines listed (Z-0: `show demand.service.ts:Demand.projectId` lists the together agreement written there, `show
    calendar-iso.ts:ISO_WEEKS_IN_YEAR` the three `same ISO_WEEKS_IN_YEAR` copies), and so do an intent rule anchored
    on such a `same` agreement and a known entry with a site in that file whose finding names the symbol
    (`known.iso-weeks`, `same:ISO_WEEKS_IN_YEAR`).

    First the `.flowguard/known.toml` entries that concern the query, in the brief's order and words (`_known_order`,
    `_known_brief`), each with the command that prints it whole: an entry concerns it when one of its sites names it,
    when its finding does (the name after the family, `same:ISO_WEEKS_IN_YEAR`) or, for a PATH query, when its source
    quotes a document in that file or folder. A site `path:symbol` names the query when it is the query, its symbol
    names it (`_named`), its path and symbol are those of the query's map node (`module:qual`, a class's methods too)
    or, for a PATH query, its path is that file or lies under that folder. An entry named only through the last dotted
    part of a site or its finding says which, besides the brief's words: `known.raw-sql (site backend/src/services/
    employee.service.ts:employeeService.findAll): ...`. After those, the entries whose why or ask holds the query
    as a whole token, case and spelling as the production code declares it: an exact `Model.field` or `table.column`
    (`owners.model_known`, in each spelling of a Prisma field), a constant a file other than a test file declares, or
    for a PATH query the path as written (a path under a folder too). The sites are read as written, not resolved on
    the map. Right after the entries the lines of `described`: the texts whose about marker names the query, its file
    or a folder holding it (`docs.described_by`, a module's from `docs.module_lines`).

    Then the intent rules (the static scan's) whose homes or anchors name it, `rule ID: decides`; a rule's home
    `module:Class.field` is read as the site of its module's file, an anchor by its name or by the site of a source
    anchor of that name (its file and target function). Then the `.flowguard/rules.toml` rules those cite and, for a
    PATH query, those whose source quotes a document there, in file order. Then the flowguard comment agreements
    (`owners.agreement_heads`) as `show_lines` spells them: for a PATH query those written there, otherwise those
    that name the query as a field or partner, as a writers or except= function, or as the function they mark, one
    named only through the last dotted part of such a function with that function (`(site path:symbol)`); the
    agreements of the names in `anchored` (the query's own, which the anchor or rule view lists whole) are left out.
    Last the lines of the last run (`cache.read_runs`) placed at the query's function (its node, the functions its
    name names) or file, one each with its kind, at most FINDINGS_SHOWN without `full` and a count of the others
    (that count is appended to the list `hidden` when one is given); a known line of that run is left out, its entry
    being listed by its own words."""
    from flowguard.map.common import is_test_file
    from .owners import agreement_heads, field_spellings, model_known
    from .signals import family_of
    from .sources import RULE_FORM, parse, rule_wordings
    candidate = node or (graph.node(graph.canonical(query) or query) if ':' in query else None)
    located = node if site else candidate
    node = candidate
    folder = path                   # `_repository_path`: './app/' is 'app'
    name = symbol or query          # what a site's symbol, a finding or an agreement's name is compared with
    folded, spellings = name.casefold(), field_spellings(graph)
    every = (folded, *(item.casefold() for item in also))
    at = query.rpartition(':')[0] if symbol is not None else None     # the file of a site query that names no node
    bare = at is None or _declares(graph, at, symbol)        # does a name written without a file name its symbol?

    def under(file):
        return folder is not None and (folder == '.' or file == folder or file.startswith(folder + '/'))

    def named(symbol, names=(folded,)):
        if folder is not None:
            return ''
        found = {_named(symbol, item, spellings) for item in names}
        return 'exact' if 'exact' in found else 'part' if 'part' in found else ''

    def unplaced(symbol, names=(folded,), placed=False):  # a name written without a file: a field, a finding's
        return named(symbol, names) if bare or placed else ''   # subject, an anchor; `placed`: written in the file

    def in_file(site):          # a site of the queried file of a site query that names no node
        return at is not None and (site.rpartition(':')[0] if ':' in site else site) == at

    def site_names(site, names=(folded,)):
        spot, colon, symbol = site.rpartition(':')
        file = spot if colon else site          # a document site is its path alone
        if site == query or under(file):
            return 'exact'
        if node is not None and colon and file == node['file']:
            if symbol == node['qual'] or symbol.startswith(node['qual'] + '.'):
                return 'exact'
            if symbol.rpartition('.')[2] == node['qual']:
                return 'part' if query == f'{file}:{node["qual"]}' else 'exact'
        return named(symbol, names) if colon and at in (None, file) else ''

    def quoted(source):         # a known entry's or a rules.toml rule's source quotes a document of the PATH query
        cited = parse(source, strict=True) if folder is not None and source else None
        return cited is not None and cited.kind == 'doc' and under(posixpath.normpath(cited.path))

    # What a why or ask must hold as a whole token, in the case the code declares it (H2-0: an everyday word that only
    # a test declares as a constant is no exact name; `STATUS` is not `status`).
    if folder is not None:
        texts, after = ([folder] if folder != '.' else []), (r'(?![\w$-]|\.[\w$])' if (cfg.root / folder).is_dir()
                                                              else r'(?![\w$/-]|\.[\w$])')
    elif FIELD_QUERY.fullmatch(name) and model_known(graph, name.partition('.')[0]):
        texts, after = sorted(spellings.get(folded) or {name}), r'(?![\w$]|\.[\w$])'
    else:
        declared = graph.con.execute("SELECT file FROM node WHERE kind = 'const' AND qual = ?", (name,)).fetchall()
        texts, after = ([name] if any(not is_test_file(file) for (file,) in declared) else []), r'(?![\w$]|\.[\w$])'
    token = re.compile('|'.join(r'(?<![\w$./-])' + re.escape(text) + after for text in texts)) if texts and bare else None
    by_site, by_text, through = [], [], {}
    for entry in found.known.values():
        sites = {site: site_names(site, every) for site in entry.sites}
        family = family_of(entry.finding) if entry.finding else ''
        finding = unplaced(entry.finding[len(family) + 1:], every, any(map(in_file, entry.sites))) if family else ''
        if 'exact' in sites.values() or finding == 'exact' or quoted(entry.source):
            by_site.append(entry)
        elif 'part' in sites.values() or finding == 'part':
            parts = [site for site, how in sites.items() if how == 'part']
            through[entry.id] = '; '.join([*([f'site{"s" * (len(parts) > 1)} {", ".join(parts)}'] if parts else []),
                                           *([f'finding {entry.finding}'] if finding == 'part' else [])])
            by_site.append(entry)
        elif token is not None and any(token.search(text or '') for text in (entry.why, entry.ask)):
            by_text.append(entry)

    listed = [*_known_order(by_site), *_known_order(by_text)]
    known_runs = cache.read_runs(cfg) if listed else ()

    def known_line(entry):          # the brief's line; one named through a last part says which site, kept whole
        line = _known_line(entry, known_runs)
        head, _, rest = line.partition(': ')
        return f'{head} ({through[entry.id]}): {rest}' if entry.id in through else line
    lines = [known_line(entry) for entry in listed] + list(described)
    modules = dict(graph.con.execute('SELECT module, path FROM file'))
    heads = agreement_heads(graph, index)
    # The `same NAME` agreements with a copy in the queried file: each copy is a line of one agreement, and a rule
    # anchored on it concerns the query too.
    copied = {agreement for agreement, line, file, _ in heads if line.startswith('same ') and in_file(file)}
    rules, cited = [], set()
    for rid, item in data['summary']['rules'].items():
        names = [name for name in item.get('anchors', ()) if not name.startswith('unresolved:')]   # states have none
        homes = [modules[module] + ':' + symbol
                 for module, _, symbol in (home.partition(':') for home in item['homes']) if module in modules]
        anchored_at = [f'{anchor.file}:{anchor.target.partition(":")[2]}' for anchor in _anchor_targets(index, names, graph)]
        if any(unplaced(name, placed=name in copied) for name in names) \
                or any(map(site_names, [*item['homes'], *homes, *anchored_at])):
            rules.append(rid)
            match = RULE_FORM.fullmatch(item['source'].strip()) if isinstance(item['source'], str) else None
            if match:
                cited.add(match[1])
    lines += [f'rule {rid}: {data["summary"]["rules"][rid]["decides"]}' for rid in rules]
    if located and located['id'] not in anchored:
        lines.extend(_linked_tests(graph, index, located))
        if found.test_links:
            selector = '::'.join((located['file'], *located['qual'].split('.')))
            lines.extend(_test_link_lines(found, selector, query=query))
    governed, nearby = _catalog_site_context(graph, found, path, located, site)
    lines += list(_governing_rule_lines(cfg, found, governed)) if governed else []
    visible_rules = [rule for rule in found.rules.values()
                     if f'rule.{rule.id}' not in governed and (rule.id in cited or quoted(rule.source))]
    lines += [_rule_line(said, pointer=True) for said in rule_wordings(visible_rules, cfg, brief=True, documents=True)]
    already = {*governed, *(f'rule.{rule.id}' for rule in visible_rules), *(f'known.{entry.id}' for entry in listed)}
    lines += [f'nearby {name}: {"; ".join(edges)} (python -m flowguard show {name})'
              for name, edges in nearby.items() if name not in already]
    for agreement, line, file, names in heads:
        if agreement in anchored:
            continue
        placed = in_file(file) or line.startswith('same ') and agreement in copied
        how = {item: site_names(item) if ':' in item else unplaced(item, placed=placed) for item in names}
        if under(file) if folder is not None else 'exact' in how.values():
            lines.append(line)
        elif folder is None and 'part' in how.values():     # a generic name (`show create`): which function it is
            parts = [item for item, said in how.items() if said == 'part']
            lines.append(f'{line} (site{"s" * (len(parts) > 1)} {", ".join(parts)})')
    if folder is None or (cfg.root / folder).is_file():         # a function or a file; never a folder
        lines += _last_run_lines(cfg, graph, query, name, site_names, held=node is None and folder is None and at is None,
                                 full=full, hidden=hidden, expand=full and (folder is not None or site is not None),
                                 site=site, target=located if site else None)
    return list(dict.fromkeys(lines)), set(rules), {entry.id for entry in listed}


def _declares(graph, file, symbol):
    """Does `file` declare `symbol`, as a site query `file:symbol` that names no function spells it: a node of that
    file with that qual that is no function (a constant, class, interface, enum, Prisma model or SQL table), a model,
    `@@map` table, field or `@map` column of a Prisma schema there (`PspElement.hierarchyLevel` in `schema.prisma`),
    or a table or column a SQL file there creates or adds? A function is named by its site, which `_concerning`
    compares in that file (`absence.service.ts:create` of the method `absenceService.create`)."""
    if graph.con.execute("SELECT 1 FROM node WHERE file = ? AND kind NOT IN ('module', 'function', 'method', 'test') "
                         'AND qual = ? LIMIT 1', (file, symbol)).fetchone():
        return True
    owner, dot, member = symbol.casefold().rpartition('.')
    owner, member = (owner, member) if dot else (member, None)
    for schema in graph.schemas():
        if schema['file'] != file:
            continue
        if schema['kind'] == 'prisma':
            for item in schema.get('models', ()):
                if owner in (item['name'].casefold(), (item.get('table') or '').casefold()) and (member is None or any(
                        member in (field['name'].casefold(), (field.get('column') or '').casefold())
                        for field in item.get('fields', ()))):
                    return True
            continue
        for item in [*schema.get('tables', ()), *schema.get('changes', ())]:
            if (item.get('name') or item.get('table') or '').casefold() == owner and (member is None or any(
                    column['name'].casefold() == member for column in [*(item.get('columns') or ()), *item.get('add', ())])):
                return True
    return False


def _gap_at(line, site, target):
    """An explicit location, a class member or the same saved function at a numbered location."""
    for place in line['places']:
        if place == site or place.startswith(site + '.'):
            return True
        path, _, number = place.rpartition(':')
        if (target and number.isdecimal() and path == target['file']
                and line['function'] == target['id']):
            return True
    return False


def _last_run_lines(cfg, graph, query, name, site_names, *, held, full, hidden=None, expand=False, site=None, target=None):
    """The lines of the last run (`cache.read_runs`) placed at the function of a `show` query or at its file, as
    `_concerning` lists them last: `before (last run): together Project.leaderId at backend/src/services/project.
    service.ts:create was broken at task start -> leave it unless your task is about it`. A line is placed there when
    one of its places names the query (`site_names`: the node's file and symbol, the file, a symbol the name names)
    or, with `held`, its member is a function that the query `object.method` names (`_held_methods`). None without
    a recorded run. The number of lines left out without `full` is appended to `hidden` when it is a list. The lines
    come from every slot's last run (`cache.read_runs`). Keep each scope's reasons separate for full site queries."""
    runs = cache.read_runs(cfg)
    if not runs:
        return []
    from .run_report import saved_gaps
    from .signals import NOT_CHECKED
    methods = _held_methods(graph, name) if held else set()
    matched, selected = {}, []
    for run in runs:
        gaps = []
        for line in run['lines']:
            if line['name'].startswith(('known.', 'docs:reference:')):
                continue
            gap = expand and line['kind'] in ('not compared', NOT_CHECKED)
            if gap and site:
                if not _gap_at(line, site, target):
                    continue
            elif line['function'] not in methods and not any(site_names(place) for place in line['places']):
                continue
            if gap:
                gaps.append(line)
            else:
                matched[line['kind'], line['text'], line['step']] = line
        if gaps:
            selected.append((run, gaps))
    found = list(matched.values())
    shown = found if full else found[:FINDINGS_SHOWN]
    lines = []
    for line in shown:
        if line['kind'] == 'impact' and line['name'].startswith('rule.'):
            # The record can predate a replacement. Keep its instructions with the historical report.
            lines.append(f'impact (last run): {line["name"]} -> python -m flowguard show --last')
        else:
            lines.append(f'{line["kind"]} (last run): {line["text"]}' + (f' -> {line["step"]}' if line['step'] else ''))
    if selected:
        lines.extend(saved_gaps(runs, selected))
    if len(shown) < len(found):
        if hidden is not None:
            hidden.append(len(found) - len(shown))
        lines.append(f'... {len(found) - len(shown)} more lines of the last run there: '
                     f'python -m flowguard show {_spelled(query)} --full lists them all')
    return lines


FIELD_QUERY = re.compile(r'[A-Za-z_]\w*\.[A-Za-z_]\w*')     # Model.field or table.column
AT_START = ' at the task start'     # a `show Model.field` line of the task-start code that no function has now, for a
                                    # field no code writes now


def _write_line(row, mark=''):
    """A `show Model.field` line of one write (`MapHandle.writes` row), with what `_test_marks` says of its test file
    (`mark`) as a `test ... reaches a writer` line says it. A class-body default is the declaration it is
    (`health.class_default`, PEMELPM-238): `declares Project.dirty app/domain.py:8 Project (default False)`."""
    from .health import class_default
    where = f'{row["file"]}:{row["line"]}' + (f' (call line {row["call_line"]})' if row['call_line'] != row['line'] else '')
    if class_default(row):
        return (f'declares {row["model"]}.{row["field"]} {where} {row["function"]} '
                f'(default{" " + repr(row["value"]) if "value" in row else ""})' + (f' ({mark})' if mark else ''))
    name = f'{row["model"] or row["table"]}.{row["field"] or row["db_column"]}'
    marked = f' ({mark})' if mark else ''
    if row['kind'] == 'inplace':
        action = f'changes entries of {name}' if row['method'].startswith('item ') else 'changes in place:'
        return f'{action} {where} {row["function"]} ({row["method"]}){marked}'
    unclear = f'; unclear: {row["reason"]}' if row['unclear'] else ''
    values = row.get('values') or ()
    value = ' = ' + json.dumps(values[0], ensure_ascii=False) if row['how'] == 'prisma' and len(values) == 1 else ''
    return f'writes {name} {where} {row["function"]} ({row["kind"]}{unclear}){value}{marked}'


def _write_lines(cfg, rows, *, fixtures=False, other=None):
    """`_write_line` of each write, a write in a test file that the project's test scope leaves out, or in a folder its
    scripts run as a suite that reaches real databases and services, marked so (gate-5: Planning Tool's `show
    Assignment.fteShare` listed `writes ... backend/tests/integration/dashboard.routes.test.ts:146 ... ensureFixtures
    (create)` among the production writers, while only the `test ... reaches a writer` lines, which the default view
    cuts, said that PT's agents may not run that suite). `fixtures`: every write in a test file is also marked `test
    fixture` (the view of a field no agreement names, where a test double of the same class name sat among the product's
    writes, PEMELPM-318); `other(row)`: the words an agreement's view adds to a write it does not hold, '' for one it
    holds."""
    from flowguard.map.common import is_test_file
    marks = _test_marks(cfg, sorted({row['file'] for row in rows if is_test_file(row['file'])}))
    return [_write_line(row, '; '.join(filter(None, ['test fixture' if fixtures and is_test_file(row['file']) else '',
                                                     other(row) if other is not None else '', marks.get(row['file'], '')])))
            for row in rows]


def _field_write_rows(graph, name, written):
    """The declaration, production and fixture rows of a field in display order."""
    from .health import class_default
    from .owners import _test_write
    tests = {file for file, in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    production = [row for row in written if not _test_write(graph, row, tests)]
    fixtures = [row for row in graph.writes(name, by_name=True) if _test_write(graph, row, tests)]
    return sorted(production, key=lambda row: (not class_default(row), row['unclear'])), fixtures


def _field_fixtures(cfg, rows, *, full, agreed=False):
    """Fixture writes follow the field's reads, with a count when the compact view omits their places."""
    if len(rows) > 3 and not full:
        return [f'{len(rows)} test fixture writes (not held), {rows[0]["file"]} among them: --full lists them']
    if not agreed:
        return _write_lines(cfg, rows, fixtures=True)
    from .owners import _plain
    marks = _test_marks(cfg, sorted({row['file'] for row in rows}))
    return ['test fixture (not held): ' + _plain(row, match=False)
            + (f' ({marks[row["file"]]})' if row['file'] in marks else '') for row in rows]


def _unknown_model(graph, query):
    """The `not on the map` line of `show Model.field` for a model the map does not know (`owners.model_known`), or
    one whose Prisma models, SQL tables and TS types it knows have no such field (`owners.field_absent`), then the
    model's field nearest to a misspelt one (`owners.nearest_field`: `CapacityCalendarEntry.valeu` names
    `CapacityCalendarEntry.value`): zod keys of that name and the fields of other Prisma models are not facts about
    this field; '' otherwise, and for an unknown model whose field name the map does not know either."""
    from .owners import field_absent, model_known, nearest_field, zod_bounds
    model, _, field = query.partition('.')
    known = model_known(graph, model)
    absent = field_absent(graph, model, field) if known else []
    if known and not absent:
        return ''
    models = sorted({item['name'] for schema in graph.schemas() if schema['kind'] == 'prisma'
                     for item in schema.get('models', ()) if any(column['name'] == field for column in item.get('fields', ()))})
    keys = zod_bounds(graph, field)
    if not absent and not models and not keys:
        return ''
    if absent:
        tables = sum(item.startswith('database table ') for item in absent)
        noun = 'column' if tables == len(absent) else 'field or column' if tables else 'field'
        what = (', '.join(absent[:-1]) + ' and ' + absent[-1] if len(absent) > 1 else absent[0]) + \
            f' {"have" if len(absent) > 1 else "has"} no {noun} {field}'
        if near := nearest_field(graph, model, field):        # a misspelt field: the one of that model it may mean
            what += f', the nearest {noun + " " if noun != "field or column" else ""}is {model}.{near}'
    else:
        what = f'no Prisma model, database table, TS type or class {model}'
    objects = len({(file, schema) for file, schema, *_ in keys})
    return (f'not on the map: {what}'
            + (f'; the zod keys {field} of {objects} schema object{"s" if objects != 1 else ""} are not listed, as a key matches by its name alone' if keys else '')
            + (f'; Prisma models with a field {field}: {", ".join(models)}' if models else ''))


NODE_NAMES = 3          # the fields a node view names and the callers it names without --full
NODE_VIEWS = 3          # the functions an exact name names that `show NAME` prints the node view of


def _described_places(graph, query, name, *, site, target, file):
    """([(file, names, node)], models) of what a `show NAME` names, for the texts that describe it
    (`docs.described_by`): the functions, methods and constants, a site query's node or, naming none, its file and
    symbol (no node); a map id's node; else each one whose qual or declared name (`anchors._declared_name`,
    `service.save`) is the query or, for a name without a dot, ends in it, when there are at most NODE_VIEWS of them (a
    generic name's texts would be every file's); for a `Model.field` or `table.column`, each Prisma schema that
    declares the field it names (`owners.mapped_fields`) with that field's spelling, no node. `models` holds the
    Prisma models whose `generate fields` region describes the query: the model of each such field, or the model the
    query names."""
    from .anchors import _declared_name
    from .owners import mapped_fields
    from ..structure import store
    fields = {spelled: (model, field) for spelled, (model, field) in mapped_fields(graph, name).items()}
    declaring = [(schema['file'], f'{item["name"]}.{entry["name"]}') for schema in graph.schemas() if schema['kind'] == 'prisma'
                 for item in schema.get('models', ()) for entry in item.get('fields', ())
                 if fields.get(f'{item["name"]}.{entry["name"]}') == (item['name'], entry['name'])]
    if site and target is None:
        here = [spelled for path, spelled in declaring if path == file]
        return [(file, {name, *here}, None)], {spelled.partition('.')[0] for spelled in here}
    if fields:
        return [(path, {spelled}, None) for path, spelled in declaring], {model for model, _ in fields.values()}
    models = {name} if any(item['name'] == name for schema in graph.schemas() if schema['kind'] == 'prisma'
                          for item in schema.get('models', ())) else set()
    node = target or graph.node(graph.canonical(query) or query)
    rows = graph.con.execute("SELECT id, file, qual, kind, raw FROM node WHERE id = ? AND kind IN ('function', 'method', 'const')",
                             (node['id'],)).fetchall() if node else graph.con.execute(
        "SELECT id, file, qual, kind, raw FROM node WHERE (short = ? OR instr(short, ?) = 1) AND kind IN ('function', 'method', 'const')",
        (query.rpartition('.')[2], query.rpartition('.')[2] + '@')).fetchall()     # `save@12`: a name used twice
    found = []
    for ident, path, qual, kind, raw in rows:      # a constant is declared by its qual
        names = {qual, qual if kind == 'const' else _declared_name(path, qual, store.unpack(raw) if raw else {})}
        if node or query in names or '.' not in query and any(item.rpartition('.')[2] == query for item in names):
            found.append((path, names, ident))
    return (found if len(found) <= NODE_VIEWS else []), models


def _reference_lines(graph, ident, tests, *, full, again):
    """Distinguish values handed to a call from those held by a function, constant or module."""
    references = sorted(graph.references(ident), key=lambda row: (row['file'] in tests, row['file'], row['line']))
    if not references:
        return []
    cap = 5
    lines = []
    in_tests = sum(row['file'] in tests for row in references)
    if in_tests:
        lines.append(f'value references: {len(references) - in_tests} in production, {in_tests} in tests')
    labels = {}
    for row in references if full else references[:cap]:
        source = graph.node(row['src'])
        holder = row.get('holder') or (source['qual'] if source and source['kind'] == 'const' else None)
        name = holder or (source['qual'] if source else '') or 'module code'
        start = source['line'] if source and source['qual'] and not holder else row['line']
        entry = f'{name} ({row["file"]}:{start})'
        if full and row['line'] != start:
            entry += f' at :{row["line"]}'
        if holder or (source and source['kind'] == 'module' and not row.get('usage')):
            label = 'referenced as a value (no call resolved)'
            if source and source['kind'] == 'const':
                readers = graph.constant_readers(row['src'])
                shown = [view for reader in (readers if full else readers[:cap]) if (view := graph.node(reader))]
                if shown:
                    entry += ', read by ' + ', '.join(
                        f'{view["qual"]} ({view["file"]}:{view["line"]})' for view in shown)
        elif row.get('usage') == 'passed':
            label = 'passed as a value by'
        else:
            label = 'referenced as a value by'
        labels.setdefault(label, []).append(entry)
    lines.extend(f'{label}: ' + ', '.join(entries) for label, entries in labels.items())
    if not full and len(references) > cap:
        lines[-1] += f' (+{len(references) - cap} more; python -m flowguard show {_spelled(again)} --full lists them all)'
    return lines


def _node_candidates(graph, index, node, found, *, full, again):
    from .health import similar_elsewhere
    lines = []
    leads = similar_elsewhere(graph, index, node, found['candidates'])
    if leads:
        shown = leads if full else leads[:NODE_NAMES]
        line = 'similar code elsewhere (structure only): ' + ', '.join(shown)
        if len(shown) < len(leads):
            line += (f' and {len(leads) - len(shown)} more '
                     f'(python -m flowguard show {_spelled(again)} --full names them all)')
        lines.append(line)
    if reason := found.get('reason'):
        lines.append(reason.replace('copies not searched:', 'copies not searched by decision site:') if leads else reason)
    return lines + _candidate_lines(found, full, 'candidate ')


def _node_lines(graph, node, header, *, full, again, writes=None, callers=None):
    """The node view of one map function, method or class (`show module:qual`, `show path:symbol`, and each of the
    few functions an exact name names): `header file:line`, its signature, its doc when it has one, then the fields
    it writes (the `MapHandle.writes` rows of it and of the functions nested in it, `Model.field`, an unclear write as
    `Model (fields not visible)`) and, for a function or method, the functions that call it through a call the map
    resolved (`MapHandle.resolved_calls`: an import or a lexical binding, a member call on an imported object whose
    module defines that member, the store's links; a JS/TS call matched by a name alone is not counted), production
    code before test files, and for a method the functions that read it as an attribute of its class
    (`MapHandle.field_reads`: a property's readers, through self, cls, an annotated name or a declared field; a
    property no such function reads says so): each a count and the first NODE_NAMES, all of
    them with `full`, and the view that lists more (`show MODEL.FIELD`, `show AGAIN --full` for the query `again`).
    `writes` and `callers` are `MapHandle.writes()` and the callers map of `resolved_calls()` when the caller holds
    them already."""
    from ..structure import store
    from .owners import _counted
    ident = node['id']
    lines = [f'{header} {node["file"]}:{node["line"]}', node['sig'], *([node['doc']] if node['doc'] else [])]
    raw, = graph.con.execute('SELECT raw FROM node WHERE id = ?', (ident,)).fetchone()
    details = store.unpack(raw) if raw else {}
    lines.extend(f'overload: {item["sig"]}' for item in details.get('overload_of', ()))
    rows = [row for row in (graph.writes() if writes is None else writes)
            if row['node'] == ident or row['node'].startswith(ident + '.')]
    fields = sorted({f'{row["model"] or row["table"]} (fields not visible)' if row['unclear']
                     else f'{row["model"] or row["table"]}.{row["field"] or row["db_column"]}' for row in rows})
    rest = f'python -m flowguard show {_spelled(again)} --full names them all'

    def named(items):
        shown = items if full else items[:NODE_NAMES]
        return ', '.join(shown) + (f' and {len(items) - len(shown)} more' if len(shown) < len(items) else '')
    if fields:
        lines.append(f'writes {_counted(len(fields), "field")}: {named(fields)} (python -m flowguard show MODEL.FIELD '
                     'lists the writes and reads of one' + (f'; {rest}' if not full and len(fields) > NODE_NAMES else '') + ')')
    if node['kind'] in ('function', 'method'):
        up = graph.resolved_calls()[1] if callers is None else callers
        found = [caller for caller in up.get(ident, ()) if caller != ident and not caller.startswith(ident + '.')]
        placed = {row[0]: row[1:] for row in graph.con.execute(
            f"SELECT id,qual,file,line,kind FROM node WHERE id IN ({','.join('?' * len(found))})", found)} if found else {}
        tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test=1')}
        sites = {}
        for caller, _, line, through_this in graph.call_sites(ident):
            sites.setdefault(caller, []).append((line, through_this))

        def at(caller):
            numbers = [str(line) for line, _ in sorted(sites.get(caller, ())) if line]
            return ' calls at ' + ', '.join(':' + line for line in numbers) if full and numbers else ''

        def place(caller):
            where = placed.get(caller)
            if where is None:
                return caller
            qual, path, start, _ = where
            shown = f'{qual} ({path}:{start})' + at(caller)
            return shown + (' (through this)' if any(proof for _, proof in sites.get(caller, ())) else '')

        modules = sorted((caller for caller in found if caller in placed and placed[caller][3] == 'module'),
                         key=lambda caller: (placed[caller][1] in tests, placed[caller][1]))
        functions = sorted(set(found) - set(modules), key=lambda caller: (caller in placed and placed[caller][1] in tests, caller))
        test_counts = {}
        for caller in functions:
            if caller in placed and (path := placed[caller][1]) in tests:
                test_counts[path] = test_counts.get(path, 0) + 1
        in_tests = sum(test_counts.values())

        candidates, namesakes = graph.name_only_calls(ident)
        candidate_names = [f'{row["file"]}:{row["line"]} {row["node"].partition(":")[2] or "module code"} ({row["text"]})'
                           for row in candidates]
        name_context = 'receiver not resolved'
        if namesakes > 1:
            member = details.get('member') or node['qual'].rpartition('.')[2]
            name_context += f'; {namesakes} functions of this package are named {member}'
        name_hint = f' ({rest})' if len(candidates) > NODE_NAMES and not full else ''
        if functions:
            count = _counted(len(functions), 'function')
            if in_tests:
                label = f'called by {count} ({len(functions) - in_tests} in production, {in_tests} in tests): '
            else:
                label = f'called by {count} through ' + ('a resolved call: ' if len(functions) == 1 else 'resolved calls: ')
            examples = [place(caller) for caller in functions] if full else [
                place(caller) for caller in functions if caller not in placed or placed[caller][1] not in tests]
            summary = label.rstrip() if not examples else label + named(examples)
            if in_tests and not full:
                summary = summary.rstrip(':') + (': ' if not examples else '; ') + 'tests: ' \
                    + named([f'{path} ({total})' for path, total in sorted(test_counts.items())])
            if not full and (len(examples) > NODE_NAMES or in_tests):
                summary += f' ({rest})'
            if candidates:
                count = '1 more call matches' if len(candidates) == 1 else f'{len(candidates)} more calls match'
                summary += f'; {count} by name only' + (f' ({rest})' if not full else '')
            lines.append(summary)
        elif not modules:
            summary = 'called by no function through a call the map resolved'
            if candidates:
                count = '1 call matches' if len(candidates) == 1 else f'{len(candidates)} calls match'
                summary += f'; {count} by name only ({name_context}): {named(candidate_names)}{name_hint}'
            else:
                summary += ' (a call matched by its name alone is not counted)'
            lines.append(summary)
        for caller in modules if full else modules[:NODE_NAMES]:
            path = placed[caller][1]
            numbers = sorted(line for line, _ in sites.get(caller, ()) if line)
            where = f', lines {numbers[0]}-{numbers[-1]}' if len(set(numbers)) > 1 else f', line {numbers[0]}' if numbers else ''
            lines.append(f'module code of {path} ({_counted(len(sites.get(caller, ())), "call")}{where})' + at(caller))
        if not full and len(modules) > NODE_NAMES:
            lines.append(f'and {len(modules) - NODE_NAMES} more modules ({rest})')
        if candidates and (modules and not functions or full and functions):
            lines.append(f'matched by name only ({name_context}): {named(candidate_names)}{name_hint}')
        lines.extend(_reference_lines(graph, ident, tests, full=full, again=again))
        rendered = []
        for caller in sorted({edge['src'] for edge in graph.edges(ident, direction='in', kind='renders')}):
            view = graph.node(caller)
            if view:
                rendered.append(f'{view["qual"] or "module code"} ({view["file"]}:{view["line"]})')
        if rendered:
            lines.append(f'rendered by {_counted(len(rendered), "component")}: {named(rendered)}'
                         + (f' ({rest})' if not full and len(rendered) > NODE_NAMES else ''))
    if node['kind'] == 'method' and node['cls']:
        # A property is read, not called (PEMEL23-5b: `show PaneHandle.highlighted` said only `called by no function`):
        # the functions that read a method as an attribute of its class, as `MapHandle.field_reads` types a read.
        first = {}
        for row in graph.field_reads(node['qual']):
            if row['field'] != '*' and row['owner'] == node['module']:
                first.setdefault(row['function'], (row['file'], row['line']))
        getter = bool(details.get('property'))
        tests = {path for (path,) in graph.con.execute('SELECT path FROM file WHERE is_test = 1')} if first else set()
        readers = sorted(first, key=lambda function: (first[function][0] in tests, function))
        if readers:
            lines.append(f'read as an attribute by {_counted(len(readers), "function")} (untyped reads not counted): '
                         + named([f'{function} ({first[function][0]}:{first[function][1]})' for function in readers])
                         + (f' ({rest})' if not full and len(readers) > NODE_NAMES else ''))
        elif getter:
            lines.append('read as an attribute by no function through self, cls, an annotated name or a declared field '
                         '(untyped reads not counted)')
    return lines


def _map_knows(graph, name, written=None):
    """Does the map hold anything named `name`, so that `show NAME` prints no `not on the map` line for it: a node of
    that qual or name (a function, method, class, interface, constant, enum, Prisma model, SQL table or test), a JS/TS
    module-level object or option list of that name (`const cookieOptions = {...}`, which gives no table line unless the
    labels check reads it), an object literal or class whose methods the map holds (`owners.method_holders`: `export
    const capacityService = {`), a JS/TS module-level declaration of that name whatever its value (`const TPL = ...`
    holding a template string, which the reader does not read: no const line, Z-9), a model the map knows
    (`owners.model_known`), a column of a SQL table as the columns check reads them (`sql.describe`), a write of that
    model, table or field (`MapHandle.writes`; `written` when the caller read them already), a Python read of that
    class field (`MapHandle.field_reads`) or a zod object key of that name (`owners.zod_bounds`)? A dotted name is
    asked only for its node, its writes and its reads: its model and field have their own `not on the map` line
    (`_unknown_model`), and a Prisma field its own line."""
    from ..structure.readers.registry import ECMA, language_for
    from ..structure.readers.sql import describe
    from .owners import method_holders, model_known, zod_bounds
    if graph.con.execute("SELECT 1 FROM node WHERE kind != 'module' AND (qual = ? OR short = ?) LIMIT 1", (name, name)).fetchone():
        return True
    if any(row['name'] == name for _, _, facts in graph._kinds('const_tables', 'option_lists')
           for rows in facts.values() for row in rows) or method_holders(graph, name):
        return True
    if any(row['target'] == name and row['form'] == 'declarator' and ':' not in row['node']
           for path, _, facts in graph._kinds('assignments') if language_for(path) in ECMA
           for row in facts.get('assignments', ())):
        return True
    if '.' in name or model_known(graph, name):
        return '.' not in name or bool(graph.writes(name) if written is None else written) or bool(graph.field_reads(name))
    for description in describe(graph.schemas()):
        if any(name.casefold() in columns for columns in [*(table['columns'] or {} for table in description['tables'].values()),
                                                         *description['altered'].values()]):
            return True
    return bool(graph.writes(name) if written is None else written) or bool(zod_bounds(graph, name))


def _fits_path(root, query):
    """A free-text query may exceed a filename or path limit before the map ever sees it."""
    parts = query.replace('\\', '/').split('/')
    if os.name == 'nt':
        return all(len(part.encode('utf-16-le', 'surrogatepass')) <= 510 for part in parts)
    path = os.fsencode(root / query)
    if len(path) <= 255:
        return True
    limit = os.pathconf(root, 'PC_NAME_MAX')
    total = os.pathconf(root, 'PC_PATH_MAX')
    return (total < 0 or len(path) < total) and (limit < 0 or all(len(os.fsencode(part)) <= limit for part in parts))


def _repository_path(cfg, query):
    """The query as a path of the repository when it names a file or a folder there, normalized (`./app/` is `app`,
    `.\\app` too), else None: a file at the repository's root (`fees.py`) is a PATH query as well."""
    path = posixpath.normpath(query.replace('\\', '/'))
    if path.startswith(('/', '../')) or path == '..' or re.match(r'[A-Za-z]:', path):
        return None
    return path if _fits_path(cfg.root, path) and ((cfg.root / path).is_dir() or (cfg.root / path).is_file()) else None


def _held_methods(graph, name):
    """The ids of the functions an `object.method` query names by holder and name, as `MapHandle.call_index` keys
    them (the node's holder, else its qual's prefix; its name, else its qual's last part), compared casefolded: `show
    employeeService.update` ranks `employee.service.ts:update` first among the methods named update. A member the
    reader names only through its holder (`member`: an arrow function or function expression that is a property or
    a class field, `getAll: (params) => ...`, whose node is `<anonymous@33,11>`) is named by that member's name, so
    each member a holder line counts is found (`owners.method_holders`). So is a member whose name a module function
    of that file has too, which the map names by its line (`sliceDateRangeByMonth@490`: gate-0, `show
    capacityService.sliceDateRangeByMonth`, as a generated functions region writes it, was not on the map)."""
    from flowguard.structure import store
    holder, dot, method = name.casefold().rpartition('.')
    if not dot or not holder or '.' in holder or not method:
        return set()
    held = set()
    for ident, qual, raw in graph.con.execute(
            "SELECT id, qual, raw FROM node WHERE kind IN ('function', 'method') AND (short = ? COLLATE NOCASE "
            "OR instr(lower(short), ?) = 1 OR qual LIKE '%<anonymous@%')", (method, method + '@')):
        data = store.unpack(raw) if raw else {}
        own = data.get('holder') or (qual.rpartition('.')[0] if '.' in qual else '')
        spelled = data.get('member') or data.get('name') or qual.rpartition('.')[2]
        if own.casefold() == holder and spelled.casefold() == method:
            held.add(ident)
    return held


def _stored_text(name, raw):
    """The text of stored owner-archive bytes (a request, a choice's reply or its offer) as `show` prints it, read as
    the archive's checks read them (`document_text`: UTF-8, or UTF-16 by its byte order mark); bytes that are no such
    text raise ValueError with the decoder's own text, nothing is replaced."""
    decoded, problem = document_text(name, raw)
    if problem:
        raise ValueError(problem)
    return decoded[0]


def _request_links(cfg, row, full):
    """Only explicit links. A later entry can itself be replaced, disputed or retired."""
    from .sources import catalog, parse

    if later := row['superseded_by']:
        yield f'{row["id"]} is superseded by {", ".join(later)} -> review replacements and their scope'
    if full:
        if earlier := row['supersedes']:
            yield f'{row["id"]} supersedes {", ".join(earlier)}'
        found = catalog(cfg)
        links = [f'{kind}.{item.id}' for kind, table in [('rule', found.rules), ('known', found.known)]
                 for item in table.values() if item.source and row['id'] in parse(item.source, strict=True).rids]
        if links:
            yield 'cited by ' + ', '.join(links)
        if found.issues:
            yield 'catalog links may be incomplete -> python -m flowguard show rules'


def _choice_view(cfg, identifier, row):
    """`show R106` of a choice: the owner's reply (or that they selected with no words of their own), the options the agent
    offered as the agent's words, and the option text each pick is."""
    def block(name, raw):
        text = _stored_text(name, raw)
        return text if text.endswith(('\n', '\r')) else text + '\n'
    if row['unverified']:
        title = f'STORED {identifier} (original unverifiable here)'
        said = 'selection without a typed reply:' if row['reply'] == 'selected' else 'stored reply:'
    else:
        title = f'OWNER {identifier} chose among options the agent offered'
        said = "the owner selected, with no words of their own:" if row['reply'] == 'selected' else "the owner's reply:"
    return (f'{title}\n{said}\n'
            + block(f'.flowguard/requests/{identifier}.md', read_request_bytes(cfg.root, identifier))
            + f"options the agent offered (the agent's words, not the owner's) {row['offer']}:\n"
            + block(row['offer'], read_offer_bytes(cfg.root, identifier))
            + '\n'.join(f'picked: {json.dumps(text, ensure_ascii=False)}' for text in row['picked']))


def _show_finding(cfg, query):
    from .differences import display
    from .signals import FAMILIES, family_of
    from .sources import catalog

    if query.startswith('ledger:legacy:') and query.removeprefix('ledger:legacy:').count(':') >= 2:
        return _show_legacy_item(cfg, query)
    entries = [entry for entry in catalog(cfg).known.values() if entry.finding == query]
    if reviews := [entry for entry in entries if entry.act == 'reviewed']:
        return _show_review(cfg, query, reviews)
    family = family_of(query)
    if (FAMILIES[family][2] or family in ('pair', 'values')) and _show_current_structure(cfg, query, entries):
        return 0
    runs = [run for run in cache.read_runs(cfg) if run['stamp'] is not None]
    lines = [text for run in runs for line in run['lines'] if line['name'] == query for text in _finding_line(line)]
    lines.extend(_known_line(entry) for entry in entries)
    if not lines and _sentence(query.partition(':')[2]):
        return None  # No exact finding. The words after the colon can be a task.
    if not lines:
        last = f" ({runs[0]['run']} at {_when(runs[0]['stamp'])})" if runs else ' (no run recorded)'
        lines.append(f'finding {query}: not in the last run{last}; python -m flowguard check --static --all lists every finding')
    display('\n'.join(lines))
    return 0


def _show_current_structure(cfg, query, entries):
    from . import anchors, health, owners
    from .differences import display

    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        start = owners.baseline(cfg)
        found = owners.static_findings(cfg, graph, anchors.collect(graph), everything=not start, reviewing=query)
        issues = [issue for issue in found.issues if issue.name == query]
        if not issues:
            return False
        proof, reason = health.review_proof(graph, issues) if start else ('', 'there is no recorded comparison base')
    can_review = bool(proof) and not entries
    review_copies = can_review and issues[0].family == 'copies'
    lines = [f'{query}: current structural finding']
    for issue in issues:
        places = dict.fromkeys((*issue.review_sites, *health.finding_places(issue)))
        lines.extend((issue.text, *issue.detail, *(f'    site {site}' for site in places)))
        if issue.step:
            step = health.copies_review_step(query, issue.step) if review_copies else issue.step
            lines.append(f'    Next: {step}')
    lines.extend(_known_line(entry) for entry in entries)
    if can_review and not review_copies:
        lines.append(f'{health.review_command(query)} records a review')
    elif reason:
        lines.append(f'Current review evidence: {reason}')
    display('\n'.join(lines))
    return True


def _show_legacy_item(cfg, query):
    from dataclasses import asdict
    from . import ledger
    from .differences import display

    key = query.removeprefix('ledger:legacy:')
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        entries = ledger.legacy_inventory(cfg, graph, key=key)
    if entries:
        display('\n'.join(text for entry in entries
                          for text in _finding_line(asdict(_legacy_item_line(entry)), locations={})))
    else:
        display(f'{query}: no matching legacy production entry in the current {ledger.LEDGER}')
    return 0


def _show_review(cfg, query, entries):
    from . import anchors, health, owners
    from .differences import display

    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph))
    reason, issues = found.reviews[query]
    state = f'review expired: {reason}' if reason else 'reviewed, kept with the same evidence'
    lines = [f'{query}: {state}']
    for entry in entries:
        lines.extend((f'known.{entry.id}: act reviewed', f'    reviewed_at: {entry.reviewed_at}',
                      f'    why: {entry.why}', f'    evidence: {entry.evidence}',
                      *(f'    site {site}' for site in entry.sites)))
    for issue in issues:
        lines.extend((issue.text, *issue.detail))
    if reason and issues:
        lines.append(f'Next: review it again with {health.review_command(query)}, or fix it')
    display('\n'.join(lines))
    return 0


def _path_notice(cfg, query):
    """An existing path outside the map, or a path changed since this task's Git baseline."""
    from ..map.common import git_path_object, git_renames
    from .owners import baseline

    if not any(mark in query for mark in ('/', '\\', '.')):
        return ''
    if ':' in query and not re.match(r'^[A-Za-z]:[/\\]', query):
        return ''
    path = (cfg.root / query.replace('\\', '/')).resolve()
    if not path.is_relative_to(cfg.root):
        if path.exists():
            return f'{query} lies outside the project root ({cfg.root}); the map reads only files under it'
        return ''
    if path.exists():
        return ''
    relative = path.relative_to(cfg.root).as_posix()
    start = baseline(cfg)
    if not start or git_path_object(cfg.root, start, relative) is None:
        return ''
    moved = next((now for now, old in git_renames(cfg.root, start).items() if old == relative), None)
    return (f'{relative} moved to {moved} in this change' if moved else
            f'{relative} was deleted since the task start')


def _file_view_node(graph, file, name):
    """Resolve the same map node through the file or importable name, including functions in test files."""
    from .anchors import _agreement_positions

    module = graph.con.execute('SELECT module FROM file WHERE path = ?', (file,)).fetchone()
    if module is None:
        return None
    direct = graph.node(module[0] + ':' + name)
    if (direct is not None and direct['file'] == file and
            (direct['kind'] != 'const' or direct['language'] == 'python')):
        return direct
    found = _agreement_positions(graph, {file: module[0]})[module[0]].get(name, ())
    return graph.node(found[0]) if len(found) == 1 else None


def _dotted_view_node(graph, query):
    """Read a dotted locator only when one module boundary identifies one map node."""
    if ':' in query or not all(part.isidentifier() for part in query.split('.')):
        return None
    choices = {}
    for index, character in enumerate(query):
        if character == '.':
            spelling = query[:index] + ':' + query[index + 1:]
            if ident := graph.canonical(spelling):
                choices[ident] = spelling
    return next(iter(choices.items())) if len(choices) == 1 else None


def _constant_lines(graph, name, declarations):
    from ..map.common import literal_value
    lines = []
    named_peers = set()
    plural = len(declarations) > 1
    if plural:
        values = {row['value'] for row in declarations}
        lines.append(f'{len(declarations)} declarations' + ('; values differ' if len(values) > 1 else ''))
    for row in declarations:
        title = '' if plural else name + ' '
        lines.append(f'{row["file"]}:{row["line"]} {title}= {row["value"]}')
        value = literal_value(row['value'])
        if len(named_peers) < NODE_NAMES and (type(value) in (tuple, list, set, dict) or type(value) is str and len(value) >= 20):
            peers = graph.con.execute("SELECT n.file,n.line,n.qual FROM node n JOIN file f ON f.path=n.file "
                                      "WHERE n.kind='const' AND n.file!=? AND n.file LIKE '%.py' AND f.is_test=0 "
                                      "AND n.fp=(SELECT fp FROM node WHERE id=?) ORDER BY n.file,n.line,n.qual LIMIT ?",
                                      (row['file'], row['id'], NODE_NAMES))
            for peer in peers:
                if peer not in named_peers:
                    path, line, qual = peer
                    lines.append(f'same value as {path}:{line} {qual}')
                    named_peers.add(peer)
                    if len(named_peers) == NODE_NAMES:
                        break
        for reader in graph.constant_readers(row['id']):
            if node := graph.node(reader):
                lines.append(f'read by {node["qual"]} ({node["file"]}:{node["line"]})')
        for default in graph.constant_defaults(row['id']):
            field = default['field'].partition(':')[2]
            lines.append(f'default of {field} ({default["file"]}:{default["line"]})')
    return list(dict.fromkeys(lines))


def _field_declarations(graph, name):
    fields = graph.python_fields(name.rpartition('.')[2])
    if '.' in name:
        return [row for row in fields if row['field'].partition(':')[2] == name]
    return fields


def _field_fact(row):
    field = row['field'].partition(':')[2]
    default = (f', default {row["value"]!r}' if row['literal'] or 'values' in row else
               f', default {row["expr"]}' if row.get('expr') else '')
    return f'{field} ({row["file"]}:{row["line"]}{default})'


def _string_facts(graph, value):
    operators = {'Eq': '==', 'NotEq': '!=', 'Lt': '<', 'LtE': '<=', 'Gt': '>', 'GtE': '>=',
                 'Is': 'is', 'IsNot': 'is not', 'In': 'in', 'NotIn': 'not in'}
    uses = [f'compared at {file}:{line} {qual}' + (f' ({field} {operators.get(op, op)})' if field else '')
            for file, line, qual, field, op in graph.string_decisions(value)]
    for file, line, qual, callee, position in graph.recorded_string_arguments(value):
        argument = f'argument {position + 1}' if isinstance(position, int) else f'keyword {position}'
        uses.append(f'{argument} of {callee} in {qual} ({file}:{line})')
    for row in graph.constant_members(value):
        role = 'key' if row['context'] == 'constant_key' else 'member'
        uses.append(f'{role} of {row["declaration"]} ({row["file"]}:{row["line"]})')
    return [f'string {value!r}: {fact}' for fact in dict.fromkeys(uses)]


def _alias_score(name, alias, words):
    bound = alias.partition(' (')[0]
    short = bound.partition(':')[2].rpartition('.')[2]
    query = name.rsplit(':', 1)[-1].rpartition('.')[2]
    if bound.casefold() == name.casefold() or short.casefold() == query.casefold():
        return 1000
    return len(words & tokens(short))


def _sentence(text):
    """Explicit phrase separators, including punctuation in unspaced questions."""
    return re.search(r'\s|[，。！？、；：“”‘’「」,;()（）`]|[.?!]$', text.strip()) is not None


def show(cfg, query=None, *, full=False, last=False):
    if last:
        if query:
            raise ValueError('show --last takes no NAME: python -m flowguard show --last')
        return show_last(cfg, full)
    if query == 'AGENTS.md':
        return _show_init_preview(cfg, query, full=full)
    if query == 'CLAUDE.md':
        from . import docs
        path = cfg.root / query
        can_write = docs.write_guard(cfg.root)
        if can_write(path) and path.is_file() and _rules_block(_readable_rules(path)[0]) is not None:
            return _show_init_preview(cfg, query, full=full, can_write=can_write)
    from ..structure.readers.registry import language_for
    from .sources import catalog, catalog_files
    entries = None
    if query and (query == 'rules' or query.startswith(('rule.', 'known.'))) and catalog_files(cfg):
        # An invalid but present ID has its own diagnostic. A sentence starting with an ID is still a query.
        entries = catalog(cfg)
        # A source location or printed test selector can start with a directory such as rule.v2.
        path, _, member = query.partition(':')
        location = member.lstrip(':') and language_for(path)
        if '/' in query and not member:
            location = _repository_path(cfg, query)
        if (not query.partition('.')[2] or any(issue.subject == query for issue in entries.issues)
                or (not location and not _sentence(query))):
            return show_catalog(cfg, query, full, found=entries)
    if query and REQUEST_ID.fullmatch(query):
        request = cfg.root / '.flowguard/requests' / (query + '.md')
        if _fits_path(cfg.root, request.relative_to(cfg.root).as_posix()) and request.is_file():
            if query in catalog(cfg).rules:
                print(f'also a catalog rule: python -m flowguard show rule.{query}')
            row = request_state(cfg.root, query)
            if row and not row.get('edited') and not row.get('invalid'):
                if row.get('retired') or uncertain_retirement(row):
                    title = (f'RETIRED {query}: not the owner\'s words; original bytes remain in the archive.'
                             if row['retired'] else f'{query}: {row["retire_note"]}')
                    print(title, *_request_links(cfg, row, full), sep='\n')
                    return 0
                if row['kind'] == 'choice':
                    body = _choice_view(cfg, query, row)
                else:
                    title = f'STORED {query} (original unverifiable here)' if row['unverified'] else f'OWNER {query}'
                    body = title + '\n' + _stored_text(f'.flowguard/requests/{query}.md', request.read_bytes())
                print(*_request_links(cfg, row, full), body, sep='\n')
                return 0
            raise ValueError(f'{query}: stored original is not verified')
    if query:
        from .signals import family_of
        if ':' in query and not query.partition(':')[2][:1].isspace() and family_of(query):
            result = _show_finding(cfg, query)
            if result is not None:
                return result
        if _fits_path(cfg.root, query) and (path_notice := _path_notice(cfg, query)):
            from .differences import display
            from . import ledger
            file = query.replace('\\', '/')
            links = ledger.citations(cfg, file, full=full, again=_spelled(query)) if (cfg.root / file).is_file() else []
            display('\n'.join([f'show {query}', path_notice, *links]))
            return 0
    data = cache.read(cfg)
    rules = data['summary']['rules']
    if not query:
        raise ValueError('show needs a rule, function, request id or words')
    if entries is None:
        entries = catalog(cfg)
    if query in entries.rules:
        if query not in rules and query not in entries.known:
            return show_catalog(cfg, 'rule.' + query, full, found=entries)
        print(f'also a catalog rule: python -m flowguard show rule.{query}')
    if query not in rules and query in entries.known:
        return show_catalog(cfg, 'known.' + query, full, found=entries)        # a known entry's bare id: `show known.<id>`
    errors = [e for e in data['summary']['errors']
              if (query in rules and e['file'] == rules[query]['file'])
              or query in (cfg.root / e['file']).read_text(encoding='utf-8-sig')]
    if errors:
        for error in errors:
            print(f'red load {error["file"]}:{error["line"]}: {error["msg"]} -> fix the intent file')
        return 1
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        from .anchors import collect
        index = collect(graph)
        from .sources import linked_catalog
        entries, _ = linked_catalog(cfg, graph, entries)
        notice = _map_notice(graph)
        if query in rules:          # a rule's or a flow's view begins with what concerns its id and its anchors, its
            anchored = rules[query].get('anchors', ())      # own line and the copies of its anchors (listed below) left out
            concerning = [line for line in _concerning(cfg, data, graph, index, query, found=entries, path=None, anchored=set(anchored),
                                                       also=[name for name in anchored if name != query], full=full)[0]
                          if line != f'rule {query}: {rules[query]["decides"]}']
        if query in rules and rules[query].get('kind') == 'flow':
            from .debug import show_observation
            from .differences import display
            item = rules[query]
            _, pointers = _source_pointers(index, item.get('anchors', ()), graph, full=full)
            view = show_observation(cfg, query, index, cache.observations(cfg).get('events', ()))
            display('\n'.join([f'FLOW {query}', *([notice] if notice else []), *concerning, f'source: {item["source"]}',
                               f'{item["file"]}:{item["line"]}', *pointers, *view['lines']]))
            return int(view['status'] == 'red')
        if query in rules:
            item = rules[query]
            lines = [f'RULE {query}: {item["decides"]}', item.get('doc', '') if full else '', f'source: {item["source"]}',
                     f'{item["file"]}:{item["line"]}; {item.get("rows", 0)} literal rows', _literal_rows(item, full)]
            lines[1:1] = [*([notice] if notice else []), *concerning]
            for home in item.get('homes', []) if item.get('kind') == 'rule' else []:
                lines.append('home ' + home)
                if full:
                    lines.extend(f'  site L{s["line"]}: {s["field"]} {s["op"]} {s["const"]}' for s in graph.sites(home))
            for result in data['results'].get(query, {}).get('items', {}).values():
                lines.extend(result.get('red', []) + result.get('grey', []) + (result.get('info', []) if full else []))
            if item.get('kind') == 'rule':
                lines.extend(_silent_lines(cfg, index, query, full))
            anchors, pointers = _source_pointers(index, item.get('anchors', []), graph, full=full)
            lines.extend(pointers)
            if item.get('flows'):lines.append('via flow ' + ', '.join(dict.fromkeys(item['flows'])))
            lines.extend('navigation unknown: ' + value for value in item.get('navigation_unknown', []))
            lines.extend(_copy_pointers(graph, index, anchors, item.get('homes', []),
                         item.get('doc', '') + ' ' + item['decides'], full))
            from .deps import Now
            if data['results'].get(query) and (notice := _checked_result(data['deps'].get(query), Now(cfg, graph))):
                lines.insert(1, notice)
            from .differences import display      # copy pointers carry project names: escape what the console cannot show
            display('\n'.join(line for line in lines if line))
            return int(bool(data['summary']['errors']))
        if data['summary']['errors'] and any(query in (cfg.root / e['file']).read_text(encoding='utf-8-sig') for e in data['summary']['errors']):
            for error in data['summary']['errors']:
                print(f'red load {error["file"]}:{error["line"]}: {error["msg"]} -> fix the intent file')
            return 1
        # A file or folder of the repository is a PATH query: the module's lines, and the known sites under it.
        path = _repository_path(cfg, query)
        # A site as known.toml writes it, `path:symbol` with a file of the repository: the symbol's facts, or the node
        # branch for the function it names (one position of that file, as `sources.site_resolver` reads it).
        spot, colon, name = query.rpartition(':')
        # A source locator may name a missing file with spaces. Do not confuse it with a task
        # starting with a filename followed by a colon and a sentence.
        location = colon and name and not name[:1].isspace()
        file = _repository_path(cfg, spot) if location else None
        site = path is None and file is not None and (cfg.root / file).is_file()
        target = _file_view_node(graph, file, name) if site else None
        # Accept an exact test link as printed, including a method in a test class.
        test_links = []
        if path is None and not site and '::' in query:
            target, test_links = _test_link_target(graph, index, entries, query, full=full)
            if target:
                file, name, site = target['file'], target['qual'], True
            elif test_links:
                from .differences import display
                display('\n'.join([f'show {query}', *([notice] if notice else []), *test_links]))
                return 0
        # Actual nodes win even with punctuation in their names, such as <anonymous@2,23>.
        sentence = not target and _sentence(name)
        locator = bool(location and not sentence and language_for(spot))
        if sentence:
            site = False
            file = None
        if site:
            spot = file
        else:
            name = query
        direct_node = target or (None if site else graph.node(graph.canonical(query) or query))
        dotted = _dotted_view_node(graph, query) if direct_node is None and path is None and not site else None
        if dotted:
            direct_node = graph.node(dotted[0])
            target = direct_node
        anchors, pointers = _source_pointers(index, [query], graph, full=full)
        hidden = []         # the number of last-run lines `concerning` leaves out without --full
        from .docs import described_by, heading_lines, module_lines
        # A module's view and the texts that describe it (R98); a function's, method's or constant's texts (5.0 gate).
        module = module_lines(graph, path + '/' if (cfg.root / path).is_dir() else path, full=full, cfg=cfg) \
            if path is not None else None
        sections = heading_lines(graph, query) if path is None and not site else []
        described = module[1] if module else described_by(graph, *_described_places(graph, query, name, site=site,
                                                                                     target=target, file=spot))
        concerning, listed, known = _concerning(cfg, data, graph, index, query, found=entries, path=path, node=target,
                                                anchored={query} if anchors else (),
                                                symbol=name if site and target is None else None, full=full, hidden=hidden,
                                                described=described, site=f'{file}:{name}' if site else None)
        from .differences import display        # a known entry's words may hold what the console cannot show
        # Every view begins with its header, the map notice and what concerns the query (gate-6: an anchor's view; gate-4:
        # a site query, a map id and a module or document view began with their node or module line, the Map line in
        # their middle).
        citations = []
        if path is not None and (cfg.root / path).is_file():
            from . import ledger
            citations = ledger.citations(cfg, path, full=full, again=_spelled(query))
        opening = [f'show {query}' + (f' (read as {dotted[1]})' if dotted else ''), *([notice] if notice else []),
                   *test_links, *citations, *concerning, *sections]
        if anchors:
            display('\n'.join(opening))
            print('\n'.join(pointers))
            if members := {anchor.target for anchor in anchors if anchor.kind == 'sensor'}:
                from .owners import Change, baseline
                change = Change(cfg, graph, baseline(cfg))
                for old, previous, new, current in change.moved_members(query, members):
                    display(f'{old}:{previous} moved to {new}:{current} in this change')
                run = next((entry for entry in cache.read_runs(cfg)
                            if entry['stamp'] is not None and entry['run'] in ('pytest', 'check')), None)
                if run:
                    from .signals import not_compared_details
                    unchecked = [(line, not_compared_details(line['detail'])[2]) for line in run['lines']
                                 if line['kind'] == 'not compared']
                    reasons = [reason for line, detail in unchecked if line['text'] in (query, f'same {query}')
                               for reason in detail]
                    reasons.extend(f'{line["text"]} {detail[0]}' for line, detail in unchecked
                                   if line['function'] in members and detail)
                    if reasons:
                        display('copies not compared in the last run: ' + '; '.join(dict.fromkeys(reasons)))
            from .owners import agreement_writes, declaration_lines, field_lines, other_class, show_lines
            if owned := show_lines(cfg, graph, index, query):     # writes outside its writers, look-alikes
                display('\n'.join(owned))
            if FIELD_QUERY.fullmatch(query):        # what the map read about the field and who writes it, as the facts
                agreed = agreement_writes(cfg, graph, index, query)      # branch says; a write listed above once only
                # another class of the field's class name, which the agreements do not hold (PEMELPM-318), says so; the
                # Python reads of the field follow its writes, as in the view of a field no agreement names (PEMELPM-310)
                written = graph.writes(query)
                production, fixtures = _field_write_rows(graph, query, written)
                from .owners import _write_site
                unlisted = [row for row in production if _write_site(row) not in agreed]
                facts = [*filter(None, [_unknown_model(graph, query)]), *declaration_lines(graph, query),
                         *_write_lines(cfg, unlisted, other=lambda row: other_class(graph, index, query, row)),
                         *field_lines(graph, query, production, lambda files: _test_marks(cfg, files), full=full),
                         *_field_fixtures(cfg, fixtures, full=full, agreed=True)]
                facts = [line for line in dict.fromkeys(facts) if line not in owned]
                if facts:
                    display('\n'.join(facts if full else _limit(
                        facts, cfg.screen_lines, f'python -m flowguard show {_spelled(query)} --full lists them all')))
            from .debug import show_observation
            from types import SimpleNamespace
            model = SimpleNamespace(rules={rid: SimpleNamespace(id=rid, anchors=value.get('anchors', ()))
                                         for rid, value in rules.items()})
            view = show_observation(cfg, query, index, cache.observations(cfg).get('events', ()), model=model)
            if view['lines']:
                print('\n'.join(view['lines']))
            # An agreement (`same`, `same NAME ref`, writers, together) is checked by the same-name comparison or
            # statically, by no model: no `not referenced` line for it (gate-6).
            unused = set(_unmodelled(index, data['summary'], root=cfg.root)) & {
                a.name for a in anchors if a.kind not in AGREEMENT_KINDS}
            if unused:print('info: not referenced by a current model: ' + ', '.join(sorted(unused)))
            from .differences import display
            if copies := _copy_pointers(graph, index, anchors, [], query, full):
                display('\n'.join(copies))
            return 0
        if module is not None:          # R98: a module's contracts and connections, the texts right after its entries
            lines = [*opening, *module[0], *module[2]]
            if not full and any(line.startswith(('calls ', 'called by ')) for line in module[2]):
                lines = _limit(lines, cfg.screen_lines, f'python -m flowguard show {_spelled(query)} --full lists them all')
            display('\n'.join(lines))
            return 0
        node = direct_node
        from .owners import _counted, declaration_lines, field_models_line, holder_lines, model_lines
        if node and node['kind'] in ('model', 'table'):
            schema = model_lines(graph, node['qual'], file=node['file'])
        elif node is None and not FIELD_QUERY.fullmatch(name):
            schema = model_lines(graph, name, file=spot if site else None)
        else:
            schema = []
        if schema and (site or node):
            display('\n'.join([*opening, *schema]))
            return 0
        constants = graph.python_constants(node['qual'] if node else name, file=spot if site else None,
                                           ident=node['id'] if node and node['kind'] == 'const' else None)
        if constants and (site or node):
            display('\n'.join([*opening, *_constant_lines(graph, node['qual'] if node else name, constants)]))
            return 0
        if node:
            display('\n'.join([*opening, *_node_lines(graph, node, query, full=full, again=query)]))
            if '.' in node['qual'] or site and '.' in name:
                for anchor in index.entries:
                    if anchor.target == node['id'] and anchor.line:
                        from ..map.common import read_source
                        comment = read_source(cfg.root / anchor.file).splitlines()[anchor.line - 1].strip()
                        display('comment spelling: ' + comment)
            if node['kind'] == 'test':
                return 0
            found = graph.search_homes(node['id'], k=None,
                                       bound=any(anchor.target == node['id'] for anchor in index.entries))
            if candidates := _node_candidates(graph, index, node, found, full=full, again=query):
                display('\n'.join(candidates))
            return 0
        if site and not graph.con.execute('SELECT 1 FROM file WHERE path = ?', (spot,)).fetchone():
            display('\n'.join([*opening, f'{spot} is excluded from the map: no mapped file at that path']))
            return 0
        fields = _field_declarations(graph, name) if not site else []
        # Qualifying a field must not hide a function with the original spelling.
        function_name = name
        if len(fields) == 1 and '.' not in name:
            name = fields[0]['field'].partition(':')[2]
        if fields and '.' not in name:
            field_lines = [f'fields named {name}:', *(_field_fact(row) for row in fields)]
        else:
            field_lines = []  # the writer view already renders class-body defaults as declarations
        words = tokens(name)
        spaced = re.sub(r'[\s_]+', '', name).casefold() if re.search(r'\s', name.strip()) else ''
        # Unspaced Chinese can be a sentence or a method name. A qualified name or an actual
        # unresolved call is still a code lookup, even when it shares words with a rule.
        from .owners import name_only_calls
        ambiguous = not site and name.isidentifier() and '_' not in name and any(not w.isascii() for w in words)
        calls = name_only_calls(graph, name) if ambiguous else None
        prose = not (site or locator) and (_sentence(name) or (ambiguous and not calls))
        read = [*schema, *_constant_lines(graph, name, constants), *field_lines, *declaration_lines(graph, name, file=spot if site else None)]
        if not site and not FIELD_QUERY.fullmatch(name):  # fields or holders found elsewhere belong to bare queries
            read += [*filter(None, [field_models_line(graph, name)]), *holder_lines(graph, name, full=full)]
        ranked = [(3000 - order, line) for order, line in enumerate(read)]
        knows = bool(read)          # the map read the name itself: names that share a word with it wait for --full
        named = False               # a rule names it too: no `not on the map` line
        exact_alias = False
        unknown, written = '', None
        if FIELD_QUERY.fullmatch(name):      # Model.field or table.column: who writes it
            written = graph.writes(name)
            # In the map's order (file, then line as a number), unclear ones last: each write ranks a little below the
            # one before it, all within (1998, 2000].
            production, fixtures = _field_write_rows(graph, name, written)
            ranked.extend((2000 - order / max(len(production), 1), line)
                          for order, line in enumerate(_write_lines(cfg, production)))
            ranked.extend((1600 - order / max(len(fixtures), 1), line)
                          for order, line in enumerate(_field_fixtures(cfg, fixtures, full=full)))
            unknown = '' if fields else _unknown_model(graph, name)
            from . import health, owners as checks       # several files write it and nobody owns it: say so first
            name_writes = checks.name_write_lines(graph, (), name)
            ranked.extend((1999 - order / max(len(name_writes), 1), line) for order, line in enumerate(name_writes))
            change = checks.Change(cfg, graph, None)
            for issue in health.writers(change, index, written, listed=True).issues:
                ranked.append((2001, _structure_line(cfg, issue)))
            ranked.extend((2001, line) for line in health.co_written(change, name, index))
            reads_lines = checks.field_lines(graph, name, production, lambda files: _test_marks(cfg, files), full=full)
            ranked.extend((1998 - order / max(len(reads_lines), 1), line) for order, line in enumerate(reads_lines))
            if not written:     # no code writes it now (PEMEL23-6c): what the task-start code wrote and read of it that
                then = checks.Change(cfg, graph, checks.baseline(cfg))      # no function does now
                if then.baseline:
                    # a read compares by its function and kind, never its line: one only moved, or a field nothing
                    # writes (a @property, an attribute only read) on an unchanged tree, is listed once, as it reads now
                    reads = {(row['node'], row['method']) for row in graph.field_reads(name)}
                    former = then.baseline_field_reads(name)
                    copies = checks.whole_record_line(graph, name, former)
                    if copies:
                        ranked.append((1997, copies))
                    old = [*(line + AT_START for line in _write_lines(cfg, then.baseline_writes(name))),
                           *dict.fromkeys(checks.python_read_line(row, name, AT_START)
                                          for row in former if row['field'] != '*'
                                          and (row['node'], row['method']) not in reads)]
                    ranked.extend((1500 - order / len(old), line) for order, line in enumerate(old))
        if any(row['name'] == name for row in graph.labels_read(graph.label_rows())):  # the family the block reports
            from . import health, owners as checks
            for issue in health.labels(checks.Change(cfg, graph, None), name).issues:
                ranked.append((2001, _structure_line(cfg, issue)))
        for rid, rule in rules.items():
            score = 1000 if name.casefold() in {rid.casefold(), rule['decides'].casefold()} else 0
            named = named or bool(score)
            score += 4 * len(words & tokens(rule['decides'] + ' ' + rule.get('doc', '')))
            if score and rid not in listed:        # a rule that concerns the query is listed first already
                ranked.append((score, f'rule {rid}: {rule["decides"]} {rule.get("doc", "")}'))
        if prose and entries.known:        # words: the known entries whose why or ask shares one, after the names
            known_runs = cache.read_runs(cfg)
            for entry in entries.known.values():
                if entry.id not in known and (shared := words & tokens(f'{entry.why} {entry.ask}')):
                    ranked.append((900 + len(shared), _known_line(entry, known_runs)))
        owners = graph.outline(('function', 'method', 'class'))
        if site:
            owners = {ident: row for ident, row in owners.items() if row['file'] == spot}
        held = _held_methods(graph, function_name)
        decided = {}
        for ident, field, identity in graph.con.execute('SELECT node, field, identity FROM site'):
            decided.setdefault(ident, []).append((field or '') + ' ' + (identity or ''))
        exact = []          # the functions, methods and classes the name or `object.method` names
        for ident, item in owners.items():
            last = item['qual'].rsplit('.', 1)[-1]          # a member the map names by its line, `name@490`, is name
            names = {ident.casefold(), item['qual'].casefold(), last.casefold(), re.sub(r'@\d+$', '', last).casefold()}
            # A compound class name also accepts its spaced spelling.
            class_words = item['kind'] == 'class' and bool(spaced) and spaced == last.replace('_', '').casefold()
            score = 1000 if function_name.casefold() in names or ident in held or class_words else 0
            # Only an owner whose text can hold a query word is split into words (may_share is exact).
            if any(may_share(words, text) for text in decided.get(ident, ())):
                sites = graph.sites(ident)
                score += 2 * len(words & tokens(' '.join(s['field'] + ' ' + (s['identity'] or '') for s in sites)))
            if may_share(words, ident + ' ' + item['doc']):
                score += len(words & tokens(ident + ' ' + item['doc']))
            if score >= 1000:
                exact.append((score, ident))
            elif score:
                ranked.append((score, f'{ident} {item["file"]}:{item["line"]}'))
        exact.sort(key=lambda row: (-row[0], row[1]))
        links = []
        views = []          # one function or a few: each one's node view, before the word matches
        if len(exact) <= NODE_VIEWS:
            writes, callers = (graph.writes(), graph.resolved_calls()[1]) if exact else (None, None)
            from ..structure.homes import ranked as rank_homes, review_homes
            from .sources import site_navigation
            navigation = site_navigation(graph, entries) if exact and not site else {}
            for _, ident in exact:
                node = graph.node(ident)
                if not site and node['kind'] in ('function', 'method'):
                    governed = _governed(entries, navigation, None, ident, None)
                    for rule in _governing_rule_lines(cfg, entries, governed) if governed else ():
                        links.append(f'{node["file"]}:{node["qual"]}: {rule}')
                    links.extend(_linked_tests(graph, index, node))
                views += _node_lines(graph, node, ident, full=full, again=ident, writes=writes, callers=callers)
                candidates = [] if site else rank_homes(candidate for _, candidate in review_homes(graph.con, ident))
                views += _node_candidates(graph, index, node, dict(candidates=candidates), full=full, again=ident)
        else:
            ranked.extend((score, f'{ident} {owners[ident]["file"]}:{owners[ident]["line"]}') for score, ident in exact)
        if len(exact) > 1:
            definitions = graph.definition_imports(ident for _, ident in exact)
            tests = {file for file, in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
            for _, ident in exact:
                imported = definitions[ident] - {owners[ident]['file']}
                production = _counted(len(imported - tests), 'production file')
                test = sorted(imported & tests)
                examples = f' ({", ".join(test if full else test[:3])})' if test else ''
                count = f'{production}, {_counted(len(test), "test file")}{examples}'
                views.append(f'{owners[ident]["file"]}:{owners[ident]["qual"]}: imported by {count}')
        if not site:
            for ident, aliases in graph.import_aliases(name).items():
                item = graph.node(ident)
                for alias in aliases:
                    score = _alias_score(name, alias, words)
                    exact_alias = exact_alias or score == 1000
                    ranked.append((score, f'{alias} -> {ident} {item["file"]}:{item["line"]}'))
        if not read and not exact and not exact_alias and not named and written is None:
            declared = graph.con.execute("SELECT id, file, line FROM node WHERE kind != 'module' AND qual=? "
                                         "AND (? IS NULL OR file=?) ORDER BY file,line", (name, file, file)).fetchall()
            ranked.extend((1000, f'{ident} {path}:{line}') for ident, path, line in declared)
            knows = knows or bool(declared)
        knows = knows or bool(exact) or exact_alias
        if not prose and not knows and not named and not unknown and not sections and not _map_knows(graph, name, written):
            unknown = (f'not on the map: no function, class, type, constant, enum, Prisma model or field, '
                       f'or SQL table or column is named {name} (other string literals and resource text are not searched)')
        ranked.sort(key=lambda row: (-row[0], row[1]))
        matches = [line for score, line in ranked if score < 1000]
        exact_lines = [line for score, line in ranked if score >= 1000]
        strings = [] if site else _string_facts(graph, query)
        ordered = [*exact_lines, *views] if schema or function_name != name else [*views, *exact_lines]
        # A field view can expand 'name' to Model.name. A case-insensitive match is not proof that
        # the short name used by the caller still exists.
        if calls is None:
            calls = name_only_calls(graph, name if site else query)
        unresolved = [f'call by name: {place}' for place in calls] if unknown else []
        if calls and not site:
            from .owners import Change, baseline, removed_calls
            removed = removed_calls(Change(cfg, graph, baseline(cfg)), only=query)
            if removed.lines:
                unresolved = [removed.lines[0].text, *(f'call by name: {place}' for place in removed.lines[0].detail)]
        suggestions = []
        if prose and not (knows or named):
            from .sources import catalog_matches
            suggestions = [_rule_line(said, pointer=True, tentative=True)
                           for said in catalog_matches(entries.rules.values(), query, cfg)]
        if prose and not (unknown or sections or named or strings or ordered or matches or suggestions):
            unknown = 'no matching names or rules'
        head = [*opening, *links, *suggestions, *strings, *([unknown] if unknown else []), *unresolved, *ordered]
        complete = [*head, *([f'word matches: the {_counted(len(matches), "line")} below only share'
                              f'{"s" if len(matches) == 1 else ""} a word with {query}'] if matches else []), *matches]
        from .differences import display          # a structure line carries Chinese text: escape what the console cannot show
        if full:
            display('\n'.join(complete))
            return 0
        # Without --full the screen holds `screen_lines` lines: when the map knows the name itself, names that merely
        # share a word with it wait for --full. The last line counts what --full adds below the last line shown, the
        # last run's lines that its own count line counts aside (unless that line is cut away too).
        view = head if knows else complete
        if len(view) > cfg.screen_lines or (knows and matches):
            kept = view[:cfg.screen_lines - 1]
            marker = len(opening) - 1           # the index of the last run's count line, when it has one
            adds = len(complete) - len(kept) + (hidden[0] - 1 if hidden and marker >= len(kept) else 0)
            sharing = f', {len(matches)} of them only share{"s" if len(matches) == 1 else ""} a word with {query}' \
                if matches and len(head) >= len(kept) else ''
            qualified = (f' (exact view: python -m flowguard show {_spelled(exact[0][1])})'
                         if len(exact) == 1 and sharing else '')
            view = [*kept, f'... {adds} more lines{sharing}: python -m flowguard show {_spelled(query)} --full lists them all'
                    + qualified]
        display('\n'.join(view))
    return 0


def write_docs(cfg):
    """`python -m flowguard docs`: rewrite every generated region of the repository's Markdown files from the map
    (`docs.rewrite`); one line per region it rewrote or could not write. 1 when one could not be written. The session
    brief's count of regions out of date (`cache.structure_summary`, which a check saves) becomes what is left: the
    regions it could not write; without a saved summary nothing is saved."""
    from . import docs
    agents = cfg.root / 'AGENTS.md'
    can_write = docs.write_guard(cfg.root)
    docs.require_write_path(cfg.root, agents, can_write)
    docs.cache_write_paths(cfg, can_write)
    decoded, _ = _rules_text(agents)
    if decoded is not None:
        docs.validate_owner_region_for_docs(agents.name, decoded[0])
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        done = docs.rewrite(graph, can_write)
        saved = cache.structure_summary(cfg)
        if saved is not None:
            left = sum(bool(problem) for *_, problem in done)
            with graph.con:
                cache.save_structure(graph.con, dict(saved, regions=left, unwritable=left))
    for document, line, kind, argument, problem in done:
        print(f'{document}:{line} generate {kind} {argument}: ' + (problem or 'rewritten') if kind else problem)
    owner_changed = False
    if decoded is not None:
        text, bom, encoding = _readable_rules(agents)
        region, _ = docs.owner_region(cfg, newline=docs.line_ending(text))
        updated, line = docs.replace_owner_region(text, region, docs.owner_region_bounds(agents.name, text))
        owner_changed = updated != text
        if owner_changed:
            agents.write_bytes(bom + updated.encode(encoding))
            print(f'AGENTS.md:{line} every-task rules: ' + ('rewritten' if region else 'removed'))
    if not done and not owner_changed:
        print('no generated region is out of date')
    return int(any(problem for *_, problem in done))


def add_known_entry(cfg, options):
    """`python -m flowguard known add`: one entry appended to .flowguard/known.toml (`sources.add_known`), and what
    it holds."""
    from .sources import KNOWN, add_known
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        entry = add_known(cfg, graph, '' if options.finding == '-' else options.finding, act=options.act, why=options.why,
                          ask=options.ask, identifier=options.identifier, sites=options.site, evidence=options.evidence)
    print(f'known.{entry.id} added to {KNOWN}: act {entry.act}, sites {", ".join(entry.sites)}'
          + (f', finding {entry.finding}' if entry.finding else ''))
    if entry.act == 'reviewed':
        print(f'review recorded for these exact members; python -m flowguard show {entry.finding} checks it now')
    elif entry.act != 'ask':
        print('the next run lists it as loosened, as every new entry whose act is not ask')
    return 0


class _Own:
    """What `check` finds itself, beside the deliveries of its pytest batch (`signals.delivery`): findings
    (`health.Issue`) of the families that need no map, lines already of their kind, the families and finding names
    its own checks judged in full (`ran`: a known entry naming one that is no longer found is `known fixed?`), and
    its batch's pytest exit code, seconds (FlowGuard's own share of them is in the batch's report), output file and
    the end of that output."""

    def __init__(self):
        self.issues, self.lines, self.code, self.seconds, self.output, self.tail = [], [], 0, 0.0, None, []
        self.ran = set()        # what check's own checks judged in full (`signals.deliver`'s `ran`)
        self.touched = set()    # the members of its own findings this change touches (`signals.deliver`)
        self.cached_intent = None   # valid cache data, read alongside the checked change's scope
        self.production_legacy = None  # ledger inventory from the direct route when no pytest batch ran
        self.ledger_phase_seconds = Counter()

    def red(self, family, name, subject, what, step, *, places=(), files=(), detail=()):
        from .signals import finding
        self.issues.append(finding(family, name, subject, [what], step, places=places, files=[file for file in files if file],
                                   detail=detail))

    def ledger(self, result):
        from .ledger import extra_lines

        self.production_legacy = result.production_legacy
        self.ledger_phase_seconds.update(result.phase_seconds)
        issues, ran = _ledger_findings(result)
        self.issues += issues
        self.lines += extra_lines(result)
        self.ran |= ran

    def history(self, messages):
        """The reds of the intent rules' history (`history.check`): a rule removed without its reason."""
        for message in messages:
            what, step = _step_of(message, 'show the rule and correct its source, binding or regression rows')
            subject, colon, rest = what.partition(': ')
            self.red('input', f'history:{what}', subject if colon else 'history', rest if colon else what, step)

    def delivery(self):
        from .signals import delivery
        return delivery(self.issues, self.lines, touched_functions=self.touched, ran=self.ran)


def _step_of(message, step):
    """(what, step) of a message that may carry its own step after its last ' -> ', in ASCII; else `step`."""
    from .signals import ascii_text, split_step
    what, own = split_step(ascii_text(message))
    return what, own or step


def _index_findings(index, *, old, found=None):
    """The findings of the flowguard comments, in the words of a pytest session: a malformed comment is red (it
    disables checks, D4), and a source file that does not parse is not compared, only that file. Copies the comments
    show to take different parameters are one `same:NAME` finding, old where its name is in `old` (the static
    findings' `old_parameters`: the copies took these parameters at the task start), as in a pytest session
    (`signals.parameters_finding`)."""
    from .signals import ascii_text, finding, not_compared, parameters_finding, split_step
    reds, unparsed, copies = {}, {}, []
    for issue in index.diagnostics(found):
        place = f'{issue.file}:{issue.line}' if issue.line else issue.file
        if issue.level == 'red' and issue.code == 'parameters':     # copies that take different parameters: one line
            copies.append(parameters_finding(issue.name, ascii_text(issue.message), issue.step, issue.places,
                                             old=issue.name in old, detail=issue.detail))
        elif issue.level == 'red':
            what, step = split_step(ascii_text(issue.message))
            entry = reds.setdefault(f'comment:{place}:{issue.code}', dict(place=place, file=issue.file, whats=[],
                                                                          step=step or 'correct this flowguard comment'))
            entry['whats'].append(what)
        elif issue.code == 'source-syntax':
            unparsed.setdefault(issue.file, []).append('cannot be parsed: ' + ascii_text(issue.message))
    return ([*copies, *(finding('input', name, f'comment {entry["place"]}', entry['whats'], entry['step'],
                                places=(entry['place'],), files=(entry['file'],)) for name, entry in reds.items())],
            [not_compared(file, reasons, places=(file,), scope=True) for file, reasons in unparsed.items()])


def _ledger_findings(result):
    """The fallback ledger's findings, in the words of a pytest session, as (issues, ran): each red one line, the entry
    to copy in its detail (`ledger check` prints it as well); each section 5.0 removed one red input line
    (`ledger.section_removed`); and the ledger family in `ran` when a ledger was compared with the map in full, none
    of it unverified, as a pytest session names it (a known entry naming a ledger finding no longer found is then
    `known fixed?`)."""
    from .ledger import LEDGER, section_removed
    from .signals import LEDGER_STEP, ascii_text, finding
    issues = [finding('ledger', f'ledger:{issue.text}', 'ledger', [ascii_text(issue.text)], issue.step or LEDGER_STEP,
                      places=(LEDGER, *re.findall(r'(?<![\w./-])[\w./-]+\.[A-Za-z]\w*:\d+', issue.text)),
                      files=(LEDGER, issue.file) if issue.file else (LEDGER,), detail=list(issue.fix), fresh=fresh)
              for fresh, findings in ((True, result.red), (False, result.before)) for issue in findings]
    for name in result.sections:
        subject, what, step = section_removed(name)
        issues.append(finding('input', f'ledger-section:{name}', subject, [what], step, places=(LEDGER,), files=(LEDGER,)))
    return issues, {'ledger'} if result.present and not result.grey else set()


def _legacy_lines(groups):
    """The `--all` legacy groups show a few examples on the terminal and every location in the receipt."""
    from .ledger import LEDGER, LEGACY_STEP, OPEN_ENDS, legacy_heading, legacy_location
    from .owners import _counted
    from .signals import Line, ascii_text
    lines = []
    for ending, items in groups.items():
        label = OPEN_ENDS[ending]
        locations = tuple(ascii_text(legacy_location(item)) for item in items)
        preview = ', '.join(locations[:5])
        if len(locations) > 5:
            preview += f' (+{len(locations) - 5} more; show --last lists all)'
        text = f'ledger legacy: {label}: {_counted(len(items), "handler")}: {preview}'
        lines.append(Line('before', f'ledger:legacy:{label}', '', text, LEGACY_STEP, (LEDGER,),
                          (ascii_text(legacy_heading(groups)), *locations)))
    return lines


def _legacy_item_line(item):
    """One queryable legacy entry, retaining the current reader's uncertainty and recorded reason."""
    from .ledger import LEDGER, LEGACY_STEP
    from .signals import Line

    state = 'reviewed' if item.reviewed else 'open'
    detail = [f'ledger reason: {item.reason}']
    if item.broad:
        detail.append('broad catch')
    if item.problem:
        detail.append(item.problem)
    if item.reviewed:
        detail.append(f'review: {item.reviewed}')
    return Line('known' if item.reviewed else 'before', item.name, '', f'ledger legacy {state}: {item.key} ({item.ending})',
                '' if item.reviewed else LEGACY_STEP, item.locations or (LEDGER,), tuple(detail))


def _declared_at(model, identifier):
    """`file:line` of the declaration `identifier` (as a pytest session names it), '' when the model has none."""
    declaration = model.rules.get(identifier) or model.flows.get(identifier)
    return f'{model.file_of[identifier]}:{declaration.line}' if declaration is not None and identifier in model.file_of else ''


def _site(rule, target):
    """The place of a rule home's function as the 4.3 lines spell one, `path:qualified name`; its target without an
    anchor."""
    home = next((home for home in rule.homes if home.target == target and getattr(home, 'anchor', None)), None)
    return f'{home.anchor.file}:{home.anchor.qual}' if home is not None else target


def _rule_finding(model, rid, values, *, old=False):
    """The one `rule:ID` finding of an intent rule's red results, in the words a pytest session gives the same results
    (`plugin.Observations._rule_red`): the rule's own reds first, then the code's at its homes (the smallest input
    first), its first step from `signals.rule_steps` over every red, every step and the owner's words in its detail.
    `old`: the results' `anchor_before` (`engine.Engine.anchor_errors`), copies of its anchor that took their different
    parameters at the task start: the finding is old, touched where the change touches the rule's file or a copy's."""
    from .signals import finding, rule_steps
    from .sources import parse, source_text
    rule = model.rules[rid]
    where = _declared_at(model, rid)
    sites = [_site(rule, home.target) for home in rule.homes if not hasattr(home, 'scenario')]
    whats, said, at, places, witnesses = [], [], [], [], []
    files = [model.file_of[rid]] if rid in model.file_of else []
    for value in values:
        place = _site(rule, value['target']) if value.get('target') else None
        files.extend(value['files'] if old else ())
        messages = list(value['anchor_before'] if old else value['red'])
        if not old:
            witnesses.extend(value.get('call_details', ()))
            if (failure := value.get('contract_failure')) is not None:
                messages = [message for message in messages
                            if not failure['message'].startswith(str(message).removeprefix(rid + ' '))]
                messages.append(failure['message'])
                witnesses.extend(failure['detail'])
        for message in messages or ['reported red']:
            what = said_text = str(message)
            counted = re.match(r'(?:\S+: )?(\d+ of \d+ (?:cells|rows) disagree); smallest (.+? -> rule .+?)(?: \((row L\d+)\))?$', what)
            if counted and place:       # the engine's count of one home: its smallest input first, as the code's red reads
                what = f'{counted[2]} at {place} ({counted[1]}' + (f', {counted[3]})' if counted[3] else ')')
            whats.append(what)
            said.append(said_text)
            places.extend(item for item in (where, place, *sites) if item)
            if place and place not in at:
                at.append(place)
    whats.sort(key=lambda text: not text.startswith(('self: ', 'row ', 'conflict ')))
    steps = [step.rstrip('; ') for step in rule_steps(rid, at or sites or [rid + ' binding'], where, said)]
    source = parse(rule.source)
    return finding('rule', f'rule:{rid}', f'rule {rid}', whats, steps[0] if steps else '', places=tuple(dict.fromkeys(places)),
                   files=files, detail=[*steps, *dict.fromkeys(witnesses), f'{rid} source: {source_text(source, model.cfg)}'],
                   fresh=not old)


def _cache_findings(cfg, model, data, *, touched_functions=frozenset()):
    """check's own findings from the intent results it ran or reused (`cache.read`), in the words of a pytest
    session, as (issues, lines): intent load errors, an unfinished verification or collection and a removed rule
    or row (red, D3, D4); each red intent rule (`_rule_finding`) or other declaration, and a rule whose only problem is
    its anchor's copies that took their different parameters at the task start (before); a cited source that
    already failed at the baseline (before); a failed test of pytest's scope (red); and each grey intent item, or a
    rule without results, not compared."""
    from dataclasses import replace
    from .anchors import declaration_sites
    from .deps import test_scope
    from .health import LINES_ONLY, Issue
    from .plugin import FLOW_STEP
    from .signals import BEFORE_STEP, ascii_text, finding, load_finding_name, load_step, not_compared
    own = _Own()
    summary, attempt = data['summary'], data.get('attempt') or {}
    for error in summary['errors']:
        place = f'{error["file"]}:{error["line"]}'
        what, step = load_step(error['msg'])
        own.red('input', load_finding_name(place, what), f'load {place}', what, step, places=(place,), files=(error['file'],))
    order = {item: number for number, item in enumerate(model.declared_items())}
    def values(rid):
        items = data['results'].get(rid, {}).get('items', {})
        return [dict(value, item=item) for item, value in sorted(items.items(), key=lambda pair: order.get(pair[0], len(order)))]
    def unverified(rid, label, reasons):
        if rid not in model.rules and rid not in model.flows:
            return not_compared(label, reasons)
        places, bindings = declaration_sites(model, rid, _declared_at(model, rid))
        return replace(not_compared(label, reasons, places=places, needs_review=True),
                       step='restore observability and rerun its tests', coverage_affected=bool(bindings & touched_functions))
    for value in values(None):              # an intent file that does not load: its `load` item
        for message in value.get('red') or ['reported red']:
            found = re.match(r'(.+?):(\d+): (.*)', str(message), re.S)
            place = f'{found[1]}:{found[2]}' if found else value['item'].partition('::')[0]
            what, step = load_step(found[3] if found else message)
            own.red('input', load_finding_name(place, what), f'load {place}', what, step, places=(place,),
                    files=(place.partition(':')[0],))
    collected = attempt and (attempt.get('sentinel') is not None or attempt.get('collected') or attempt.get('selected')
                             or attempt.get('deferred'))
    if collected and (attempt.get('missing') or attempt.get('sentinel') != 'ok'):
        own.red('input', 'collection:intent', 'collection', 'a declared intent item or the sentinel was not collected',
                'run python -m flowguard init and collect the complete intent path')
    for message in attempt.get('errors', []):
        own.red('input', f'verification:{message}', 'verification', *_step_of(message, 'correct the reported error and run check'))
    own.history(data.get('history', []))
    from .signals import web_rule_line
    transfers = []
    kinds = {'flow': 'flow'}
    for rid in summary['rules']:
        results = values(rid)
        if not results:
            own.lines.append(unverified(rid, rid, ['no results yet']))
        reds = [value for value in results if value.get('red') or value.get('verdict') == 'red' or value.get('contract_failure')]
        if reds and rid in model.rules:
            own.issues.append(_rule_finding(model, rid, reds))
        elif rid in model.rules and (olds := [value for value in results if value.get('anchor_before')]):
            own.issues.append(_rule_finding(model, rid, olds, old=True))     # before, as the copies' comments are
        others = {}
        for value in [] if rid in model.rules else reds:
            kind = kinds.get(value.get('kind'), 'rule')
            where = _declared_at(model, rid)
            entry = others.setdefault((kind, value.get('target') or ''), dict(whats=[], where=where, step=FLOW_STEP.format(id=rid)
                                      if kind == 'flow' else f'correct the code or {kind} {rid} at {where}'))
            entry['whats'] += [ascii_text(message) for message in value.get('red') or ['reported red']]
        for (kind, target), entry in others.items():
            own.issues.append(finding('flow' if kind == 'flow' else 'rule', f'{kind}:{rid}', f'{kind} {rid}', entry['whats'],
                                      entry['step'], function=target, places=(entry['where'],) if entry['where'] else ()))
        for value in results:
            if value.get('before'):         # a cited source that already failed at the baseline (`engine._judged`)
                where = _declared_at(model, rid) or value['item'].partition('::')[0]
                reasons = tuple(dict.fromkeys(ascii_text(reason) for reason in value['before']))
                subject = f'source {rid}'
                own.issues.append(Issue(f'source:{rid}', LINES_ONLY, subject, f'{subject}: {reasons[0]}', BEFORE_STEP,
                                        files=frozenset({where.partition(':')[0]}), family='source', subject=subject,
                                        parts=(('', where, reasons[0], BEFORE_STEP),), detail=reasons))
            if line := web_rule_line(model.rules.get(rid), value):
                transfers.append(line)
            elif value.get('verdict') == 'grey':
                own.lines.append(unverified(rid, value['item'].partition('::')[2],
                                            [str(reason) for reason in value.get('grey', ())] or ['unverified']))
    own.lines.extend(_agreement_steps(cfg, transfers))
    in_scope = test_scope(cfg)
    for test, value in data.get('tests', {}).items():
        file = test.partition('::')[0]
        if value.get('outcome') == 'failed' and in_scope(file):
            reason = value.get('reason') or value.get('phase')
            own.red('test', f'test:{test}', f'test {test}', f'{reason} (outside the project)' if value.get('kind') == 'env' else reason,
                    'rerun this test after correcting the cause', places=(file,), files=(file,))
    return own.issues, own.lines


def _judged_names(model, data):
    """The finding names of the declarations every intent result of which check ran or reused judged (none
    unverified), as a pytest session names them (`plugin.Observations._judged_names`): `rule:ID` (`flow:ID`, ...),
    and `source:ID` when every result passed, which none does whose source fails. A known entry naming one of them
    that is no longer found is `known fixed?`."""
    from .plugin import ITEM_KINDS
    judged = set()
    for rid, group in data['results'].items():
        results = list(group.get('items', {}).values())
        if rid is None or not results or any(value.get('verdict') == 'grey' for value in results):
            continue
        judged.add(f'rule:{rid}' if rid in model.rules else f'{ITEM_KINDS.get(results[0].get("kind"), "rule")}:{rid}')
        if all(value.get('verdict') == 'ok' for value in results):
            judged.add(f'source:{rid}')
    return judged


@timed_step('same-name copies')
def _same_name_findings(cfg, index, compared, touched, baseline, old, *, memos=None, updates=None, recorded=None,
                        interrupted_checks=()):
    """D24 and design 4.5: the same-name copies check's pytest batch did not compare (`compared`: the names it did).
    Where their current code differs (`differences._compare_pairs`), the copies are compared as a pytest session
    compares them (`plugin.compare_copies`): sealed, now and at `baseline`, on the inputs where they differ. A pair
    that differs where it agreed at the baseline (or a copy the baseline lacks; without a baseline every copy) is red,
    one that already differed there is old: `before` or `known` where this change touches a copy's file (the member
    is touched then, as in a pytest session), else no line. Copies of another signature are red where they are this
    change's (copies that take different parameters in the words `signals.copies_parameters` gives them in a pytest
    session, old where their name is in `old`, the static findings' `old_parameters`: the copies took these parameters
    at the task start, `signals.parameters_finding`; a group whose flowguard comments already show what they declare
    differently, `anchors._index`, has the comments' finding alone), and what could not be compared is not compared.
    (issues, lines, ran, touched functions, combined native finding identities, unclassified disagreements):
    `ran` names the groups whose every pair was compared on every input made for it and agreed (`same:NAME`), whose
    known entry is then `known fixed?`, as in pytest. A full check can combine sealed answers with its batches
    before the shared formatter chooses one set of witnesses."""
    from dataclasses import replace
    from ..map.common import git_renames
    from .differences import _compare_pairs, sealed_copy_group
    from .runtime import Runtime
    from .signals import copies_parameters, finding, not_compared, parameters_finding
    issues, lines, ran, members, combined, unjudged = [], [], set(), set(), set(), set()
    # the groups whose flowguard comments already show copies that take different parameters (`anchors._index`),
    # and those the comments show to declare other roles, units or types: their red is the comments' own
    named = {issue.name for issue in index.issues if issue.level == 'red' and issue.code == 'parameters'}
    declared = {issue.name for issue in index.issues if issue.level == 'red' and issue.code in ('parameters', 'identity')}
    # without a baseline the copies still run sealed now; nothing is read at a baseline
    runtime = Runtime(cfg.root, baseline) if baseline else Runtime(cfg.root, previous={})
    renamed = git_renames(cfg.root, baseline) if baseline else {}
    for name in sorted({anchor.name for anchor in index.entries if anchor.kind == 'sensor'} - compared):
        # A reference (`same NAME ref`) is the function its same-name copies are compared with.
        copies = sorted((anchor for anchor in index.named(name, 'sensor') if anchor.source_role == 'production'),
                        key=lambda anchor: not anchor.owner)
        if len(copies) < 2:
            continue
        places = tuple(f'{anchor.file}:{anchor.target_line}' for anchor in copies)
        result = _compare_pairs(cfg.root, [(copies[0], other) for other in copies[1:]], witnesses=True)
        files = {anchor.file for anchor in copies}
        new = bool(files & touched) or baseline is None
        differ = result['witnesses']
        if differ:
            found = sealed_copy_group(copies, differ, runtime, renamed, said=name in named, took=name in old,
                                      memos=memos, updates=updates)
            if found.issue is not None:
                same = [(native, evidence) for native, evidence in (recorded or {}).get(name, ())
                        if found.evidence.same_group(evidence)]
                group = (found.issue,)
                if recorded is not None:
                    keys = sorted(part[0] for part in found.issue.parts)
                    # A repeated pair has both a new and an old witness. One Issue cannot express both ages
                    # of the same key, even if the two passes found the very same examples.
                    mixed = len(keys) != len(set(keys))
                    if not mixed and any(native.fresh == found.issue.fresh and
                                         sorted(part[0] for part in native.parts) == keys for native, _ in same):
                        group = ()   # keep the project's own example
                    elif mixed or same:
                        group = found.evidence.findings(name, additional=[evidence for _, evidence in same])
                        combined.update(id(native) for native, _ in same)
                issues.extend(group)
                for issue in group:
                    if issue.files & touched:
                        members.update(part[0] for part in issue.parts)
            grey = [reason.removeprefix(name + ': ') for reason in found.grey]
            if found.issue is None and not grey:
                grey = ['its copies differ on their current code, not in the closed environment']
            if grey:
                if recorded is not None and found.unclassified:
                    unjudged.add(f'same:{name}')
                lines.append(replace(not_compared(name, grey, places=places, needs_review=True), text=f'same {name}',
                                     step='run the agreement tests or review these copies'))
        # what kept a pair from being compared; a pair shown to differ was compared
        differing = {reason for item in result['items'] if item['changes'] for reason in item['reasons']}
        reasons = [reason.removeprefix(name + ': ') for reason in result['reasons'] if reason not in differing]
        if result['status'] == 'red' and not result['changes']:
            if name in declared:
                pass        # the comments' red names what the copies declare differently (`_index_findings`)
            elif len({tuple(p.name for p in anchor.parameters) for anchor in copies}) > 1:
                # copies that take different parameters, in the words of a pytest session (`compare_copies`): old
                # where the copies took these parameters at the task start, as the comments' finding of them is
                text, step = copies_parameters([(f'{anchor.file}:{anchor.qual}', '(' + ', '.join(p.source for p in anchor.parameters) + ')')
                                                for anchor in copies])
                issues.append(parameters_finding(name, text, step, tuple(f'{anchor.file}:{anchor.qual}' for anchor in copies),
                                                 old=name in old))
            elif new:   # copies whose declared inputs or outputs no longer match: nothing compares them
                issues.append(finding('same', f'same:{name}', f'same {name}', reasons, 'declare the same inputs and outputs on every copy',
                                      function='signature', places=tuple(f'{anchor.file}:{anchor.qual}' for anchor in copies),
                                      files=files))
        elif reasons:
            # An interrupted run already names the test failure. Retain that display when native tests compared
            # this group and source sampling answered every selected input for every pair without a difference.
            sampled = (not result['changes'] and result['selected'] == len(copies) - 1
                       and all(item['total'] and item['checked'] == item['total'] for item in result['items']))
            if name not in interrupted_checks or not sampled:
                lines.append(replace(not_compared(name, reasons, places=places, needs_review=True), text=f'same {name}',
                                     step='run the agreement tests or review these copies'))
        if (not result['changes'] and result['selected'] == len(copies) - 1 and result['total']
                and result['checked'] == result['total'] and not result['unknown']):
            # every pair compared on every input made for it, and they agree (as a pytest session's sealed
            # comparison): a known entry naming their disagreement may be fixed, also where the inputs, not a
            # proof, leave a not compared line
            ran.add(f'same:{name}')
    return issues, lines, ran, members, combined, unjudged


def _uncovered_alone(issues, deliveries, index):
    """`issues` without the members of a `changed-alone:NAME` finding that a `same:NAME` finding of the run already
    covers (D30: one red per agreement member): a changed copy registered under NAME whose copies the same-name
    comparison found to disagree. A changed function NAME does not register stays, and so does the finding where no
    same-name finding of its name was made."""
    from dataclasses import replace
    covered = {issue.name.partition(':')[2] for part in deliveries for issue in part['issues'] if issue.family == 'same'}
    kept = []
    for issue in issues:
        name = issue.name.partition(':')[2]
        if issue.family == 'changed-alone' and name in covered:
            copies = {anchor.target for anchor in index.named(name, 'sensor')}
            parts = tuple(part for part in issue.parts if part[0] not in copies)
            if not parts:
                continue
            issue = replace(issue, parts=parts, fresh=issue.fresh & {part[0] for part in parts})
        kept.append(issue)
    return kept


@timed_step('check findings and report')
def check(cfg, *, everything=False, base=None):
    """Run the one ordinary pytest route; source validation executes no code. The 4.3 block at the end: the findings
    of its pytest batch (`plugin.collect_signals().deliveries`), its own (the intent results, the comments, the
    same-name copies) and the static ones with copy discovery (`_owner_findings`), through one
    `signals.collect`, one line per (kind, name, function); `everything` (`--all`) lists every old finding and has no
    budget. The first line counts FlowGuard's own seconds: its batch's
    and check's own work besides pytest; the lines are kept for `show --last` with that first line, and a place is
    named by the shortest end of its path that no other file of the repository has. Exit 1 for a red line only.
    Without `base` the first check of a task records HEAD as its baseline when none is recorded; a recorded one
    stays, as in pytest (`cache.task_start`)."""
    with timed_step('check setup'):
        started, timing = time.time(), time.perf_counter()
        from . import signals
        from .differences import _source_index
        from .plugin import collect_signals
        if base is not None and (problem := cache.base_problem(cfg, base)):
            raise MapError(problem)
        start = cache.task_start(cfg, record=True) if base is None else (base, 'base', None)
        own = _Own()
    with timed_step('check preparation and test results'), collect_signals(everything=everything) as reports:
        _check(cfg, everything=everything, base=base, reports=reports, own=own)
    with ExitStack() as maps:       # the map is read only for a removed 4.2 spelling (`_source_index`)
        index = _source_index(cfg.root, lambda: maps.enter_context(closing(build(cfg.root, roots=cfg.roots))))
    legacy = next((part['production_legacy'] for part in reports if 'production_legacy' in part), None)
    found = _owner_findings(cfg, everything=everything, base=base,
                            static=reports.static.get((cfg.root, base, everything)), production_legacy=legacy,
                            direct=own if not reports.pytest_batches else None)
    found.phase_seconds = Counter(found.phase_seconds)
    found.phase_seconds.update(own.ledger_phase_seconds)
    found.phase_seconds.update(reports.ledger_phase_seconds)
    deliveries = list(reports.deliveries)
    touched = set(found.touched_files).union(*(part['touched_files'] for part in deliveries))
    if own.cached_intent is not None:
        model, data = own.cached_intent
        members = set(found.touched_functions).union(*(part['touched_functions'] for part in deliveries))
        issues, lines = _cache_findings(cfg, model, data, touched_functions=members)
        own.issues += issues + (_owner_rules_unverified(cfg, data, model) if everything else [])
        own.lines += lines
        own.ran |= _judged_names(model, data)
    from .owners import baseline as owner_baseline
    issues, lines = _index_findings(index, old=found.old_parameters, found=found)
    own.issues += issues
    own.lines += lines
    # A test batch can compare a group on only some inputs. Full checks still try its source witnesses.
    compared = set()
    if not everything:
        compared = {item['name'] for part in reports for item in part['items'] if item.get('file')}
        compared |= {name for part in reports for name in part.get('checked_copies', ())}
        compared |= {issue.name.partition(':')[2] for part in deliveries for issue in part['issues'] if issue.family == 'same'}
        compared |= {name.partition(':')[2] for part in deliveries for name in part['ran'] if name.startswith('same:')}
    interrupted = everything and any('ended early' in batch.selection or batch.outcome['exit'] in (2, 3)
                                     for batch in reports.pytest_batches)
    interrupted_checks = {name.partition(':')[2] for part in deliveries for name in part['ran']
                          if name.startswith('same:')} if interrupted else ()
    copy_updates = {}
    same_issues, lines, ran, members, combined, unjudged = _same_name_findings(
        cfg, index, compared, touched, owner_baseline(cfg, base), found.old_parameters,
        memos=cache.sealed_copy_results(cfg), updates=copy_updates, recorded=reports.copy_evidence if everything else None,
        interrupted_checks=interrupted_checks)
    if combined or unjudged:
        # A batch's passing inputs cannot settle a known question the full check found unresolved.
        deliveries = [dict(part, issues=[issue for issue in part['issues'] if id(issue) not in combined],
                           ran=part['ran'] - unjudged) for part in deliveries]
    own.issues += same_issues
    own.lines += lines
    own.ran |= ran
    own.touched |= members
    found.issues = _uncovered_alone(found.issues, [*deliveries, own.delivery()], index)
    lines, ignored = signals.collect([*deliveries, own.delivery()], found, everything=everything)
    internal_errors = [error for batch in reports.pytest_batches
                       if (error := batch.outcome.get('internal_error')) and error['origin'] == 'pytest']
    if own.code and not any(line.kind == 'red' for line in lines):
        # pytest failed where no finding says why (an internal or usage error, an interruption): never a quiet pass.
        trace = {'INTERNALERROR> ' + row for error in internal_errors for row in error['detail']}
        own.red('test', 'test:pytest', 'pytest', f'exit {own.code}', f'read {own.output} and correct the reported error',
                detail=[row for row in own.tail if row not in trace])
        lines, ignored = signals.collect([*deliveries, own.delivery()], found, everything=everything)
    coverage_started = time.perf_counter()
    checked = reports.agreement_results | {name for name in own.ran if name.startswith('same:')}
    # A comparison's finding can be printed under a known entry's name.
    checked.update(issue.name for issue in same_issues if issue.family == 'same')
    if own.cached_intent is not None:
        model, data = own.cached_intent
        checked.update(_cached_agreement_results(model, data, found.unchecked))
        if any(not line.function for line in found.unchecked):
            checks = {item: result for group in data['results'].values() for item, result in group.get('items', {}).items()}
            checked.update(signals.checked_declarations(model, own.ran, checks))
    lines.extend(_agreement_steps(cfg, signals.unchecked_agreements(found.unchecked, lines, checked=checked)))
    coverage_seconds = found.coverage_seconds + reports.agreement_seconds + time.perf_counter() - coverage_started
    batch = next((part for part in reports if part.get('baseline')), None)
    baseline, kind, ahead = (batch['baseline'], batch['baseline_kind'], batch['baseline_ahead']) if batch else start
    files = git_files(cfg.root)         # the repository's files, which no shortened path of the block may name
    seconds = time.perf_counter() - timing - own.seconds + sum(part['seconds'] for part in reports)
    note, tests_line = signals.pytest_test_report(reports.pytest_batches, check=True)
    # An explicit --base is named as it was given (`since --base release/task-start`), as check --static names it,
    # also where the pytest batch resolved it to its commit.
    heading = signals.title(lines, baseline=baseline if base is None else base, kind=kind, ahead=ahead, option='--base',
                           seconds=seconds, note=note, baseline_context=cache.baseline_context(cfg, kind, ahead),
                           everything=everything)
    function_tests = {}
    for part in reports:
        for target, tests in part.get('function_tests', {}).items():
            function_tests.setdefault(target, set()).update(tests)
    cache.keep_last(cfg, signals.last_run(lines, ignored, scope=cache.REPO, run='check', stamp=started, baseline=baseline,
                                          kind=kind, title=heading, seconds=seconds, tests_line=tests_line,
                                          pytest_internal_errors=internal_errors,
                                          untested_edits=signals.untested_edits(reports.edit_batches),
                                          compared=tuple(dict.fromkeys(reports.copy_comparisons)),
                                          timing=_agreement_timing(coverage_seconds, seconds, 'check', found,
                                                                   reports.changed_points),
                                          function_tests={target: sorted(tests) for target, tests in function_tests.items()}),
                    sealed_copies=copy_updates)
    status = int(any(line.kind == 'red' for line in lines))
    _show_signals(signals.render_block(lines, title=heading, everything=everything, files=files, tests_line=tests_line),
                  status)
    return status


def _cached_agreement_results(model, data, candidates):
    """A matching per-home result from the intent collection already accepted for this check."""
    from .loader import item_names
    from .signals import verified_rule_home

    for line in candidates:
        family, _, identifier = line.name.partition(':')
        if family != 'rule' or not line.function or identifier not in model.file_of:
            continue
        group = data['results'].get(identifier, {}).get('items', {})
        names = item_names(identifier, [line.function])[1:]
        if any(verified_rule_home(group.get(f'{model.file_of[identifier]}::{name}', {}))
               for name in names):
            yield line.name, line.function


def _agreement_timing(coverage, total, other, found, changed):
    """A check's agreement coverage, the phases its findings measured apart (`found.phase_seconds`) and its other own
    time, and the size of what it observed: the changed agreement functions of its pytest batches
    (`plugin.SignalReports.changed_points`, function -> file); a static check observes none (`changed` is empty)."""
    from . import anchors, signals

    measured = {anchors.COVERAGE_PHASE: coverage, **found.phase_seconds}
    measured[other] = max(0.0, total - sum(measured.values()))
    return signals.run_timing(measured, jobs={},
                              changed=len(changed), files=len(set(changed.values())), observations={})


def _agreement_steps(cfg, candidates):
    """Describe the check available in the candidate's own project or npm package."""
    import configparser
    from dataclasses import replace
    from functools import lru_cache
    from ..structure.readers.registry import ECMA, language_for
    from . import signals

    @lru_cache(maxsize=None)
    def configured(folder, language):
        try:
            if language == 'python':
                return _plugin_loaded(cfg, require_wiring=True), ()
            if language in ECMA:
                from .vitest import adapter_registered
                return adapter_registered(folder), ()
        except (ImportError, OSError, ValueError, configparser.Error) as error:
            return False, (f'adapter setup could not be read: {type(error).__name__}: {error}',)
        return False, ()

    for line in candidates:
        # Source-map and Git paths are repository relative, including for nested npm packages.
        relative = signals._path_of(line.places[0])
        path = cfg.root / relative
        language = language_for(relative)
        folder = path.parent
        if language == 'python':
            folder = cfg.root
        elif language in ECMA:
            while folder != cfg.root and not (folder / 'package.json').is_file():
                folder = folder.parent
        wired, details = configured(folder, language)
        if line.step == signals.VITEST_STEP:
            step = signals.VITEST_STEP if wired else 'check it by hand'
        else:
            step = (signals.AGREEMENT_PLUGIN_STEP if wired else
                    'check the other copies by hand' if line.name.startswith('same:') else
                    'check this flow by hand' if line.name.startswith('flow:') else 'check this rule by hand')
        yield replace(line, step=step, detail=(*line.detail, *details))


def _show_signals(text, status):
    """The block on the console, as at the end of an ordinary test run."""
    if text:
        try:
            from .differences import display
            display(text)
        except ClosedOutputPipe:
            raise           # A closed consumer is quiet at the command entry, not an unavailable output.
        except (OSError, ValueError) as error:
            try:
                print(f'FlowGuard output unavailable: {type(error).__name__}: {error}; verification status {status}',
                      file=sys.stderr)
            except (OSError, ValueError):
                pass


def _saved_untouched_refusals(cfg, graph, index, baseline, touched):
    """Recent Python runtime refusals for the same baseline and unchanged source sites.

    A standalone static review displays the observations with their provenance. Its receipt keeps only this
    run's own static findings.
    """
    from . import signals
    if not baseline or baseline == ':':      # the index is not an immutable baseline
        return []
    revision = graph._baseline_revision(baseline)
    runs = (run for run in cache.read_runs(cfg) if run['run'] in ('pytest', 'check') and run['stamp'] is not None
            and run['baseline'] == revision)
    anchors = {(anchor.target, f'{anchor.name} ({anchor.file}:{anchor.target_line})') for anchor in index.entries
               if anchor.kind in ('sensor', 'event') and anchor.file.endswith('.py') and anchor.target not in touched}
    kept = {}
    for run in sorted(runs, key=lambda run: run['stamp'], reverse=True):
        for line in run['lines']:
            target = line['function']
            if line['kind'] != 'not compared' or (target, line['text']) not in anchors or target in kept:
                continue
            if signals.UNTOUCHED_COMPARISON in line['detail']:
                reasons = '; '.join(signals.not_compared_details(line['detail'])[2])
                text = f'{line["text"]} ({reasons}; saved by {run["run"]} at {_when(run["stamp"])})'
                kept[target] = signals.Line(**dict(line, text=text, detail=()))
    return list(kept.values())


@timed_step('static checks and report')
def static_check(cfg, *, everything=False, base=None):
    """`check --static`: the map checks alone, without pytest: the fallback ledger, owner writes and pairs,
    values outside declared sets, new spellings, unchanged copies, deletes that leave children, missing columns,
    the catalog and touched structure problems (`owners.static_findings`), with the flowguard comments, as the 4.3
    block (`signals.collect`, `render_block`). Only what this change adds is red. A standalone review with `--all`
    groups the current inventory, saves its complete evidence and also shows relevant saved runtime
    refusals marked untouched. The first line always prints, with the whole command's seconds. This run's own
    lines are kept for `show --last`, and a place is named by the
    shortest end of its path that no other file of the repository has. With FLOWGUARD_LINES set (the static test
    inside a vitest run, `NPM_CHECK`) the payload `show --last` keeps (`signals.last_run`) and the parts of its first
    line (`title_parts`, the keywords of `signals.title`) go to that JSON file for the vitest report's block, nothing
    to stdout, and nothing to `show --last`: the vitest report keeps them in its package's slot, and a vitest run killed
    before it reports leaves the slot's earlier run, never these lines as a finished `check --static` (5.0 did). Exit
    1 for a red line only. Without `base` the first run of a task records HEAD as its baseline when none is recorded; a
    recorded one stays, as in pytest (`cache.task_start`); the title names it as pytest does."""
    started, timing = time.time(), time.perf_counter()
    from dataclasses import replace
    from . import anchors, health, ledger as fallbacks, owners, signals, sources
    if base is not None and (problem := cache.base_problem(cfg, base)):
        raise MapError(problem)
    with cache.baseline_metadata_timing() as baseline_metadata, ExitStack() as stack:
        start = cache.task_start(cfg, record=True) if base is None else (base, 'base', None)
        baseline_context = cache.baseline_context(cfg, start[1], start[2])
        source_bytes = cache.retired_declaration_paths(cfg)
        graph = stack.enter_context(closing(build(cfg.root, roots=cfg.roots, _source_bytes=source_bytes)))
        index = anchors.collect(graph)
        found = owners.static_findings(cfg, graph, index, base, everything=everything, coverage=True)
        baseline = owners.baseline(cfg, base)
        result = fallbacks.evaluate(cfg, graph, baseline=baseline, memo=not everything, inventory=everything) if fallbacks.path(cfg).is_file() \
            else fallbacks.absent(cfg, baseline)
        found.phase_seconds = Counter(found.phase_seconds)
        found.phase_seconds.update(result.phase_seconds)
        found.phase_seconds.update(baseline_metadata)
        comments, unparsed = _index_findings(index, old=found.old_parameters)
        ledger_reds, ran = _ledger_findings(result)
        legacy = [_legacy_item_line(item) for item in result.legacy_inventory] if everything else []
        from .history import row_changes
        retired_declarations = cache.retired_declaration_inputs(cfg, source_bytes)
        found.lines.extend(row_changes(cfg, baseline, found.touched_files))
        lines, ignored = signals.collect([signals.delivery([*comments, *ledger_reds, *retired_declarations],
                                                           [*unparsed, *legacy, *fallbacks.extra_lines(result)], ran=ran)],
                                         found, everything=everything)
        standing = signals.standing_backlog(found.summary['backlog'], result.production_legacy,
                                           expired=found.summary.get('backlog_expired', ()))
        if standing is not None:
            lines.append(standing)
        target = os.environ.get('FLOWGUARD_LINES')       # the static test inside a vitest run (NPM_CHECK)
        coverage_started = time.perf_counter()
        unchecked = signals.unchecked_agreements(found.unchecked, lines, checked=found.ran)
        lines.extend(unchecked if target else _agreement_steps(cfg, unchecked))
        coverage_seconds = found.coverage_seconds + time.perf_counter() - coverage_started
        files = frozenset() if target else git_files(cfg.root)      # the vitest report prints these lines
        saved = _saved_untouched_refusals(cfg, graph, index, baseline, found.touched_functions) if everything and not target else []
        if everything and not target:
            for place, problem in _calibration_inputs(graph, index.entries):
                lines.append(signals.not_compared(f'calibration input at {place}: {problem}', [problem],
                                                  finding=f'calibration-input:{place}', places=(place,)))
            from .history import known_pins
            catalog = sources.catalog(cfg)
            for identifier, pin in known_pins(cfg, graph, catalog.known.values()).items():
                if pin.state != 'fresh':
                    lines.append(signals.Line('known', f'known-pin:{identifier}', '', f'known.{identifier}: {pin.text}',
                                              places=catalog.known[identifier].sites, detail=pin.detail))
            inventory = health.inventory_items(graph, found, catalog.known.values(), reviewable=bool(baseline) and base is None)
            reviewable_copies = {item.name for item in inventory if item.category == 'copies' and item.can_review}
            if reviewable_copies:
                lines = [replace(line, step=health.copies_review_step(line.name, line.step))
                         if line.kind == 'before' and line.name in reviewable_copies else line for line in lines]
            active = {entry.finding: entry for entry in catalog.known.values() if entry.act == 'reviewed'}
            for item in inventory:
                if item.state == 'reviewed':
                    entry = active[item.name]
                    lines.append(signals.Line('known', item.name, '', f'{item.name}: reviewed', places=entry.sites,
                                              detail=(entry.why, entry.evidence, f'reviewed at {entry.reviewed_at}')))
            inventory.extend(signals.HealthItem(item.name, 'legacy-' + item.ending, item.locations or (fallbacks.LEDGER,),
                                                state='reviewed' if item.reviewed else 'open')
                             for item in result.legacy_inventory)
        seconds = time.perf_counter() - timing
        parts = dict(baseline=start[0], kind=start[1], ahead=start[2], option='--base')
        heading = signals.title(lines, **parts, seconds=seconds, baseline_context=baseline_context, everything=everything)
        scope = cache.REPO if target else cache.STATIC
        payload = signals.last_run(lines, ignored, scope=scope, run='check --static', stamp=started, baseline=start[0],
                                   kind=start[1], title=heading, seconds=seconds, include_families=bool(target),
                                   timing=_agreement_timing(coverage_seconds, seconds, 'static', found, {}))
        with graph.con:
            cache.save_structure(graph.con, found.summary)
        if not target:          # inside vitest the vitest report keeps the run, these lines among its own
            cache.keep_last(cfg, payload)
    status = int(any(line.kind == 'red' for line in lines))
    if target:
        # the vitest report reads this file (`vitest.static_lines`): the payload show --last reads, and the parts of
        # its first line (`signals.title`)
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        from ..map.common import atomic_write_text
        atomic_write_text(target, json.dumps(dict(payload, title_parts=parts), ensure_ascii=False, sort_keys=True))
    else:
        if saved:
            lines = [*lines, *saved]
            heading = signals.title(lines, **parts, seconds=seconds, baseline_context=baseline_context, everything=everything)
        rendered = (signals.render_health_block(lines, title=heading, files=files, inventory=inventory) if everything else
                    signals.render_block(lines, title=heading, files=files))
        _show_signals(rendered, status)
    return status


@timed_step('check map and legacy summary')
def _owner_findings(cfg, *, everything=False, base=None, static=None, production_legacy=None, direct=None):
    """Owners, copies and static findings of this change; copy discovery runs only here, in check. `everything`
    (`--all`) adds the before lines of the ledger's open legacy handlers (`_legacy_lines`). Without a baseline
    (outside Git, before the first commit, a recorded start this repository lacks) nothing is new and the old ledger
    is check --all's, but an invalid or unresolvable entry of rules.toml or known.toml is red all the same (D4), as
    in pytest and check --static: these are the only findings then."""
    from . import anchors, ledger, owners, signals, sources
    revision = owners.baseline(cfg, base)
    if not revision and not everything:
        found = owners.Findings()
        if direct is not None:
            direct.ledger(_ledger_result(cfg, revision))
            production_legacy = direct.production_legacy
        if sources.catalog_files(cfg):
            with closing(build(cfg.root, roots=cfg.roots)) as graph:
                found.issues = sources.input_findings(cfg, lambda: graph)
        if production_legacy is None:
            production_legacy = ledger.unreviewed_production(cfg)
        standing = signals.standing_backlog((), production_legacy)
        if standing is not None:
            found.lines.append(standing)
        return found
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        index = anchors.collect(graph)
        found = owners.check_findings(cfg, graph, index, base, everything=everything, static=static, coverage=True)
        if direct is not None:
            # No batch judged the ledger. A code or policy edit can break it with the ledger file unchanged.
            direct.ledger(ledger.evaluate(cfg, graph, baseline=revision))
            production_legacy = direct.production_legacy
        if everything:
            found.lines.extend(_legacy_lines(ledger.open_legacy(cfg, graph, structured=True)))
        if production_legacy is None:
            production_legacy = ledger.unreviewed_production(cfg, graph)
        standing = signals.standing_backlog(found.summary['backlog'], production_legacy,
                                           expired=found.summary.get('backlog_expired', ()))
        if standing is not None:
            found.lines.append(standing)
        with graph.con:
            cache.save_structure(graph.con, found.summary)
        return found


@timed_step('test selection')
def _check_selection(cfg: Config, model: object, data: dict, everything: bool, sentinel: Path, base: str | None = None,
                     *, analysis=None):
    from flowguard.map.common import git_run
    from . import deps
    analysis = {} if analysis is None else analysis
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        # The commit pytest compares with (its Runtime resolves --flowguard-base the same way), else the task
        # baseline: a source judged against another commit (`baseline:<commit>` of deps.record) is judged again.
        commit = None if base is None else git_run(cfg.root, 'rev-parse', '--verify', base + '^{commit}').stdout.decode().strip()
        now = deps.Now(cfg, graph, baseline=commit)
        selected = set(model.rules) if everything else set(deps.affected(data, model, now))
        flows = {identifier for identifier in model.flows
                 if everything or not deps.reusable(data, identifier, now)}
        selected.update(identifier for identifier, rule in model.rules.items() if not {
            model.file_of[identifier] + '::' + name for name in model.items_of(rule)
        } <= data['results'].get(identifier, {}).get('items', {}).keys())
        with timed_step('test dependencies'):
            records = deps.test_dependencies(cfg, graph, now, analysis=analysis, previous_syntax=data.get('test_syntax'))
        test_scope = deps.test_scope(cfg)
        def ordinary_file(file):
            path = (cfg.root / file).resolve()
            return test_scope(file) and not path.is_relative_to(cfg.intent) and path != sentinel
        candidates = [file for file in records if ordinary_file(file)]
        opaque = [file for file in candidates if '<unresolved>' in records[file]]
        # An opaque test may change shared inputs for another test or rule.
        if opaque:
            ordinary = set(candidates)
            selected.update(model.rules)
            flows.update(model.flows)
            if not everything:
                implicated = set().union(*(analysis['unresolved'][file] for file in opaque))
                analysis['opaque'] = {file: sorted(set(analysis['contributions'][file][2])) for file in sorted(implicated)}
        else:
            ordinary = set()
            if candidates:
                inputs = deps.test_input_snapshot(analysis)
                previous = data.get('test_inputs') if inputs is not None else None
                changed = deps.changed_tests(previous, inputs) if inputs is not None else set(candidates)
                old_signatures = previous['signatures'] if previous else {}
                signatures, readings_by_file = {}, {}
                for nodeid, reading in data['tests'].items():
                    readings_by_file.setdefault(nodeid.partition('::')[0], {})[nodeid] = reading
                for file in candidates:
                    prior = old_signatures.get(file) if file not in changed else None
                    signatures[file] = prior if prior is not None else cache.test_signature(records[file])
                    readings = readings_by_file.get(file, {})
                    full = data['test_collection'].get(file, {})
                    if (everything or signatures[file] != data['test_deps'].get(file)
                            or not full or not full['tests'] or not set(full['tests']) <= readings.keys()
                            or any(reading['outcome'] != 'passed' for reading in readings.values())):
                        ordinary.add(file)
                if inputs is not None:
                    inputs['signatures'] = signatures
                    analysis['inputs'] = inputs
        # A `fields` anchor's rule is checked on the calls its tests reach: rerun the tests that reached
        # it last time, every test while that is unknown.
        for identifier in selected:
            if any(getattr(home, 'anchor', None) and home.anchor.fields for home in model.rules[identifier].homes):
                reached = {test.partition('::')[0] for value in data['results'].get(identifier, {}).get('items', {}).values()
                           for test in value.get('tests', ())}
                ordinary.update(file for file in candidates if file in reached or not reached)
    return selected, flows, ordinary, records


# flowguard: event CHECK_PYTEST(command: list, root: Path, output: Path, stream: bool)
def _run_check_pytest(command: list, root: Path, output: Path, stream: bool):
    """One top-level pytest Session, with the real output retained verbatim."""
    from contextlib import redirect_stdout, redirect_stderr
    from types import SimpleNamespace
    from .config import _INSERTED_PATHS
    from .plugin import _CURRENT
    import pytest
    if _CURRENT is not None and not _CURRENT.closed:
        raise MapError('check needs the top-level test session; it cannot start a nested pytest session')
    output.parent.mkdir(parents=True, exist_ok=True)
    captured = io.StringIO()
    previous_directory = Path.cwd()
    previous_paths, paths = sys.path, list(sys.path)
    owned = set(_INSERTED_PATHS)
    stdout, stderr = sys.stdout, sys.stderr
    class Output:
        def __init__(self, live, saved):
            self.live, self.saved = live, saved
            self.encoding = getattr(live, 'encoding', None) or 'utf-8'
        def write(self, text):
            captured.write(text)
            self.saved.write(text)
            if stream:
                self.live.write(text)
            return len(text)
        def flush(self):
            self.saved.flush()
            if stream:
                self.live.flush()
        def isatty(self):
            return False
    try:
        os.chdir(root)
        with output.open('w', encoding='utf-8', newline='') as saved:
            with redirect_stdout(Output(stdout, saved)), redirect_stderr(Output(stderr, saved)):
                status = int(pytest.main(command))
        return SimpleNamespace(returncode=status, stdout=captured.getvalue(), stderr='')
    finally:
        os.chdir(previous_directory)
        sys.path = previous_paths
        previous_paths[:] = paths
        _INSERTED_PATHS.clear()
        _INSERTED_PATHS.update(owned)


def _check(cfg, *, everything=False, base=None, reports=None, own=None):
    """The pytest part of `check`: select the affected rules and tests, run them in one pytest batch (its findings
    reach `reports`, `plugin.collect_signals`) and record the intent results it ran or reused for the final block.
    Add the history of the intent rules and an
    unfinished batch; `own.code` is the batch's pytest exit code."""
    import ast
    from . import history
    from .loader import load
    stream_all = everything
    model = load(cfg)
    historical, changes = history.check(cfg, base)
    own.lines.extend(changes)
    data = cache.read(cfg, test_inputs=True)
    retry_incomplete = bool((data.get('attempt') or {}).get('errors'))
    if not model.declared_items() and not everything and not retry_incomplete:
        own.history(historical)
        return 0
    sentinel = cfg.root / 'tests/test_flowguard_intent.py'
    if model.declared_items() and not sentinel.is_file():
        own.red('input', 'sentinel:missing', 'sentinel', f'{cfg.rel(sentinel)} is missing', 'run python -m flowguard init',
                places=(cfg.rel(sentinel),))
        return 0
    command = ['-vv' if stream_all else '-q', '-p', 'flowguard.intent.plugin', '--flowguard-record-tests']
    if stream_all:
        command += ['-o', 'verbosity_test_cases=2', '--durations=10', '--flowguard-complete']
    if base is not None:
        command.append('--flowguard-base=' + base)
    initial_baseline = not data.get('collection') or retry_incomplete
    everything = everything or initial_baseline
    declared = set(model.declared_items())
    if stream_all:
        print('FlowGuard check --all: preparing source dependencies before pytest.', flush=True)
    analysis = {}
    previous_inputs, previous_syntax = data['test_inputs'], data['test_syntax']
    selected, flows, ordinary, test_records = _check_selection(cfg, model, data, everything, sentinel, base,
                                                              analysis=analysis)
    if opaque := analysis.get('opaque'):
        from .signals import Line, NOT_COMPARED_SCOPE, TEST_SELECTION_ALL
        first = next(iter(opaque))
        more = f' (+{len(opaque) - 1} more; show --last)' if len(opaque) > 1 else ''
        own.lines.append(Line('not compared', TEST_SELECTION_ALL,
                              text=f'test dependencies in {first}{more}',
                              step='selected all configured test files and intent checks',
                              places=(first,),
                              detail=(NOT_COMPARED_SCOPE, *(f'{file}: {reasons[0]}'
                                                           + (f' (+{len(reasons) - 1} more recorded reasons)' if len(reasons) > 1 else '')
                                                           for file, reasons in opaque.items()))))
    extras = flows
    attempt = data.get('attempt') or {}
    failed_collection = (attempt.get('sentinel') is not None or attempt.get('collected')) and (
        attempt.get('missing') or attempt.get('sentinel') != 'ok')
    run = everything or selected or extras or ordinary or model.errors or failed_collection or not data.get('collection')
    executed = set()
    process_code = 0
    if run:
        output = cfg.cache / 'check-output.txt'
        if stream_all:
            scope = ': running full pytest'
            print(f'FlowGuard check --all{scope}; live output: {output}', flush=True)
        batch = list(command)
        if not everything:
            targets = {cfg.rel(cfg.intent), cfg.rel(sentinel), *ordinary}
            batch += ['--flowguard-rules=' + ','.join(sorted(selected | extras)), *sorted(targets)]
            reports.ordinary_targets = {cfg.root / file for file in ordinary}
        started, timing = time.time(), time.perf_counter()
        batch_count = len(reports.pytest_batches)
        with timed_step('pytest batch and project tests'):
            process = _run_check_pytest(batch, cfg.root, output, stream_all)
        if len(reports.pytest_batches) == batch_count:
            from .signals import PytestBatch
            reports.pytest_batches.append(PytestBatch(dict(exit=process.returncode)))
        own.seconds += time.perf_counter() - timing
        process_code = own.code = process.returncode
        own.output = cfg.rel(output)
        actual = [line for line in (process.stdout + process.stderr).splitlines() if line.strip()]
        own.tail = [line for line in actual if line.startswith('FlowGuard:')] or actual[-5:]
        data = cache.read(cfg)
        executed.update(selected)
        if not model.declared_items():
            own.history(historical)
            return process_code
        if not data.get('attempt') or data['attempt'].get('stamp', 0) < started:
            own.red('test', 'test:pytest', 'pytest', 'did not finish', f'read {own.output} and correct the reported error')
            return process_code
        if data['attempt'].get('sentinel') == 'ok' and not data['attempt'].get('missing'):
            for group in data['results'].values():
                group['items'] = {item: value for item, value in group['items'].items() if item in declared}
        if process_code == 0:
            completed = {file: record for file, record in test_records.items()
                         if (data['test_collection'].get(file, {}).get('stamp', 0) >= started
                             and data['test_collection'][file]['tests']
                             and all(data['tests'].get(nodeid, {}).get('outcome') == 'passed'
                                     for nodeid in data['test_collection'][file]['tests']))}
            with cache.task_writer(cfg) as con:
                inputs, syntax = analysis.get('inputs'), analysis.get('syntax')
                cache.save_test_dependencies(con, completed, inputs=inputs if inputs != previous_inputs else None,
                                             syntax=syntax if syntax != previous_syntax else None)
    from .owners import baseline as owner_baseline
    revision = owner_baseline(cfg, base)
    if revision is not None and executed:
        old = cache.scan(cfg, history._texts(cfg, revision, cfg.rel(cfg.intent)))['rules']
        current = data['summary']['rules']
        # history.proven builds and reads the same map. Every proof is finished
        # before this function opens its write transaction, so it never waits on itself.
        proofs = {}
        for rid in sorted(executed):
            rule = model.rules[rid]
            parts = data['results'].get(rid, {}).get('items', {})
            if not parts or any(value.get('verdict') == 'red' for value in parts.values()):
                continue
            prior = [(row['fields'], row['expect']) for row in old.get(rid, {}).get('row_records', []) if not row['retired']]
            new_lines = {row['line'] for row in current[rid]['row_records']
                         if not row['retired'] and (row['fields'], row['expect']) not in prior}
            retained = {proof.get('signature') for value in parts.values() for proof in value.get('proven_rows', [])}
            for row in rule.live_rows:
                if row.line not in new_lines or history.current_row_signature(rule, row) in retained:
                    continue
                proof = history.proven(cfg, rule, row, revision)
                proofs.setdefault(rid, []).append(proof)
        with cache.task_writer(cfg) as con:
            for rid, found in proofs.items():
                cache.save_proven(con, model.rules[rid], found)
        data = cache.read(cfg)
    for group in data['results'].values():
        group['items'] = {item: value for item, value in group['items'].items() if item in declared}
    data['summary']['errors'].extend(error for error in model.errors if error not in data['summary']['errors'])
    data['history'] = historical
    own.cached_intent = model, data
    return process_code


def _owner_rules_unverified(cfg, data, model=None):
    """An unverified owner rule in check --all is red (D7). A web observation belongs to the project's Vitest run,
    not this Python check. A record that isn't text gets its source's own fact and step."""
    from .api import IntentError
    from .signals import ascii_text, finding, web_handoff_complete, web_rule_line
    from .sources import cited, parse, unreadable_reason
    issues = []
    for rid, item in data['summary']['rules'].items():
        result = data['results'].get(rid, {})
        colour = _rule_colour(item, result)
        if colour in ('red', 'superseded'):
            continue
        rule = model.rules.get(rid) if model is not None else None
        if rule and any(getattr(home, 'vitest_home', False) for home in rule.homes):
            if web_handoff_complete(model, rule, result.get('items', {})):
                continue
        elif colour != 'grey':
            continue
        try:
            source = cited(parse(item.get('source', '')), cfg)     # rule.<id>: the words its rules.toml entry cites
        except IntentError:
            continue        # The load check reports an unreadable source.
        if source.kind not in ('owner', 'request', 'picked'):
            continue
        reasons = [ascii_text(message) for value in result.get('items', {}).values()
                   if not web_rule_line(rule, value) for message in value.get('grey', ())]
        if unreadable := unreadable_reason(reasons):
            lead, _, step = unreadable.rpartition(' -> ')
        else:
            lead = reasons[0].partition(' -> ')[0] if reasons else 'no results yet'
            step = 'restore observability so the rule is checked again'
        # The line names no way to silence it (design 4.7): the grey reasons, with their own steps, are its detail.
        issues.append(finding('rule', f'unverified:{rid}', f'rule {rid}',
                              [("cites the owner's pick among the agent's options" if source.kind == 'picked' else
                                'cites original words from the owner') + f' ({source.rids[0]}), but is now grey (unverified): '
                               + lead], step, detail=reasons))
    return issues


def _has_flowguard_plugin_option(parts):
    return bool(_flowguard_plugin_positions(parts))


def _flowguard_plugin_positions(parts):
    plugin = 'flowguard.intent.plugin'
    standalone = {index for index, value in enumerate(parts) if value == '-p' + plugin}
    paired = {position for index, (option, value) in enumerate(zip(parts, parts[1:]))
              if option == '-p' and value == plugin for position in (index, index + 1)}
    return standalone | paired


def _without_required_plugin(options):
    if not isinstance(options, (str, list)):
        raise ValueError('pytest addopts must be text or a list of text options')
    parts = shlex.split(options) if isinstance(options, str) else options
    if any(not isinstance(part, str) for part in parts):
        raise ValueError('pytest addopts must be text or a list of text options')
    removed = _flowguard_plugin_positions(parts)
    if not removed:
        return options
    kept = [part for index, part in enumerate(parts) if index not in removed]
    return shlex.join(kept) if isinstance(options, str) else kept


def _pytest_toml_options(text, external=False):
    data = tomllib.loads(text.lstrip('\ufeff'))
    if external:
        return data.get('pytest', {})
    pytest_options = data.get('tool', {}).get('pytest', {})
    return pytest_options.get('ini_options', pytest_options)


def _strip_required_toml_plugin(text, external=False):
    """Remove only the required FlowGuard plugin option from pytest's TOML."""
    data = _pytest_toml_options(text, external)
    options = data.get('addopts', '')
    expected = _without_required_plugin(options)
    if expected == options:
        return text
    # A line looking like an assignment may be literal multiline text. Only
    # accept an edit that changes pytest's effective option.
    for setting in re.finditer(r"^[\ufeff \t]*(?:addopts|\"addopts\"|'addopts')[ \t]*=", text, re.M):
        start = setting.start() + text[setting.start():setting.end()].startswith('\ufeff')
        newline = text.find('\n', setting.end())
        finish = len(text) if newline == -1 else newline + 1
        while True:
            complete = False
            try:
                fragment = tomllib.loads(text[start:finish])
                complete = True
                if fragment != {'addopts': options}:
                    break
                ending = '\r\n' if text[start:finish].endswith('\r\n') else '\n' if text[finish - 1:finish] == '\n' else ''
                insertion = 'addopts = ' + json.dumps(expected, ensure_ascii=False) + ending
                candidate = text[:start] + insertion + text[finish:]
                parsed = _pytest_toml_options(candidate, external)
            except tomllib.TOMLDecodeError:
                if complete or finish == len(text):
                    break
                newline = text.find('\n', finish)
                finish = len(text) if newline == -1 else newline + 1
                continue
            if parsed == {**data, 'addopts': expected}:
                return candidate
            break
    raise ValueError('cannot update pytest addopts without changing other settings')


NPM_HEADER = INIT_MARK + ': FlowGuard\'s map checks inside `npm test`.'
NPM_CHECK = NPM_HEADER + '''
// It does one thing: run `python -m flowguard check --static` at the project root and fail when anything is red
// (exit 1) or FlowGuard cannot run. Its lines are FlowGuard's block: in a run of FlowGuard's test runner plugin
// (FLOWGUARD_VITEST_OBS set) they go to that run's static.json, which the plugin prints in its block after the
// summary; otherwise this test prints them. On red it fails with one line that points at the block.
// Python is found in this order:
//   1. the FLOWGUARD_PYTHON environment variable, when set (then only that one);
//   2. the interpreter that ran `flowguard init` on this machine, recorded in @RECORDED@ (git-ignored);
//   3. `python3`, `python` and, on Windows, `py -3` on PATH.
// The first that finds the FlowGuard project package runs the check. When none can, the check is unavailable:
// the test is skipped with that reason and the project's own tests run as they would without FlowGuard. With
// FLOWGUARD_PYTHON set, that interpreter must import flowguard, or the test fails and says what was tried.
@IMPORTS@
const ROOT = @ROOT@;
const RECORDED = path.join(ROOT, ...@RECORDED@.split('/'));
const PACKAGE_PROBE = @PACKAGE_PROBE@;

function interpreters() {
  if (process.env.FLOWGUARD_PYTHON) return [[process.env.FLOWGUARD_PYTHON]];
  const listed = fs.existsSync(RECORDED) ? [[fs.readFileSync(RECORDED, 'utf8').trim()]] : [];
  listed.push(['python3'], ['python']);
  if (process.platform === 'win32') listed.push(['py', '-3']);
  return listed;
}

function findPython() {
  const tried = [];
  for (const [command, ...prefix] of interpreters()) {
    const probe = spawnSync(command, [...prefix, '-c', PACKAGE_PROBE], {
      cwd: ROOT, encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
    });
    if (probe.status === 0) return { command, prefix, tried };
    const why = probe.error ? probe.error.message : ((probe.stderr || '').trim().split('\\n').pop() || 'exit ' + probe.status);
    tried.push([command, ...prefix].join(' ') + ': ' + why);
  }
  return { command: null, prefix: [], tried };
}

function stdoutReds(stdout) {
  const first = /^FlowGuard \\d+\\.\\d+ \\(.*\\): (\\d+) red[,;]/m.exec(stdout);
  return first ? Number(first[1]) : 0;
}

const PYTHON = findPython();
const ABSENT = PYTHON.command === null && !process.env.FLOWGUARD_PYTHON;
const DIFFERENT_PACKAGE = PYTHON.tried.find(reason => reason.includes('a different package named flowguard was found'));
const SKIP_REASON = DIFFERENT_PACKAGE || 'FlowGuard is not installed here: its map checks did not run';

(ABSENT ? test.skip : test)(ABSENT ? `FlowGuard check --static (${SKIP_REASON})`
  : 'FlowGuard check --static', () => {
  const python = PYTHON;
  if (python.command === null) {
    throw new Error('FlowGuard: no Python that can import flowguard was found; set FLOWGUARD_PYTHON to the interpreter '
      + 'FlowGuard is installed in. Tried:\\n' + python.tried.join('\\n'));
  }
  const observations = process.env.FLOWGUARD_VITEST_OBS;
  const lines = observations ? path.join(observations, 'static.json') : null;
  const env = { ...process.env, PYTHONIOENCODING: 'utf-8' };
  if (lines !== null) {
    env.FLOWGUARD_LINES = lines;
    fs.rmSync(lines, { force: true });        // never the lines of an earlier run
  }
  const run = spawnSync(python.command, [...python.prefix, '-m', 'flowguard', 'check', '--static'], {
    cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, env,
  });
  const stdout = (run.stdout || '').trimEnd();
  const output = ((run.stdout || '') + (run.stderr || '')).trimEnd();
  if (lines === null) {
    if (output) console.log(output);
  } else if ((run.stderr || '').trim()) {
    console.error((run.stderr || '').trimEnd());
  }
  if (run.error) throw run.error;
  if (run.status === 1) {
    const findings = lines !== null && fs.existsSync(lines)
      ? JSON.parse(fs.readFileSync(lines, 'utf8')).lines.filter((line) => line.kind === 'red') : [];
    if (findings.length > 0) {
      console.error('FlowGuard map checks finished (the run continues; the block at the end is the result):');
      for (const line of findings) console.error('red: ' + line.text + (line.step ? ' -> ' + line.step : ''));
    }
    const red = lines === null ? stdoutReds(stdout) : findings.length;
    if (red > 0) throw new Error('FlowGuard: ' + red + ' red, see the FlowGuard block at the end');
  }
  if (run.status !== 0) {
    throw new Error('FlowGuard check --static exit ' + run.status + (output ? ':\\n' + output : ''));
  }
}, 600000);
'''


# The scripts init reads as test suites, and the unit suite names it wires before any other (`test:unit`, `unit`).
_TEST_SCRIPT = re.compile(r'test(?:[:_-].+)?|unit')
_UNIT_SCRIPT = re.compile(r'(?:test[:_-])?unit')
# Suites that reach real databases and services: init leaves their scripts as they are. A script is one when a
# part of its name (split on : _ -) or a folder of a path it runs (split on /) is one of these words or starts
# with `integration`.
_OTHER_SUITES = {'int', 'it', 'e2e', 'db', 'database', 'smoke', 'acceptance', 'perf', 'performance', 'load', 'bench',
                 'benchmark'}
# Options of vitest and jest whose value is the next word (unless written `--option=value`); the others are flags.
_VALUED = {'-c', '--config', '-r', '--root', '--dir', '--project', '-t', '--testNamePattern', '--reporter', '--outputFile',
           '--environment', '--pool', '--shard', '--mode', '--exclude', '--testPathPattern', '--testPathPatterns',
           '--selectProjects', '--rootDir', '--roots', '--projects', '--ignoreProjects', '--workspace', '--changedSince',
           '--testMatch', '--testRegex', '--testPathIgnorePatterns'}
# Options that choose the files or tests a call runs from something init does not read (its own root or folder, a
# config, a project, test names, a shard, changed or related files): init cannot tell whether such a call runs a
# file at the package root, and a file named on it may still not run.
_ELSEWHERE = {'-r', '--root', '--dir', '--rootDir', '--roots', '-c', '--config', '--project', '--projects',
              '--selectProjects', '--ignoreProjects', '--workspace', '-t', '--testNamePattern', '--shard', '--changed',
              '-o', '--onlyChanged', '--changedSince', '--lastCommit', '--findRelatedTests', '-f', '--onlyFailures',
              '--testPathPattern', '--testPathPatterns', '--testMatch', '--testRegex'}
_WATCH = {'--watch', '--watchAll'}
# Options init knows to leave the files a call runs as they are: reporting, workers, timeouts, coverage, caching.
# A call with any other option is one init cannot read: it neither wires nor names it as running a file.
_SAFE = {'--run', '--passWithNoTests', '--silent', '--coverage', '--no-coverage', '--globals', '--isolate', '--no-isolate',
         '--no-file-parallelism', '--fileParallelism', '--ci', '--runInBand', '-i', '--verbose', '--colors', '--no-colors',
         '--color', '--no-color', '--json', '--detectOpenHandles', '--forceExit', '-u', '--update', '--no-cache',
         '--logHeapUsage', '--allowOnly', '--hideSkippedTests', '--clearMocks', '--reporter', '--reporters', '--outputFile',
         '--coverageReporters', '--coverageDirectory', '--watchman', '--no-watchman', '--pool', '--environment',
         '--maxWorkers', '--minWorkers', '--testTimeout', '--hookTimeout', '--bail', '--mode', '--maxConcurrency', '--retry',
         '--logLevel'}
_SAFE_PREFIXES = ('--coverage.', '--reporter.', '--outputFile.', '--sequence.', '--poolOptions.')
# Safe options whose value is the next word unless written `--option=value`.
_SAFE_VALUED = {'--reporter', '--outputFile', '--coverageDirectory', '--pool', '--environment', '--maxWorkers',
                '--minWorkers', '--testTimeout', '--hookTimeout', '--mode', '--maxConcurrency', '--retry', '--logLevel'}
# jest's array options (yargs): every word after one, up to the next option, is a value, also after `--reporters=x`.
_JEST_ARRAYS = {'--reporters', '--coverageReporters'}
# vitest's options with an optional value (`-u [type]`): the next word, unless it is an option.
_VITEST_OPTIONAL = {'-u', '--update'}
# The words vitest's --silent takes (vitest 3.1 on refuse any other word after it, `--silent tests/unit`, where vitest
# 3.0 and earlier read a flag and then a path): the next word only when it is one of them.
_SILENT = ('true', 'yes', 'false', 'no', 'passed-only')
# The prefixed options vitest 2 to 5 all read as booleans; every other prefixed option (`--coverage.include src`) has a
# value, except the ones below.
_PREFIXED_FLAGS = re.compile(r'--coverage\.(?:enabled|clean|cleanOnRerun|reportOnFailure|allowExternal|skipFull'
                             r'|thresholds\.100)|--sequence\.(?:shuffle(?:\.files|\.tests)?|concurrent)')
# Prefixed options vitest versions read differently, a boolean in some (the next word is a path) and a value in others
# (the next word is that value): vitest 3's --coverage.all and poolOptions booleans, which vitest 4 dropped (an option
# vitest does not know takes the next word), --coverage.thresholds.autoUpdate (a value from vitest 4),
# --coverage.thresholds.perFile (from vitest 5) and vitest 5's new booleans. They take true, yes, false or no; a call
# that gives one another word is one init cannot read.
_PREFIXED_VERSIONED = re.compile(r'--coverage\.(?:all|thresholds\.(?:autoUpdate|perFile)|excludeAfterRemap'
                                 r'|autoAttachSubprocess)|--poolOptions\.\w+\.(?:isolate|singleThread|singleFork|useAtomics)')
# The file a runner's package starts it from when a script calls it through node (`node node_modules/jest/bin/jest.js`).
_RUNNER_FILES = {'jest': 'jest.js', 'vitest': 'vitest.mjs'}
# Commands a shell finds without npx: node and the package managers; npx runs any other word of a call.
_LAUNCHERS = {'node', 'npx', 'pnpm', 'pnpx', 'yarn', 'bun', 'bunx'}
# node's flag jest needs to load ES module tests, and jest's documented call with it.
_VM = '--experimental-vm-modules'
_JEST_ESM = f'node {_VM} node_modules/jest/bin/jest.js'
# Options that make a call wait for a debugger before it runs (node's, also in NODE_OPTIONS, and vitest's).
_DEBUGGER = re.compile(r'--inspect-(?:brk|wait)\b|--inspectBrk\b')


def _alone(prefix, name):
    """The call that runs the generated test file `name` alone, started the way `prefix` starts the runner (the
    words of a script's call up to the runner, and vitest's `run`: `vitest run`, `node --experimental-vm-modules
    node_modules/jest/bin/jest.js`)."""
    return f'{prefix} {name}'


def _vm_scripts(scripts):
    """The scripts that run under node's --experimental-vm-modules: those whose command names the flag
    anywhere (`NODE_OPTIONS=... jest`, `export NODE_OPTIONS=... && jest`, Windows' `set NODE_OPTIONS=... &&
    jest`), and the scripts such a command runs (`npm run test:jest`, `pnpm run x`, `yarn x`), which inherit its
    environment."""
    found = {name for name, command in scripts.items() if isinstance(command, str) and _VM in command}
    pending = list(found)
    while pending:
        command = scripts[pending.pop()]
        for other in re.findall(r'\b(?:npm|pnpm|yarn)(?:\s+run(?:-script)?)?\s+([\w:.-]+)', command):
            if other in scripts and other not in found:
                found.add(other)
                pending.append(other)
    return found


def _vm_launch(prefix):
    """How a line for another script starts jest with node's --experimental-vm-modules, from a call's `prefix`
    (its words up to the runner): its `cross-env`, its NODE_OPTIONS setting reduced to that flag, `node` with
    that flag alone, and the runner. The call's other settings (a database URL) and node flags (a debugger that
    waits, a heap size) belong to it alone. A call that passes the flag another way gives jest's documented call."""
    words = re.findall(r'(?:[^\s"\']+|"[^"]*"|\'[^\']*\')+', prefix)
    kept = [f'NODE_OPTIONS={_VM}' if word.startswith('NODE_OPTIONS=') else word for word in words[:-1]
            if word in ('cross-env', 'node', _VM) or word.startswith('NODE_OPTIONS=') and _VM in word]
    return ' '.join([*kept, words[-1]]) if any(_VM in word for word in kept) else _JEST_ESM


def _from_shell(call):
    """`call` as a shell outside npm runs it: npm puts node_modules/.bin on PATH, so the first word after the
    leading `NAME=value` settings goes through npx unless it is node or a package manager."""
    for word in re.finditer(r'(?:[^\s"\']+|"[^"]*"|\'[^\']*\')+', call):
        if re.match(r'[A-Za-z_]\w*=', word.group()):
            continue
        return call if word.group() in _LAUNCHERS else call[:word.start()] + 'npx ' + call[word.start():]
    return call


def _takes(option, runner):
    """How `option` of `runner` takes the word after it (unless written `--option=value`): 'next' always as its
    value, 'word' unless it is an option, 'every' with each word after it up to the next option (also after
    `--option=value`), 'silent' only one of `_SILENT`, 'versioned' only true, yes, false or no (another word
    leaves the call unread, `_PREFIXED_VERSIONED`), 'flag' only `true` or `false` (a `--no-` option none;
    `--bail` also a number)."""
    if runner == 'jest' and option in _JEST_ARRAYS:
        return 'every'
    if runner == 'vitest' and option == '--silent':
        return 'silent'
    if _PREFIXED_VERSIONED.fullmatch(option):
        return 'versioned'
    if option in _VALUED or option in _SAFE_VALUED or runner == 'jest' and option == '-w':
        return 'next'
    if runner == 'vitest' and option in _VITEST_OPTIONAL or option.startswith(_SAFE_PREFIXES) \
            and not _PREFIXED_FLAGS.fullmatch(option):
        return 'word'
    return 'flag'


class _Call(typing.NamedTuple):
    """A call of the runner in a script (see _runner_calls)."""
    text: str
    watches: bool
    options: set
    paths: list
    clear: bool
    unread: set
    prefix: str
    end: int


def _runner_calls(command, runner):
    """Each call of `runner` in a script (`a && b`, `a; b` and `a || b` are calls of their own; the runner is a
    word named `runner` or its package's start file, `node_modules/jest/bin/jest.js`): its text, whether it
    watches, its options, its paths (`./` taken off; `.` is the package folder, spelled ''), whether init can
    read it (`clear`: every option is one of `_SAFE` or a watch option, and no option vitest versions read
    differently is given a word they read differently), the options it cannot read (`unread`), its prefix (its
    words up to the runner, then vitest's `run`) and where in its text a file added to it goes: at its end, or
    after its last path when its last option could take that file as its value (`vitest run tests -u`, `vitest
    run tests --silent`, `jest tests --reporters=default`). An option's value (`_takes`) is never a path:
    `--coverage.include src`, `-u tests` and vitest's `--silent passed-only` run every file, `--silent tests/unit`
    runs tests/unit. `--watch=false` and `--watchAll false` turn watching off; `vitest watch`, `vitest dev` and
    vitest's `-w` watch (jest's `-w` is its worker count)."""
    watch = _WATCH | ({'-w'} if runner == 'vitest' else set())
    safe = _SAFE | ({'-w'} if runner == 'jest' else set())
    calls = []
    for segment in re.split(r'&&|\|\||;', command):
        words = list(re.finditer(r'\S+', segment))
        at = next((index for index, word in enumerate(words)
                   if word.group().rpartition('/')[2] in (runner, _RUNNER_FILES[runner])), None)
        if at is None or [word.group() for word in words[at + 1:at + 2]] == ['related']:
            continue
        rest = words[at + 1:]
        verb = rest[0].group() if rest and rest[0].group() in ('run', 'watch', 'dev') else ''
        options, paths, pending, watches, last, unsure = set(), [], None, verb in ('watch', 'dev'), None, set()
        for match in rest[1:] if verb else rest:
            word = match.group()
            if pending is not None:
                option, takes = pending
                pending = pending if takes == 'every' else None
                if takes == 'next' or takes in ('word', 'every') and not word.startswith('-') or takes == 'flag' and (
                        word in ('true', 'false') and not option.startswith('--no-')
                        or option == '--bail' and word.isdigit()) or takes == 'silent' and word in _SILENT \
                        or takes == 'versioned' and word in ('true', 'yes', 'false', 'no'):
                    if option in watch:
                        watches = word == 'true'
                    continue
                if takes == 'versioned' and not word.startswith('-'):
                    unsure.add(option)
                pending = None
            if word.startswith('-'):
                option, equals, value = word.partition('=')
                options.add(option)
                if option in watch:
                    watches = value != 'false' if equals else True
                takes = _takes(option, runner)
                pending = (option, takes) if takes == 'every' or not equals else None
            else:
                last = match
                while word.startswith('./'):
                    word = word[2:]
                paths.append('' if word in ('.', '') else word.rstrip('/'))
        clear = not unsure and all(option in safe or option in watch or option.startswith(_SAFE_PREFIXES) for option in options)
        unread = unsure | {option for option in options if option not in _SAFE and not option.startswith(_SAFE_PREFIXES)}
        prefix = segment[words[0].start():words[at].end()] + (' run' if runner == 'vitest' else '')
        opened = pending is not None and pending[1] != 'flag' and last is not None
        calls.append(_Call(segment, watches, options, paths, clear, unread, prefix,
                           last.end() if opened else len(segment.rstrip())))
    return calls


def _filtered_scripts(cfg, package, runner, name, launch, vm, vm_scripts=frozenset(), *, write=Path.write_text):
    """What init did to the test suite scripts (`test`, `test:unit`, `unit`, ...) so one of them runs `name`;
    the script that runs it (None when init can tell of none); and the watch scripts or other suites that run it.
    When package scripts identify a separate Vitest suite, a call with no file filter, or a filter covering its paths,
    can discover that suite too. Keep those commands as written and name a scoped script when one runs the check.
    init reads a call only when every option it has is one it knows to leave the files alone (`_SAFE`:
    reporters, workers, timeouts, coverage; `_runner_calls` `clear`); a call with any other option (its own
    root or config, a project, test names, ignore patterns, an option init does not know) may run any files, so
    init neither wires it nor names it as running `name`. A script runs `name` when a call init reads names it
    or runs every file (no path, or the package folder). Watch scripts (a name part `watch`, `--watch`, vitest's
    `-w`, `vitest watch`) and integration, end-to-end, database, smoke, acceptance, performance, load or
    benchmark suites (real databases and services; by a part of the name or a folder they run) are never wired
    and never named as the script that runs it, nor are debug scripts (a name part `debug`, or a call that waits
    for a debugger: `--inspect-brk`). With `vm` (jest loads `name`, an ES module, only under node's
    --experimental-vm-modules) a call without that flag cannot run it and counts as no call. A script that runs the runner on named folders only (`vitest
    run tests/unit`) skips a test at the package root, so `name` is added to one such script: `test` (what npm
    test runs) first, then `test:unit`, `test-unit`, `test_unit` and `unit`, then other unit names, then shorter
    names, then the order of the file. The check covers the whole repository, so one script is enough: nothing
    is added when a call init reads already names `name`. A script init cannot edit without touching the rest of
    the file is named with the edit to make, and the next one is tried. A script init cannot read is named with
    the edit to make when it is `test`, runs named paths, or when nothing runs `name`; the other suites init left alone are
    named when nothing runs it. A script that runs single files is a check of its own and stays as it is. `name`
    goes where `_runner_calls` says, so no option takes it as its value. The edit named for a script starts the
    runner the way that script's call does (its prefix); the other lines start it with `launch`."""
    text = package.read_text(encoding='utf-8-sig')
    scripts = json.loads(text).get('scripts') or {}
    entries = []
    for index, (script, command) in enumerate(scripts.items()):
        calls = [call for call in _runner_calls(command, runner) if not vm or script in vm_scripts or _VM in call.prefix] \
            if isinstance(command, str) and _TEST_SCRIPT.fullmatch(script) else []
        if calls:
            entries.append((index, script, command, calls))
    separate = {script: calls for _, script, _, calls in entries if _other_suite(script, calls)}
    separate_paths = {
        path for script, calls in separate.items() for call in calls for path in call.paths
        if path and (_other_suite(script, ()) or any(_other_suite_part(part) for part in path.lower().split('/')))
    }

    named, runners, excluded, others, tried, unread = False, [], [], [], [], []
    lines = []
    for index, script, command, calls in entries:
        words = re.split(r'[:_-]', script.lower())
        clear = [call for call in calls if call.clear]
        names = any(name in call.paths for call in clear)
        named = named or names
        runs = names or any(not call.paths or '' in call.paths for call in clear)
        if script in separate:
            (excluded if runs else others).append(script)
            continue
        if 'watch' in words or 'debug' in words or any(call.watches or _DEBUGGER.search(call.text) for call in calls):
            if runs:
                excluded.append(script)
            continue
        if runner == 'vitest' and separate and clear:
            paths = [path for call in clear for path in (call.paths or [''])]
            if any(not path or any(path == other or path.startswith(other + '/') or other.startswith(path + '/')
                                   for other in separate_paths) for path in paths):
                lines.append(f'{cfg.rel(package)} script "{script}" may discover separate suites; '
                             'use a scoped test script.')
                continue
        rank = (script != 'test', not _UNIT_SCRIPT.fullmatch(script.lower()),
                not any(word.startswith('unit') for word in words), len(script), index)
        if runs:
            runners.append((rank, script))
            continue
        wire = next((call for call in clear if call.paths and all((package.parent / path).is_dir() for path in call.paths)),
                    None)
        if wire is not None:
            tried.append((rank, script, command, wire.text, wire.end))
        if len(clear) < len(calls):
            options = sorted({option for call in calls if not call.clear for option in call.unread})
            prefix = next(call.prefix for call in calls if not call.clear)
            unread.append((rank, script, command, options, any(call.paths for call in calls), prefix))
    call = _alone(launch, name)
    for rank, script, command, segment, end in [] if named else sorted(tried):
        where = f'{cfg.rel(package)} script "{script}"'
        new = command.replace(segment, segment[:end] + ' ' + name + segment[end:], 1)
        spelled = re.compile(r'(' + re.escape(json.dumps(script)) + r'\s*:\s*)' + re.escape(json.dumps(command)))
        if len(spelled.findall(text)) != 1:
            lines.append(f'{where} runs {runner} on named paths only: change it to {new} so it runs {name} too')
            continue
        write(package, spelled.sub(lambda match: match.group(1) + json.dumps(new), text), encoding='utf-8')
        lines.append(f'{where} runs {runner} on named paths only; init added {name}: {new}')
        runners.append((rank, script))
        break
    for _, script, command, options, has_paths, prefix in [] if named else sorted(unread):
        if has_paths or not runners or script == 'test':           # npm test's own script is always worth the line
            lines.append(f'{cfg.rel(package)} script "{script}" runs {runner} with {", ".join(options)}, which init does not '
                         f'read ({command}): init cannot tell whether it runs {name}; if it does not, add '
                         f'"&& {_alone(prefix, name)}" to it yourself')
    if not runners and others:
        left = ', '.join('"' + script + '"' for script in others)
        lines.append(f'{cfg.rel(package)} script {left} runs {runner} on an integration, end-to-end or other suite that '
                     'reaches real databases and services: init leaves it alone; to run the check with it, '
                     f'add "&& {call}" to it yourself' if len(others) == 1 else
                     f'{cfg.rel(package)} scripts {left} run {runner} on integration, end-to-end or other suites that '
                     'reach real databases and services: init leaves them alone; to run the check with one of them, '
                     f'add "&& {call}" to it yourself')
    return lines, min(runners)[1] if runners else None, excluded


def _package_runner(package):
    """(the package.json's data, its scripts as text, its test runner): 'vitest', or 'jest' for a jest project, as its
    dependencies and its "test" script name them, None when neither its dependencies nor its scripts name either."""
    data = json.loads(package.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError(f'{package}: package.json is not a JSON object')
    named = {**(data.get('dependencies') or {}), **(data.get('devDependencies') or {})}
    scripts = {name: str(command) for name, command in (data.get('scripts') or {}).items()}
    script = scripts.get('test', '')
    if not {'vitest', 'jest'} & set(named) and not any(re.search(r'\b(?:vitest|jest)\b', command) for command in scripts.values()):
        return data, scripts, None
    return data, scripts, 'jest' if ('jest' in named or 'jest' in script) and 'vitest' not in named and 'vitest' not in script \
        else 'vitest'


def _other_suite_part(part):
    return part.startswith('integration') or part in _OTHER_SUITES


def _other_suite(script, calls):
    """Is this test script an integration, end-to-end, database, smoke, acceptance, performance, load or benchmark
    suite (real databases and services): a part of its name (split on : _ -) or a folder of a path one of its
    `calls` runs (split on /) is one of `_OTHER_SUITES` or starts with `integration`?"""
    words = re.split(r'[:_-]', script.lower())
    folders = [folder for call in calls for path in call.paths for folder in path.lower().split('/')]
    return any(_other_suite_part(part) for part in words + folders)


def _test_marks(cfg, files):
    """{file: words} of the test files `show Model.field` lists (`owners.field_lines`) that the project's test scope
    leaves out, or that lie where its scripts run a suite that reaches real databases and services (gate-7: Planning
    Tool's backend runs tests/integration only through its "test:integration" script): a Python file pytest's
    configured scope does not take (`deps.test_scope`: testpaths, python_files, norecursedirs); a JS/TS file of an npm
    package (`deps.npm_packages`, the nearest one holding it) in a folder or file a test script of that package runs
    with its runner (`_package_runner`, `_runner_calls`) when that script is such a suite as init reads one
    (`_other_suite`), and one the test.include and test.exclude of the package's vitest config leave out
    (`vitest.static_test_runs`; nothing when init cannot read them). Any other file gets no words."""
    from .deps import npm_packages, test_scope
    from .vitest import static_test_runs
    from ..structure.readers.registry import ECMA, language_for
    in_scope, packages, marks = None, None, {}
    workflows = None
    for file in files:
        said = []
        if file.endswith('.py'):
            in_scope = in_scope or test_scope(cfg)
            if not in_scope(file):
                said.append("outside pytest's default discovery (testpaths, python_files, norecursedirs); "
                            "a command that names the file still runs it")
                if workflows is None:
                    workflows = {cfg.rel(path): path.read_text(encoding='utf-8-sig', errors='replace')
                                 for path in sorted((cfg.root / '.github/workflows').glob('*.yml')) if path.is_file()}
                named = re.compile(r'(?<![\w./-])(?:\./)?' + re.escape(file) + r'(?![\w./-])')
                said.extend(f'named by {path}' for path, contents in workflows.items() if named.search(contents))
        elif language_for(file) in ECMA:
            packages = packages if packages is not None else sorted(
                (package for package in npm_packages(cfg.root)), key=lambda package: -len(package.parent.parts))
            package = next((package for package in packages if (cfg.root / file).is_relative_to(package.parent)), None)
            if package is not None:
                _, scripts, runner = _package_runner(package)
                inside = (cfg.root / file).relative_to(package.parent).as_posix()
                for script, command in scripts.items() if runner else ():
                    calls = _runner_calls(command, runner) if _TEST_SCRIPT.fullmatch(script) else []
                    runs = [path for call in calls for path in call.paths if path and (
                        inside == path or inside.startswith(path + '/') or fnmatch.fnmatchcase(inside, path))]
                    if runs and _other_suite(script, calls):
                        said.append(f'a suite that reaches real databases and services: {cfg.rel(package)} script '
                                    f'"{script}" runs {runs[0]}')
                        break
                # A package without a config runs vitest's defaults, which take every test file name: never False.
                taken, config, _ = static_test_runs(package.parent, inside) if runner == 'vitest' else (True, None, ())
                if taken is False:
                    said.append(f'left out of the test scope: test.include and test.exclude of '
                                f'{cfg.rel(package.parent / config)} do not take it')
        if said:
            marks[file] = '; '.join(said)
    return marks


def _npm_check(cfg, package, *, write=Path.write_text):
    """Write the vitest (or, for a jest project, jest) test that runs `check --static`; returns what it did."""
    data, scripts, runner = _package_runner(package)
    if runner is None:
        return (f'{cfg.rel(package)} names no test runner (vitest or jest in its dependencies or scripts): no FlowGuard '
                'test is written there; the check of another package covers the whole repository.')
    # jest loads a test as an ES module only under node's --experimental-vm-modules, and every test as CommonJS
    # without it, whatever the package's type: the test of a "type": "module" package is an ES module when a script
    # runs jest with that flag (in its own call, an earlier `export`/`set NODE_OPTIONS=` of the script, or a script
    # that runs it: `_vm_scripts`), or none runs jest at all; when its scripts run jest only without it, CommonJS.
    under_vm = _vm_scripts(scripts)
    calls = [call for command in scripts.values() for call in _runner_calls(command, runner)]
    vm_calls = [call for script_name, command in scripts.items() for call in _runner_calls(command, runner)
                if script_name in under_vm or _VM in call.prefix]
    vm = runner == 'jest' and data.get('type') == 'module' and (not calls or bool(vm_calls))
    module = runner == 'vitest' or vm
    target = package.parent / ('flowguard.static.test.mjs' if runner == 'vitest' else 'flowguard.static.test.js')
    relative = os.path.relpath(cfg.root, package.parent).replace(os.sep, '/')
    if module:
        imports = ("import { test } from 'vitest';\n" if runner == 'vitest' else '') + \
            ("import { spawnSync } from 'node:child_process';\nimport fs from 'node:fs';\nimport path from 'node:path';\n"
             "import { fileURLToPath } from 'node:url';")
        root = f"path.resolve(path.dirname(fileURLToPath(import.meta.url)), {json.dumps(relative)})"
    else:
        imports = "const { spawnSync } = require('node:child_process');\nconst fs = require('node:fs');\nconst path = require('node:path');"
        root = f'path.resolve(__dirname, {json.dumps(relative)})'
    text = (NPM_CHECK.replace('@IMPORTS@', imports).replace('@ROOT@', root)
            .replace('@PACKAGE_PROBE@', json.dumps(NPM_PACKAGE_PROBE))
            .replace('@RECORDED@', json.dumps(RECORDED_PYTHON)))
    if target.exists() and not target.read_text(encoding='utf-8').startswith(NPM_HEADER):
        raise ValueError(f'{target}: an existing file has this name; rename it, then run init again')
    write(target, text, encoding='utf-8', newline='\n')
    # How the advice starts the runner: as is, but an ES module test of jest under --experimental-vm-modules, the
    # way the first script that does so starts it (`_vm_launch`), else as jest's own documentation spells it.
    launch = 'vitest run' if runner == 'vitest' else 'jest'
    if vm:
        launch = next((_vm_launch(call.prefix) for call in vm_calls if _VM in call.prefix), _JEST_ESM)
    lines, runs, excluded = _filtered_scripts(cfg, package, runner, target.name, launch, vm, under_vm, write=write)
    # The line names the script that runs the file: npm test only when the "test" script itself runs it, and never
    # a watch script or a suite that reaches real databases and services.
    if runs is None:
        left = ', '.join('"' + script + '"' for script in excluded)
        found = (f'in {cfg.rel(package)} only {left} {"runs" if len(excluded) == 1 else "run"} it, and init names no watch '
                 'or debug script, nor a suite that reaches real databases and services' if excluded else
                 f'init finds no script in {cfg.rel(package)} that runs it')
        call = _alone(launch, target.name)
        static = (f'Generated {cfg.rel(target)} ({runner}), but {found}: add "&& {call}" to the script you run your tests '
                  f'with, so it runs python -m flowguard check --static and fails on red ({_from_shell(call)} runs it alone).')
    else:
        script = 'npm test' if runs == 'test' else 'npm run ' + runs
        # vitest runs a file only when its config's test.include takes it, whatever the script names
        from .vitest import static_test_runs
        taken, config, include = static_test_runs(package.parent, target.name) if runner == 'vitest' else (True, None, ())
        where = cfg.rel(package.parent / config) if config else ''
        if taken:
            static = f'Generated {cfg.rel(target)} ({runner}): {script} runs python -m flowguard check --static and fails on red.'
            if runner == 'vitest' and package.parent != cfg.root:
                static += f' Run it from {cfg.rel(package.parent)}/.'
        elif taken is None:
            static = (f'Generated {cfg.rel(target)} ({runner}): init cannot read test.include in {where}, so it cannot confirm '
                      f'that {script} runs python -m flowguard check --static: test.include must take {target.name}.')
        else:
            static = (f'Generated {cfg.rel(target)} ({runner}), but test.include in {where} ({", ".join(include)}) leaves it '
                      f'out: add "{target.name}" to test.include there, so {script} runs python -m flowguard check --static and '
                      'fails on red.')
    static += ''.join('\n' + line for line in lines)
    if runner == 'jest':
        return static + '\nThe execution side supports vitest only: this jest project runs check --static alone.'
    from .vitest import wire
    return static + '\n' + wire(cfg, package, write=write)


# The conftest lines init wrote before 4.2, when it registered the plugin a second time beside addopts.
CONFTEST_PLUGIN = ('pytest_plugins = ["flowguard.intent.plugin"]\n',
                   'pytest_plugins = ([pytest_plugins] if isinstance(pytest_plugins, str) else list(pytest_plugins)) + ["flowguard.intent.plugin"]\n')

CONFTEST_START = '# Begin FlowGuard optional pytest integration'
CONFTEST_END = '# End FlowGuard optional pytest integration'
CONFTEST_OPTIONAL = '''# Begin FlowGuard optional pytest integration
import ast as _fg_ast
from fnmatch import fnmatchcase as _fg_match
from importlib.machinery import PathFinder as _fg_path_finder
from importlib.util import find_spec as _fg_find_spec
from pathlib import Path as _fg_path
from sys import modules as _fg_modules

from pytest import Module as _fg_module, hookimpl as _fg_hook

_fg_plugin = "flowguard.intent.plugin"
_fg_root = _fg_path(__file__).parent
_fg_intent = _fg_root / __FLOWGUARD_INTENT__


@_fg_hook(specname="pytest_plugin_registered")
def pytest_flowguard_register(plugin, manager):
    if plugin is not _fg_modules.get(__name__) or manager.is_blocked(_fg_plugin) or manager.has_plugin(_fg_plugin):
        return
    package = _fg_find_spec("flowguard")
    if package is not None and package.submodule_search_locations is not None:
        intent = _fg_path_finder.find_spec("flowguard.intent", package.submodule_search_locations)
        if intent is not None and intent.submodule_search_locations is not None:
            if _fg_path_finder.find_spec("flowguard.intent.pytest_bootstrap", intent.submodule_search_locations):
                from flowguard.intent.pytest_bootstrap import enable

                enable(manager.get_plugin("pytestconfig"))


def _fg_declarations_only(path, config):
    # Keep ordinary tests in the intent directory, including mixed modules.
    # Bypass native import only for an unambiguous FlowGuard declaration module.
    content = path.read_bytes()
    if b"flowguard.intent" not in content:
        return False
    native_patterns = (*config.getini("python_functions"), *config.getini("python_classes"))

    def native(name):
        return any(name.startswith(pattern) or _fg_match(name, pattern) for pattern in native_patterns)

    decorators, rules = set(), set()
    for node in _fg_ast.parse(content, filename=str(path)).body:
        if isinstance(node, (_fg_ast.Import, _fg_ast.ImportFrom)):
            if any(alias.name == "*" or native(alias.asname or alias.name.split(".")[0]) for alias in node.names):
                return False
            if isinstance(node, _fg_ast.ImportFrom) and node.module == "flowguard.intent":
                decorators.update(alias.asname or alias.name for alias in node.names if alias.name in ("rule", "flow"))
        elif isinstance(node, _fg_ast.Assign):
            if not all(isinstance(target, _fg_ast.Name) and target.id.isupper() and not native(target.id)
                       for target in node.targets):
                return False
            literal = (_fg_ast.Constant, _fg_ast.Tuple, _fg_ast.List, _fg_ast.Set, _fg_ast.Dict, _fg_ast.Load,
                       _fg_ast.UnaryOp, _fg_ast.UAdd, _fg_ast.USub)
            if not all(isinstance(value, literal) for value in _fg_ast.walk(node.value)):
                return False
        elif isinstance(node, _fg_ast.FunctionDef):
            if (native(node.name) or len(node.decorator_list) != 1
                    or not isinstance(decorator := node.decorator_list[0], _fg_ast.Call)
                    or not isinstance(decorator.func, _fg_ast.Name) or decorator.func.id not in decorators):
                return False
            rules.add(node.name)
        elif isinstance(node, _fg_ast.Expr):
            value = node.value
            if isinstance(value, _fg_ast.Constant) and isinstance(value.value, str):
                continue
            if (not isinstance(value, _fg_ast.Call) or not isinstance(value.func, _fg_ast.Attribute)
                    or not isinstance(value.func.value, _fg_ast.Name) or value.func.value.id not in rules
                    or value.func.attr != "rows"):
                return False
        else:
            return False
    return bool(rules)


def _fg_owned_path(path, config):
    if config.pluginmanager.has_plugin(_fg_plugin):
        return False
    return (not path.name.startswith("_")
            and (path.is_relative_to(_fg_intent) or path.parent.resolve().is_relative_to(_fg_intent.resolve()))
            and _fg_declarations_only(path, config))


class _FlowGuardUnavailableModule(_fg_module):
    def collect(self):
        return ()


@_fg_hook(specname="pytest_pycollect_makemodule", tryfirst=True)
def pytest_flowguard_optional_module(module_path, parent):
    if _fg_owned_path(module_path, parent.config):
        return _FlowGuardUnavailableModule.from_parent(parent, path=module_path)
    return None


@_fg_hook(specname="pytest_collection_modifyitems", tryfirst=True)
def pytest_flowguard_optional_sentinel(config, items):
    if not config.pluginmanager.has_plugin(_fg_plugin):
        sentinel = _fg_root / "tests/test_flowguard_intent.py"
        items[:] = [item for item in items if not (item.path == sentinel and item.name == "test_flowguard_intent")]


@_fg_hook(specname="pytest_sessionfinish", wrapper=True, tryfirst=True)
def pytest_flowguard_optional_status(session):
    result = yield
    manager = session.config.pluginmanager
    terminal = manager.get_plugin("terminalreporter")
    if terminal is not None and not manager.has_plugin(_fg_plugin):
        reason = "the pytest plugin was disabled" if manager.is_blocked(_fg_plugin) else "the pytest plugin is unavailable"
        terminal.write_line("FlowGuard checks did not run: " + reason + ".")
    return result
# End FlowGuard optional pytest integration
'''


def _conftest_plugin(statement):
    """Whether the assignment registers FlowGuard without checking availability."""
    import ast
    from flowguard.map.common import literal_value
    from flowguard.map.inventory import syntax_tree

    if statement is None:
        return False
    value = statement.value
    plugins = literal_value(value)
    if isinstance(plugins, str):
        plugins = plugins.split(',')
    if isinstance(plugins, (tuple, list)):
        return 'flowguard.intent.plugin' in plugins
    appended = syntax_tree(CONFTEST_PLUGIN[1]).body[0].value
    return ast.dump(value) == ast.dump(appended)


def _conftest_registration(path, text):
    import ast
    from flowguard.map.inventory import syntax_tree

    if 'pytest_plugins' not in text:
        return None
    try:
        tree = syntax_tree(text.lstrip('\ufeff'))
    except SyntaxError as error:
        raise ValueError(f'{path}: cannot read pytest plugin registration: {error}') from error
    for statement in reversed(tree.body):
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = (statement.target,)
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == 'pytest_plugins' for target in targets):
            return statement
    return None


def _pytest_config(root, pyproject_text):
    """The file pytest reads its options from when that is not pyproject.toml, else None: pytest.toml or
    .pytest.toml (pytest 9), pytest.ini or .pytest.ini, or tox.ini/setup.cfg with a pytest section while
    pyproject.toml has none (pytest's order)."""
    for name in ('pytest.toml', '.pytest.toml', 'pytest.ini', '.pytest.ini'):
        if (root / name).is_file():
            return name
    if re.search(r'^\[tool\.pytest(?:\.ini_options)?\]', pyproject_text, re.M):
        return None
    for name, section in (('tox.ini', 'pytest'), ('setup.cfg', 'tool:pytest')):
        path = root / name
        if path.is_file() and re.search(r'^\[' + re.escape(section) + r'\]', path.read_text(encoding='utf-8-sig'), re.M):
            return name
    return None


def _pytest_addopts(root):
    """Read the effective pytest configuration without importing project files."""
    pyproject = root / 'pyproject.toml'
    pyproject_text = pyproject.read_text(encoding='utf-8-sig') if pyproject.is_file() else ''
    name = _pytest_config(root, pyproject_text)
    if name is None:
        return _pytest_toml_options(pyproject_text).get('addopts', '')
    path = root / name
    text = path.read_text(encoding='utf-8-sig')
    if name.endswith('.toml'):
        return _pytest_toml_options(text, external=True).get('addopts', '')
    return _parse_pytest_ini(path, text).get(_pytest_ini_section(path), 'addopts', fallback='')


def _pytest_ini_section(path):
    return 'tool:pytest' if path.name == 'setup.cfg' else 'pytest'


def _parse_pytest_ini(path, text):
    import configparser
    # Pytest's INI reader treats [DEFAULT] as an ordinary section.
    ini = configparser.ConfigParser(interpolation=None, default_section=None)
    ini.optionxform = str
    try:
        ini.read_string(text.lstrip('\ufeff'), source=str(path))
    except configparser.Error as error:
        raise ValueError(str(error)) from error
    return ini


def _strip_required_ini_plugin(path, text):
    ini = _parse_pytest_ini(path, text)
    section = _pytest_ini_section(path)
    options = ini.get(section, 'addopts', fallback='')
    expected = _without_required_plugin(options)
    if expected == options:
        return text
    lines = text.splitlines(keepends=True)
    active = False
    for index, line in enumerate(lines):
        if (header := re.match(r'^\s*\[([^]]+)\]', line.lstrip('\ufeff'))):
            active = header[1] == section
        if not active or not (setting := re.match(r'^([ \t]*)addopts[ \t]*[:=]', line)):
            continue
        stop = index + 1
        preserved = []
        for following in lines[stop:]:
            value = following.lstrip()
            if not value or value.startswith(('#', ';')):
                preserved.append(following)
            elif len(following) - len(value) <= len(setting[1]):
                break
            stop += 1
        ending = line[len(line.rstrip('\r\n')):]
        candidate = ''.join([*lines[:index], setting[1] + 'addopts = ' + expected + ending,
                             *preserved, *lines[stop:]])
        ini.set(section, 'addopts', expected)
        revised = _parse_pytest_ini(path, candidate)
        if dict(revised.items()) == dict(ini.items()):
            return candidate
    raise ValueError(f'{path}: cannot update pytest addopts without changing other settings')


def _remove_conftest_registration(path, text):
    """Move legacy literal registrations without changing other plug-ins or application hooks."""
    from flowguard.map.common import literal_value

    statement = _conftest_registration(path, text)
    if not _conftest_plugin(statement):
        return text
    bom = text[:1] == '\ufeff'
    lines = text[bom:].encode('utf-8').splitlines(keepends=True)
    first, last = statement.lineno - 1, statement.end_lineno - 1
    statement_text = b''.join(lines[first:last + 1]).strip().decode('utf-8')
    if statement_text in (line.strip() for line in CONFTEST_PLUGIN):
        before = b''.join(lines[:first])
        ending = b'\r\n' if before.endswith(b'\r\n') else b'\n'
        if before.endswith(ending * 2):
            before = before[:-len(ending)]
        return text[:bom] + (before + b''.join(lines[last + 1:])).decode('utf-8')
    plugin = 'flowguard.intent.plugin'
    value = statement.value
    plugins = literal_value(value)
    if isinstance(plugins, str):
        kept = ','.join(name for name in plugins.split(',') if name != plugin)
    elif isinstance(plugins, (tuple, list)):
        kept = type(plugins)(name for name in plugins if name != plugin)
    else:
        # A formatter changed the old generated append expression's spelling.
        kept = None
    start = sum(map(len, lines[:value.lineno - 1])) + value.col_offset
    end = sum(map(len, lines[:value.end_lineno - 1])) + value.end_col_offset
    replacement = (repr(kept) if kept is not None else 'pytest_plugins').encode('utf-8')
    source = b''.join(lines)
    return text[:bom] + (source[:start] + replacement + source[end:]).decode('utf-8')


_PYTEST_MARKER_TEXT = 'Created by FlowGuard init to enable optional pytest checks.\n'


def _optional_conftest(cfg):
    return CONFTEST_OPTIONAL.replace('__FLOWGUARD_INTENT__', ascii(cfg.rel(cfg.intent)))


def _generated_pytest_conftest(cfg, path: Path, source: bytes, *, modules):
    """Recognize the complete init-owned root glue with its current opt-in and import bindings."""
    from importlib.machinery import all_suffixes
    from flowguard.map.common import normalize_newlines
    from .config import search_paths
    from .pytest_bootstrap import MARKER

    if (path != cfg.root / 'conftest.py' or path.is_symlink() or cfg.intent is None
            or not cfg.intent.resolve().is_relative_to(cfg.root)):
        return False
    if normalize_newlines(source) != _optional_conftest(cfg).encode('utf-8'):
        return False
    marker = cfg.root / MARKER
    if (marker.is_symlink() or not marker.resolve().is_relative_to(cfg.root) or not marker.is_file()
            or normalize_newlines(marker.read_bytes()) != _PYTEST_MARKER_TEXT.encode('utf-8')):
        return False
    blocked = sys.stdlib_module_names | {'_pytest', 'pytest', 'flowguard'}
    if any(module.partition('.')[0] in blocked for module in modules):
        return False
    pyproject = cfg.root / 'pyproject.toml'
    config_text = pyproject.read_text(encoding='utf-8-sig') if pyproject.is_file() else ''
    if _pytest_config(cfg.root, config_text) is not None:
        return False  # The stand-alone recognizer only knows pyproject's import paths.
    configured = {folder.resolve() for folder in search_paths(cfg)}
    options = _pytest_toml_options(config_text)
    if options.get('addopts') or os.environ.get('PYTEST_ADDOPTS') or os.environ.get('PYTEST_PLUGINS'):
        return False  # These can change pytest's config source, paths or plugins before registration.
    extras = options.get('pythonpath', [])
    for extra in extras.split() if isinstance(extras, str) else extras:
        configured.add((cfg.root / extra).resolve())
    if any(not folder.is_relative_to(cfg.root) for folder in configured):
        return False
    active = {Path(folder).resolve() for folder in sys.path if isinstance(folder, str)}
    candidates = configured | {folder for folder in active if folder.is_relative_to(cfg.root)}
    suffixes = all_suffixes()
    for folder in candidates:
        if folder.is_file():
            return False  # A zip on the import path may define any of these names.
        if folder.is_dir() and any(entry.name in blocked or any(
                entry.name.removesuffix(suffix) in blocked for suffix in suffixes) for entry in folder.iterdir()):
            return False
    return True


def _register_plugin(cfg, text, *, write=Path.write_text, remove=Path.unlink):
    """Migrate hard registrations and write the root's optional pytest integration."""
    from .pytest_bootstrap import MARKER

    root = cfg.root
    conftest = root / 'conftest.py'
    legacy = root / 'tests/conftest.py'
    marker = root / MARKER
    name = _pytest_config(root, text)
    targets = (conftest, legacy, marker, root / name if name else root / 'pyproject.toml')
    if outside := next((path for path in targets if not path.resolve().is_relative_to(root)), None):
        raise ValueError(f'{outside}: cannot migrate pytest registration outside the project')
    changed_options = None
    if name is None:
        text = _strip_required_toml_plugin(text)
        # Pytest 8.0 does not use a pyproject without this table to locate the
        # project root. Keep discovery of the root conftest from subdirectories.
        if 'pytest' not in tomllib.loads(text.lstrip('\ufeff')).get('tool', {}):
            ending = '\r\n' if '\r\n' in text else '\n'
            text = text.rstrip() + ending * 2 + '[tool.pytest.ini_options]' + ending
    else:
        path = root / name
        content = path.read_bytes().decode('utf-8')
        stripped = (_strip_required_toml_plugin(content, external=True) if name.endswith('.toml')
                    else _strip_required_ini_plugin(path, content))
        if stripped != content:
            changed_options = path, stripped

    held_legacy = legacy.read_bytes().decode('utf-8') if legacy.is_file() else ''
    kept_legacy = _remove_conftest_registration(legacy, held_legacy)

    content = conftest.read_bytes().decode('utf-8') if conftest.is_file() else ''
    kept = _remove_conftest_registration(conftest, content)
    ending = '\r\n' if '\r\n' in content else '\n'
    optional = _optional_conftest(cfg).replace('\n', ending)
    if CONFTEST_START in kept or CONFTEST_END in kept:
        if kept.count(CONFTEST_START) != 1 or kept.count(CONFTEST_END) != 1 or kept.index(CONFTEST_END) < kept.index(CONFTEST_START):
            raise ValueError(f'{conftest}: cannot update the optional FlowGuard pytest block; check its markers')
        start, end = kept.index(CONFTEST_START), kept.index(CONFTEST_END) + len(CONFTEST_END)
        updated = kept[:start] + optional.rstrip('\r\n') + kept[end:]
    else:
        ending_count = 2 if not kept.endswith(ending) else 0 if kept.endswith(ending * 2) else 1
        prefix = kept + ending * ending_count if kept.lstrip('\ufeff').strip() else kept
        updated = prefix + optional
    # Validate all existing files before removing a required registration.
    if updated != content:
        write(conftest, updated, encoding='utf-8', newline='')
    if not marker.is_file():
        write(marker, _PYTEST_MARKER_TEXT, encoding='utf-8')
    if kept_legacy != held_legacy:
        if kept_legacy.lstrip('\ufeff').strip():
            write(legacy, kept_legacy, encoding='utf-8', newline='')
        else:
            remove(legacy)
    if changed_options is not None:
        path, stripped = changed_options
        write(path, stripped, encoding='utf-8', newline='')
    return text


def _legacy_bindings(cfg):
    """{folder: (files, modules)} of the Python test files that import a flowguard module this version does not
    have (FlowGuard 0.70's bindings import flowguard.map.facts): pytest cannot collect them."""
    import flowguard
    from .deps import NORECURSEDIRS, _patterns, _pytest_options, kept_out, test_scope
    package, scope = Path(flowguard.__file__).parent, test_scope(cfg)
    skipped = _patterns(_pytest_options(cfg), 'norecursedirs', NORECURSEDIRS)
    found = {}
    for folder, names, files in os.walk(cfg.root):
        names[:] = [name for name in names if name not in ('node_modules', '__pycache__')
                    and not kept_out(Path(folder, name).resolve(), skipped)]
        for name in files:
            path = Path(folder) / name
            relative = cfg.rel(path)
            if not name.endswith('.py') or not scope(relative):
                continue
            missing = sorted({module for module in re.findall(r'^\s*(?:from|import)\s+(flowguard(?:\.\w+)+)',
                                                              path.read_text(encoding='utf-8-sig', errors='replace'), re.M)
                              if module == 'flowguard.testing' or not (
                                  package.joinpath(*module.split('.')[1:]).with_suffix('.py').is_file()
                                  or package.joinpath(*module.split('.')[1:], '__init__.py').is_file())})
            if missing:
                files_, modules = found.setdefault(Path(relative).parent.as_posix(), ([], set()))
                files_.append(relative)
                modules.update(missing)
    return found


def _legacy_binding_lines(cfg, pyproject_text):
    """What init prints about legacy bindings: the folders and the norecursedirs line that keeps pytest out."""
    from .deps import NORECURSEDIRS, _patterns, _pytest_options
    found = _legacy_bindings(cfg)
    if not found:
        return []
    roots = {cfg.rel(cfg.root / value) for value in _patterns(_pytest_options(cfg), 'testpaths', ['.'])}
    lines = []
    obsolete = set()
    for folder, (files, modules) in sorted(found.items()):
        lines.append(f'{folder}/ holds {len(files)} test files that import {", ".join(sorted(modules))}, which this '
                     'FlowGuard does not have (bindings of an older FlowGuard): pytest cannot collect them.')
        if 'flowguard.testing' in modules:
            lines.append(f'{folder}/ imports flowguard.testing, removed in 4.0. Keep helpers in your own tests.')
        if 'flowguard.intent.flow_paths' in modules:
            from .api import removed
            lines.append(removed('flowguard.intent.flow_paths'))
        if modules.isdisjoint({'flowguard.testing', 'flowguard.intent.flow_paths'}):
            obsolete.add(folder)
    folders = sorted({folder.rpartition('/')[2] for folder in obsolete if folder not in roots | {'.'}})
    if folders:
        current = _patterns(_pytest_options(cfg), 'norecursedirs', NORECURSEDIRS)
        where = _pytest_config(cfg.root, pyproject_text) or 'pyproject.toml [tool.pytest.ini_options]'
        wanted = [*current, *(f for f in folders if f not in current)]
        # A TOML file takes a list; pytest.ini, tox.ini and setup.cfg take the patterns separated by spaces.
        value = json.dumps(wanted) if where.partition(' ')[0].endswith('.toml') else ' '.join(wanted)
        lines.append(f'To keep pytest out of them, set in {where} (pytest\'s list plus the folder; a check refuses '
                     f'--ignore): norecursedirs = {value}')
    if len(folders) < len(obsolete):
        lines.append('Files directly in a test root cannot be left out by folder: move or delete them.')
    return lines


# FlowGuard 0.70 wrote its workflow into AGENTS.md (read, map check/confirm, target ..., models); 4.x has none of it.
LEGACY_SECTION = re.compile(r'^##[ \t]+(?:Six-step workflow|FlowGuard workflow|Owner-authorized current-map exception)\b[^\r\n]*\r?\n'
                            r'(?P<body>.*?)(?=^#{1,2}[ \t]|^<!-- flowguard:start -->|\Z)', re.M | re.S | re.I)
LEGACY_WORDS = re.compile(r'\bflowguard (?:read|change)\b|\bmap (?:check|confirm)\b|'
                          r'\btarget (?:start|add|check|promote)\b|flowguard_unit_runner|current[- ]map', re.I)
# A line that still names a command of an earlier FlowGuard, which 4.x does not have. The top-level commands and the
# releases that had them (`ERAS`, of EARLIER_COMMANDS), as the git tags' flowguard/__main__.py gives them: read, change,
# map (0.70.2) and target (0.70.11) up to 0.75; template and release from 0.70.2 to 1.4; status (0.71.0) and where
# (0.71.1) to 1.4; decide from 0.75 and draft from 1.2, both to 1.4 (4.x drafts with `anchor draft` and `model draft`).
# The subcommands of map and target are 0.70.14's. After a launcher (python, python3.11, py, python.exe) or a backquote
# any of them is a command; written bare, only flowguard read, change, `map SUB` and `target SUB` are, all lowercase:
# the other words are prose after the name ("a FlowGuard release alone", "after each flowguard release", "python -m
# flowguard before each task"). 0.70's `map check` and `map confirm` are read in any case ("Map check must pass"), also
# in prose ("the site map check"), which cannot be told from them. A required version (`requires FlowGuard 0.70.14`,
# `FlowGuard 0.70.x is required`, `flowguard==0.70.14`) and the install tag are 0.70's; a minimum that 4.x meets
# ("requires FlowGuard 0.70.14 or newer") asks for nothing 4.x lacks and is not listed. A launcher may carry the
# interpreter's own options (`py -3.11 -m`, `python -X utf8 -m`, `python3 -I -m`). A capitalized `FlowGuard map` in
# backquotes with no subcommand is the map's name ("the `FlowGuard map` shows the owners"). A line that only names 0.70
# or its files (`.flowguard/models/**`, `flowguard_unit_runner.py` "belong to the earlier 0.70.x workflow") explains
# them and asks for nothing.
ERAS = {name: era for name, (era, _, _) in EARLIER_COMMANDS.items()}
LAUNCHER = r'\b(?:py|python[\d.]*)(?:\.exe)?\s+(?:-(?!m\b)[\w.]+(?:\s+(?!-)[\w.=]+)?\s+)*'
MAP_SUB = r'(?:scan|discover|show|find|digest|check|lint|impact|deps|confirm|models|verify)\b'
TARGET_SUB = r'(?:start|add|drop|check|promote)\b'
LEGACY_INSTRUCTION = re.compile(
    rf'(?P<command>(?:{LAUNCHER}-m\s+|`)(?i:flowguard)\s+(?:read|change|template|release|status|where|decide|draft'
    rf'|map(?:\s+{MAP_SUB})?|target(?:\s+{TARGET_SUB})?)\b'
    rf'|\bflowguard\s+(?:read|change|map\s+{MAP_SUB}|target\s+{TARGET_SUB})\b|\b(?i:map\s+(?:check|confirm))\b'
    rf'|`target\s+{TARGET_SUB})'
    rf'|(?P<launcher>{LAUNCHER}(?:-m\s+)?(?:[\w.-]+[/\\])*flowguard_unit_runner(?:\.py)?\b)'
    r'|(?P<install>@v0\.70\.\d+)'
    r'|(?P<requirement>\b(?i:requires?|needs?)\s+(?i:flowguard)\s+\**v?0\.70(?:\.\d+|\.x)?(?!\.\d)(?!\w)\**'
    r'(?!\s*(?:\+|(?i:or\s+(?:newer|later|higher|above))))'
    r'|\b(?i:flowguard)\s+\**v?0\.70(?:\.\d+|\.x)?\**\s+(?i:is\s+required)'
    r'|\b(?i:flowguard)(?:\[[\w,-]+\])?\s*[=~]=\s*v?0\.70(?:\.\d+)?)'
    r'|(?P<exception>\b(?i:current[- ]map\s+exception)\b)')


def _era(match):
    """The releases of FlowGuard that had what a `LEGACY_INSTRUCTION` match names: a command's (`ERAS`), else 0.70."""
    if not match['command']:
        return '0.70'
    after = re.search(r'(?i:flowguard)\s+(\w+)', match[0])
    return ERAS[(after[1] if after else match[0].strip('`').split()[0]).lower()]


def _legacy_instructions(content):
    """The lines of the AGENTS.md init writes (`content`, numbered as written) that name an earlier FlowGuard's command,
    launcher, install or required version (`LEGACY_INSTRUCTION`), each named in full with the releases that had it;
    the rules block init wrote is FlowGuard's own and is not read. A ban ("Do not run `flowguard change`") names the
    command too."""
    lines = []
    inside = False
    for number, line in enumerate(content.splitlines(), 1):
        inside = (inside or line.strip() == '<!-- flowguard:start -->') and line.strip() != '<!-- flowguard:end -->'
        if inside or line.strip() == '<!-- flowguard:end -->':
            continue
        eras = {}
        for match in LEGACY_INSTRUCTION.finditer(line):
            if match['command'] and re.fullmatch(r'`FlowGuard\s+map', match[0]):
                continue        # "the `FlowGuard map`": the name of the map, a noun, not 0.70's map command
            eras.setdefault(_era(match), {}).setdefault(match[0].strip('`'), None)
        if eras:
            named = ' and '.join(', '.join(f'`{name}`' for name in names) + f' from FlowGuard {era}' for era, names in eras.items())
            lines.append(f'AGENTS.md:{number} names {named}, which 4.x does not have ({line.strip()[:70]}): reword or delete it')
    return lines


def _check_legacy_instructions(content):
    """Refuse a pinned workflow before init writes. Ordinary historical text is still advisory."""
    visible = _rules_outside_fences(content)
    pinned = re.search(r'(?im)^[ \t]*(?:(?:[-*]|\d+[.)])[ \t]+)?Use[ \t]+FlowGuard[ \t]+\**0\.70\.\d+\b'
                       r'\**(?!\*)(?![ \t]*(?:\+|or[ \t]+(?:later|newer|higher|above)\b))', visible)
    install_line = r'(?i)\bflowguard(?:\[[\w,]+\])?[ \t]+@[ \t]+git\+\S+?@v0\.70\.\d+\b'
    install = re.search(install_line, visible)
    if not install:
        # The 0.70 template put the mandated installer in a fenced block.
        install = any(re.search(install_line, content[match.end():].split('\n## ', 1)[0])
                      for match in re.finditer(r'(?im)^##[ \t]+Engine and database guard[ \t]*\r?$', visible))
    workflow = any('flowguard' in match['body'].lower()
                   for match in LEGACY_SECTION.finditer(visible) for line in match['body'].splitlines()
                   for command in LEGACY_WORDS.finditer(line)
                   if not re.search(r"\b(?:do not|don't|never|must not|cannot|avoid)\b[^.;]*$", line[:command.start()], re.I))
    if pinned or install or workflow:
        raise ValueError('AGENTS.md still uses the FlowGuard 0.70 workflow. Run python -m flowguard init '
                         'with FlowGuard 7.x and review the changes before upgrading to 8.0.')


# The CI fragment init writes. A project pytest has tests of runs everything; one whose tests npm runs (TS/JS) runs the
# map checks, which pytest would not, against where its branch left the default branch: a CI checkout is a detached
# HEAD, whose task start is HEAD itself, so without --base it would compare nothing. The base is set on a line of its
# own: GitHub runs a bash step under -e, so a merge-base that fails (no origin/main) fails the step instead of
# giving check an empty --base.
CI_PYTEST = '''# Merge these steps into the project CI after installing FlowGuard.
# This step runs the project's whole pytest suite with the FlowGuard plugin; it replaces an existing python -m pytest step. To keep that step, add python -m flowguard check --static instead.
- uses: actions/checkout@v5
  with:
    fetch-depth: 0
- run: python -m flowguard check --all
'''
CI_STATIC = '''# Merge these steps into the project CI after installing FlowGuard.
# The base is where this branch left the default branch. If the default branch is not called main, replace main below.
- uses: actions/checkout@v5
  with:
    fetch-depth: 0
- run: |
    base=$(git merge-base HEAD "origin/${GITHUB_BASE_REF:-main}")
    python -m flowguard check --static --base "$base"
  shell: bash
'''


# The owner's repositories carry a level-one block whose commands 4.x no longer has.
OWNER_BLOCK = re.compile(r'^# FlowGuard rules for the project agent[ \t]*\r?\n.*?(?=^ {0,3}#{1,6}(?:[ \t]|\r?$)|^<!-- flowguard:start -->|\Z)',
                         re.M | re.S)
RULES_HEADING = re.compile(r'^## FlowGuard rules for the project agent\s*$', re.M)
RULES_SECTION = re.compile(r'^## FlowGuard rules for the project agent[ \t]*\r?\n.*?(?=^ {0,3}#{1,2}(?:[ \t]|\r?$)|\Z)', re.M | re.S)
RULES_END = re.compile(r'^ {0,3}<!-- flowguard:end -->[ \t]*(?=\r?$)', re.M)
INLINE_RULES_END = re.compile(r'<!-- flowguard:end -->[ \t]*(?=\r?$)', re.M)
RULES_FILES = ('AGENTS.md', 'CLAUDE.md')
CLAUDE_FILES = ('CLAUDE.md', '.claude/CLAUDE.md', 'CLAUDE.local.md')
CLAUDE_IMPORT_NOTICE = ('Claude Code may skip AGENTS.md by default -> '
                        'check that its project instructions import the shared file')
NO_RULES_BLOCK = 'no FlowGuard rules block: python -m flowguard init writes it, the sentinel and the CI step'


def _rules_outside_fences(content):
    """Hide fenced examples without moving the offsets of the surrounding Markdown."""
    if '```' not in content and '~~~' not in content:
        return content
    from .docs import _outside_fences
    lines = []
    for original, visible in zip(content.splitlines(keepends=True), _outside_fences(content)):
        size = len(original.rstrip('\r\n'))
        lines.append(original if visible else ' ' * size + original[size:])
    return ''.join(lines)


def _rules_end(content, offset):
    return INLINE_RULES_END.match(content, offset) or RULES_END.search(content, offset)


def _require_owner_outside_rules(content, start, stop):
    from . import docs
    if docs.OWNER_START in content:
        bounds = docs.owner_region_bounds('AGENTS.md', content)
        first = len((content[:start] + '.').splitlines())
        last = len((content[:stop - 1] + '.').splitlines())
        docs.require_disjoint_owner_region('AGENTS.md', bounds, first, last, 'shared rules block')


def _rules_rewritten(content, rules, newline, *, protect_owner=False):
    """(content, held): `content` with its FlowGuard rules block replaced by `rules`, as init writes AGENTS.md and
    CLAUDE.md, and whether it held one: the block between `<!-- flowguard:start -->` and `<!-- flowguard:end -->` (an
    owner's level-one block beside it is removed), a `## FlowGuard rules for the project agent` section or the
    owner's level-one block."""
    def replace(text, first, last, replacement):
        if protect_owner:
            _require_owner_outside_rules(text, first, last)
        return text[:first] + replacement + text[last:]

    visible = _rules_outside_fences(content)
    if start := RULES_START.search(visible):
        end = _rules_end(visible, start.end())
        if end is None or RULES_START.search(visible, start.end(), end.start()):
            name = 'AGENTS.md' if protect_owner else 'CLAUDE.md'
            raise ValueError(f'{name}: close the shared rules block with <!-- flowguard:end --> before running init')
        original = content
        updated = rules.rstrip('\r\n')
        content = replace(content, start.start(), end.end(), updated)
        if duplicate := OWNER_BLOCK.search(_rules_outside_fences(content)):
            if protect_owner:
                # Translate a duplicate after the refreshed block back to the original file's offsets.
                shift = len(content) - len(original) if duplicate.start() >= start.start() + len(updated) else 0
                _require_owner_outside_rules(original, duplicate.start() - shift, duplicate.end() - shift)
            content = content[:duplicate.start()] + content[duplicate.end():]
        return content, True
    if section := RULES_SECTION.search(visible):
        return replace(content, section.start(), section.end(), rules + newline), True
    if owner := OWNER_BLOCK.search(visible):
        separator = newline if owner.end() < len(content) else ''
        return replace(content, owner.start(), owner.end(), rules + separator), True
    return content, False


def _rules_text(path):
    """((text, bom, encoding), problem) of AGENTS.md or CLAUDE.md as init and the brief read them and init writes
    them back (`common.document_text`, the one route of a project document: a BOM selects UTF-8 or UTF-16, else
    UTF-8); (('', b'', 'utf-8'), '') for a file that does not exist; (None, problem) naming the file and the decoder's
    text when its bytes are no such text."""
    from flowguard.map.common import document_text
    if not path.is_file():
        return ('', b'', 'utf-8'), ''
    return document_text(path.name, path.read_bytes())


def _readable_rules(path):
    """(text, bom, encoding) of AGENTS.md or CLAUDE.md for init (`_rules_text`); raises ValueError with its problem
    when the file is no UTF-8 or UTF-16 text, so init stops there and says which file and why."""
    decoded, problem = _rules_text(path)
    if problem:
        raise ValueError(problem)
    return decoded


def _project_rules_file(cfg, name):
    """Read a present instruction file only inside this project."""
    path = cfg.root / name
    if path.is_file() and path.resolve().is_relative_to(cfg.root):
        return _rules_text(path)
    return None


def _project_rule_files(cfg):
    return {name: _project_rules_file(cfg, name) for name in RULES_FILES}


def _claude_import_notice(cfg, root_claude):
    from . import docs

    read_any = False
    for name in CLAUDE_FILES:
        document = root_claude if name == 'CLAUDE.md' else _project_rules_file(cfg, name)
        if document is None or document[0] is None:
            continue
        read_any = True
        if docs.imports_shared_agents(cfg.root, name, document[0][0]):
            return None
    return CLAUDE_IMPORT_NOTICE if read_any else None


def _rules_block(content):
    """The installed block's text, or None if none of init's forms is present."""
    visible = _rules_outside_fences(content)
    if start := RULES_START.search(visible):
        end = _rules_end(visible, start.end())
        return content[start.end():end.start()] if end else content[start.end():]
    if heading := RULES_HEADING.search(visible):
        return re.split(r'^ {0,3}#{1,2}(?:[ \t]|\r?$)', visible[heading.end():], maxsplit=1, flags=re.M)[0]
    owner = OWNER_BLOCK.search(visible)
    return content[owner.start():owner.end()] if owner else None


def _rule_differences(content):
    def numbered(text):
        return {int(number): line.rstrip('\r') for number, line in re.findall(r'^(\d+)\. (.+)$', text, flags=re.M)}
    now, expected = numbered(_rules_block(content) or ''), numbered(PROJECT_RULES)
    return [(number, now.get(number, ''), expected.get(number, ''))
            for number in sorted(now.keys() | expected.keys()) if now.get(number) != expected.get(number)]


def _partial_installation(cfg, *, instruction_files=None):
    pyproject = cfg.root / 'pyproject.toml'
    if pyproject.is_file() and 'flowguard' in tomllib.loads(pyproject.read_text(encoding='utf-8-sig')).get('tool', {}):
        return False
    if instruction_files is None:
        instruction_files = _project_rule_files(cfg)
    for document in instruction_files.values():
        if document is not None and (document[0] is None or _rules_block(document[0][0])):
            return False
    return _plugin_loaded(cfg)


def _show_init_preview(cfg, name, *, full=False, can_write=None):
    from . import docs, ledger
    from .differences import display
    can_write = can_write or docs.write_guard(cfg.root)
    path = cfg.root / name
    docs.require_write_path(cfg.root, path, can_write)
    words = _readable_rules(path)[0]
    lines = [f'show {name}', *ledger.citations(cfg, name, full=full, again=name)]
    for number, current, expected in _rule_differences(words):
        lines.extend([f'rule {number} differs', f'  current: {number}. {current or "(absent)"}',
                      f'  init: {number}. {expected or "(absent)"}'])
    lines.append(f'skill: v{__version__} .agents/skills/flowguard (flowguard-skill-{__version__}.zip)')
    display('\n'.join(lines))
    return init(cfg, preview=True, owner_advisory=name == 'AGENTS.md', can_write=can_write)


def _stale_rules(cfg, *, instruction_files=None):
    """Files with outdated FlowGuard blocks and the differing rule numbers, plus unreadable files."""
    from flowguard.map.common import normalize_newlines
    if instruction_files is None:
        instruction_files = _project_rule_files(cfg)
    stale, unreadable = {}, {}
    for name, document in instruction_files.items():
        if document is None:
            continue
        decoded, problem = document
        if problem:
            unreadable[name] = problem
            continue
        text = normalize_newlines(decoded[0].encode('utf-8')).decode('utf-8')
        visible = _rules_outside_fences(text)
        if start := RULES_START.search(visible):
            end = _rules_end(visible, start.end())
            outdated = end is None or text[start.start():end.end()] != PROJECT_RULES.rstrip('\n')
        else:
            outdated = RULES_HEADING.search(visible)
        if outdated or OWNER_BLOCK.search(visible):
            stale[name] = tuple(number for number, _, _ in _rule_differences(text))
    return stale, unreadable


def _sentinel_tree(path, text):
    """`ast.dump` of a sentinel's text, its docstring included: init compares syntax trees, never bytes, so the file a
    formatter rewrote is still the sentinel. A file that does not parse is a test of the project's own, which init
    names and leaves alone."""
    import ast
    try:
        return ast.dump(ast.parse(text))
    except SyntaxError as error:
        raise ValueError(f'{path}: an existing test needs merging with the intent sentinel; it does not parse: {error}') from error


def _ci_command_diff(fragment, generated, name):
    """Show the check and baseline commands that fresh initialization would choose."""
    from difflib import unified_diff

    def commands(text):
        return [line for line in text.splitlines()
                if not line.lstrip().startswith('#')
                and ('git merge-base ' in line or 'flowguard check' in line)]

    current = commands(fragment.read_text(encoding='utf-8-sig', errors='replace'))
    return list(unified_diff(current, commands(generated), fromfile=name, tofile=f'{name} (fresh installation)',
                             lineterm=''))


def init(cfg, *, preview=False, owner_advisory=True, can_write=None):
    from . import docs

    can_write = can_write or docs.write_guard(cfg.root)
    agents = cfg.root / 'AGENTS.md'
    docs.require_write_path(cfg.root, agents, can_write)
    content, bom, encoding = _readable_rules(agents)
    docs.owner_region_bounds(agents.name, content)
    newline = docs.line_ending(content)
    region, _ = docs.owner_region(cfg, newline=newline)
    claude = cfg.root / 'CLAUDE.md'
    refresh_claude = can_write(claude) and claude.is_file()
    claude_document = _project_rules_file(cfg, claude.name) if owner_advisory or refresh_claude else None
    if owner_advisory:
        size = len(region.encode(encoding))
        if size > 4096:
            print(f"the owner's rules for every task take {size} bytes of AGENTS.md: "
                  'keep every_task for rules every task needs')
        if notice := _claude_import_notice(cfg, claude_document):
            print(notice)
    planned = []

    def write(path, content, **options):
        docs.require_write_path(cfg.root, path, can_write)
        if preview:
            planned.append(path.relative_to(cfg.root).as_posix())
        else:
            path.write_text(content, **options)

    def remove(path):
        docs.require_write_path(cfg.root, path, can_write)
        if preview:
            planned.append(cfg.rel(path) + ' (remove generated registration)')
        else:
            path.unlink()

    pyproject = cfg.root / 'pyproject.toml'
    fragment = cfg.root / '.flowguard/ci.yml'
    sentinel = cfg.root / 'tests/test_flowguard_intent.py'
    docs.require_write_path(cfg.root, pyproject, can_write)
    if not cfg.intent.is_dir():
        docs.require_write_path(cfg.root, cfg.intent, can_write, directory=True)
    text = pyproject.read_bytes().decode('utf-8') if pyproject.is_file() else ''
    held_fragment = fragment.is_file()
    write_fragment = not held_fragment and not _plugin_loaded(cfg)
    if '[tool.flowguard]' not in text:
        ending = '\r\n' if '\r\n' in text else '\n'
        text = text.rstrip() + ending * 2 + '[tool.flowguard]' + ending
    held_sentinel = _sentinel_tree(sentinel, sentinel.read_text(encoding='utf-8')) if sentinel.exists() else None
    if held_sentinel is not None and held_sentinel not in {_sentinel_tree(sentinel, known) for known in (SENTINEL, *EARLIER_SENTINELS)}:
        raise ValueError(f'{sentinel}: an existing test needs merging with the intent sentinel')
    from .deps import npm_packages, static_only
    packages = npm_packages(cfg.root)
    # Plan both AGENTS.md regions before creating test wiring, caches or directories.
    rules = PROJECT_RULES.replace('\n', newline)
    rewritten, held = _rules_rewritten(content, rules, newline, protect_owner=True)
    _check_legacy_instructions(content)
    content = rewritten
    if not held:
        gap = 0 if not content or content.endswith(newline * 2) else 1 if content.endswith(newline) else 2
        content += newline * gap + rules
    content, _ = docs.replace_owner_region(content, region, docs.owner_region_bounds(agents.name, content))
    claude_update = None
    if refresh_claude and claude_document is not None:
        decoded, problem = claude_document
        if problem:
            raise ValueError(problem)
        instructions, claude_bom, claude_encoding = decoded
        ending = '\r\n' if '\r\n' in instructions else '\n'
        rewritten, held = _rules_rewritten(instructions, PROJECT_RULES.replace('\n', ending), ending)
        if held and rewritten != instructions:
            claude_update = claude_bom + rewritten.encode(claude_encoding)
    if packages or held_sentinel is None:
        docs.cache_write_paths(cfg, can_write)
    if write_fragment:
        docs.require_write_path(cfg.root, fragment, can_write)
    if held_sentinel != _sentinel_tree(sentinel, SENTINEL):
        docs.require_write_path(cfg.root, sentinel, can_write)
    if not preview:
        cfg.intent.mkdir(parents=True, exist_ok=True)
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        fragment.parent.mkdir(parents=True, exist_ok=True)
    text = _register_plugin(cfg, text, write=write, remove=remove)
    write(pyproject, text, encoding='utf-8', newline='')
    if held_sentinel != _sentinel_tree(sentinel, SENTINEL):
        write(sentinel, SENTINEL, encoding='utf-8')
    elif preview:
        planned.append(cfg.rel(sentinel) + ' (existing sentinel)')
    if write_fragment:
        write(fragment, CI_STATIC if static_only(cfg) else CI_PYTEST, encoding='utf-8')
    elif held_fragment:
        name = fragment.relative_to(cfg.root).as_posix()
        print(f'Kept existing {name}.')
        static = static_only(cfg)
        delta = _ci_command_diff(fragment, CI_STATIC if static else CI_PYTEST, name)
        if delta and preview:
            print(f'Edit {name} to adopt the commands shown for a fresh installation.')
            print('\n'.join(delta))
        elif delta:
            proposal = 'a static check against the default branch merge base' if static else 'the full pytest suite'
            print(f'A fresh CI fragment would run {proposal}. '
                  f'Use python -m flowguard show AGENTS.md to review the command changes before editing {name}.')
    else:
        print('CI fragment not written: pytest already loads the plugin')
    if preview:
        planned.append(cfg.rel(agents))
    else:
        agents.write_bytes(bom + content.encode(encoding))
    notes = _legacy_instructions(content)
    if claude_update is not None:
        if preview:
            planned.append(cfg.rel(claude))
        else:
            claude.write_bytes(claude_update)
        notes.append('CLAUDE.md: its FlowGuard rules block is rewritten')
    if not preview:
        print('Initialized intent sentinel, pytest plugin' + (', CI fragment' if write_fragment else '') +
              '. AGENTS.md contains seven instructions for the coding AI.')
        for line in [*notes, *_legacy_binding_lines(cfg, text)]:
            print(line)
    if packages:
        # The generated npm files find this interpreter here; the cache is git-ignored and stays on this machine.
        from flowguard.map.common import cache_dir
        if not preview:
            cache_dir(cfg.root)
        write(cfg.root / RECORDED_PYTHON, sys.executable, encoding='utf-8')
    for package in packages:
        note = _npm_check(cfg, package, write=write)
        if not preview:
            print(note)
    if not preview and held_sentinel is None:
        for line in _baseline_preview(cfg, cache.session_baseline(cfg)):
            print(line)
    if preview:
        print('init paths:')
        for path in dict.fromkeys(planned):
            print('  ' + path)
    return 0


def _plugin_loaded(cfg, graph=None, *, require_wiring=False):
    """Whether pytest's configuration or a mapped conftest.py loads the FlowGuard plugin."""
    from .pytest_bootstrap import MARKER

    conftest = cfg.root / 'conftest.py'
    marked = (cfg.root / MARKER).is_file() and conftest.is_file()
    if marked and not require_wiring:
        return True
    options = _pytest_addopts(cfg.root)
    parts = shlex.split(options) if isinstance(options, str) else options
    if require_wiring:
        parts = [*(parts if isinstance(parts, list) else ()), *shlex.split(os.environ.get('PYTEST_ADDOPTS', ''))]
        if any(part == '-pno:flowguard.intent.plugin' for part in parts) or \
                any(option == '-p' and value == 'no:flowguard.intent.plugin' for option, value in zip(parts, parts[1:])):
            return False
        if marked and _optional_conftest(cfg) in conftest.read_text(encoding='utf-8-sig'):
            return True
        # Only repository-root conftest registration applies regardless of the test selection.
        if conftest.is_file() and _conftest_plugin(_conftest_registration(
                conftest, conftest.read_text(encoding='utf-8-sig'))):
            return True
        return isinstance(parts, list) and _has_flowguard_plugin_option(parts)
    if isinstance(parts, list) and _has_flowguard_plugin_option(parts):
        return True
    from ..structure.store import mapped
    files = [node['file'] for node in graph.nodes(kind='module') if node['file']] if graph is not None else \
        mapped(cfg.root, sorted(path for path in git_files(cfg.root) if path.rpartition('/')[2] == 'conftest.py'))
    paths = [cfg.root / path for path in files if path.rpartition('/')[2] == 'conftest.py']
    return any(_conftest_plugin(_conftest_registration(path, path.read_text(encoding='utf-8-sig')))
               for path in paths if path.is_file())


def ledger(cfg, operation):
    """`ledger init` records the existing fallbacks as legacy; `ledger check` lists every difference."""
    from . import ledger as fallbacks
    if operation == 'init':
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            report = fallbacks.init(cfg, graph)
            loaded = _plugin_loaded(cfg, graph)
        if not loaded:
            report.append('pytest does not load the FlowGuard plugin yet, so ordinary tests cannot report the ledger: '
                          'run python -m flowguard init')
        print('\n'.join(report))
        return 0
    from . import signals, sources
    # A recorded task start this repository lacks compares nothing (`cache.task_start`); the check says so first,
    # with the next step, as the title of pytest, `check` and `check --static` does.
    commit, kind = cache.task_baseline(cfg)
    missing = [signals.missing_start(commit)] if kind == 'missing' else []
    baseline = None if missing else commit
    gaps = []
    if baseline and sources.catalog_files(cfg):
        from .owners import Change
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            result = (fallbacks.evaluate(cfg, graph, baseline=baseline) if fallbacks.path(cfg).is_file()
                      else fallbacks.absent(cfg, baseline))
            current, old = sources.linked_catalog(cfg, graph, sources.catalog(cfg), change=Change(cfg, graph, baseline),
                                                  previous=sources.catalog(cfg, baseline))
            changes = sources.catalog_changes(cfg, baseline, before=old, current=current, graph=graph)
            gaps = [f'not checked: rule links in {file}: {reason}' for file, reason in current.unknown_links.items()]
    else:
        result = _ledger_result(cfg, baseline)
        changes = sources.catalog_changes(cfg, baseline)
    changes = fallbacks.loosened_lines(result) + changes
    notices = list(signals.render_record_changes(changes, details='run check --static, then show --last'))
    unchecked = [*gaps, *('not checked: ' + line for line in result.grey)]
    if not result.present and not result.red:
        print('\n'.join([*missing, *unchecked,
                         f'FlowGuard ledger: no {fallbacks.LEDGER}; python -m flowguard ledger init starts one from the current code.',
                         *notices]))
        return 0
    print('\n'.join([*missing, fallbacks.summary(result), *fallbacks.lines(result), *unchecked, *notices,
                     *fallbacks.handler_report(cfg)]))
    return int(bool(result.red or result.sections))


def _ledger_result(cfg, baseline):
    """The ledger compared with the current map without running tests (only its deletion when there is none),
    against `baseline` (`owners.baseline`: an explicit `--base`, else the task baseline)."""
    from . import ledger as fallbacks
    if not fallbacks.path(cfg).is_file():
        return fallbacks.absent(cfg, baseline)
    with closing(build(cfg.root, roots=cfg.roots)) as graph:
        return fallbacks.evaluate(cfg, graph, baseline=baseline)


def _input_bytes(name):
    """The bytes of a file argument, or of stdin for `-`."""
    return sys.stdin.buffer.read() if name == '-' else Path(name).read_bytes()


def _input_name(name):
    """How a refusal names a file argument (`-`: stdin)."""
    return 'stdin' if name == '-' else name


def _request_looks_structured(text):
    """A heading, table row, or three inline spans outside code samples."""
    from .docs import HEADING, _outside_fences

    spans = 0
    widths = []
    for raw in [*_outside_fences(text), '']:
        line = '' if raw.startswith(('    ', '\t')) else raw.strip()
        if HEADING.match(line):
            return True
        if '|' in line:
            cells = [cell.strip() for cell in line.strip('|').split('|')]
            if len(cells) >= 2 and (line.startswith('|') and line.endswith('|')
                                    or all(re.fullmatch(r':?-+:?', cell) for cell in cells)):
                return True
        if line:
            widths.extend(len(m[0]) for m in re.finditer(r'`+', line) if not m.start() or line[m.start() - 1] != '\\')
        elif widths:
            # Pair whole backtick runs inside a paragraph. Never retry each suffix of an unmatched run.
            remaining, opened = Counter(widths), 0
            for width in widths:
                remaining[width] -= 1
                if opened == width:
                    spans += 1
                    if spans == 3:
                        return True
                    opened = 0
                elif not opened and remaining[width]:
                    opened = width
            widths.clear()
    return False


def _request_format_warning(item, raw):
    """Formatting is a reason to check attribution. It does not establish authorship."""
    if item.get('reply') != 'selected' and _request_looks_structured(_stored_text(item['id'], raw)):
        print(f'warning: verify the author of {item["id"]} before citing it. '
              "A forwarded AI draft can have this formatting. Only store the owner's own words.")


def requests(cfg, options):
    if options.operation == 'add' and options.offer is None and (options.picked or options.selected):
        raise MapError('choice_offer_missing: --picked and --selected record the owner\'s pick among options you '
                       'offered; pass those options with --offer FILE, byte for byte as they saw them')
    if options.operation == 'add' and options.offer is not None:
        if not options.picked:
            raise MapError('choice_picked_missing: --offer needs --picked TEXT, the whole text of the option the owner '
                           'picked as the offer spells it (once for each option they picked)')
        if options.offer == '-' and options.file == '-':
            raise MapError('choice_offer_stdin: the reply and the offer cannot both come from stdin; pass the offer '
                           'as a file')
        raw = _input_bytes(options.file)
        item = store_choice(cfg.root, raw, _input_bytes(options.offer), options.picked,
                            identifier=options.identifier, selected=options.selected, supersedes=options.supersedes,
                            name=_input_name(options.file), offer_name=_input_name(options.offer))
        # A selected answer is what the interface returned for their pick, no reply of their own.
        reply = 'the answer selected' if item['reply'] == 'selected' else "the owner's reply"
        print(f'stored {item["id"]} (choice: {reply} {item["bytes"]} bytes, the agent\'s options '
              f'{item["offer"]["bytes"]} bytes, {len(item["picked"])} picked; sha {item["sha256"][:12]})')
        _request_format_warning(item, raw)
        from .differences import display
        display(f'if this choice sets a continuing rule, add it to .flowguard/rules.toml: [rule.<id>] text = "..." '
                f'source = \'{item["id"]} picked "<words of the picked option>"\''
                + (f' or \'{item["id"]} "<their exact words>"\'' if item['reply'] == 'typed' else ''))
    elif options.operation == 'add':
        raw = _input_bytes(options.file)
        item = store_request(cfg.root, raw, identifier=options.identifier, supersedes=options.supersedes,
                             name=_input_name(options.file))
        print(f'stored {item["id"]} ({item["kind"]}, sha {item["sha256"][:12]}, {item["bytes"]} bytes)')
        _request_format_warning(item, raw)
        if item['bytes'] < 40:
            print(f'{item["id"]} holds {item["bytes"]} bytes; without --offer the archive does not keep the options '
                  'it answers (req add REPLY --offer FILE --picked TEXT stores them)')
        from .differences import display
        display(f'if these words set a continuing rule, add it to .flowguard/rules.toml: [rule.<id>] text = "..." '
                f'source = \'{item["id"]} "<exact words>"\'')
    elif options.operation == 'retire':
        retire_request(cfg.root, options.identifier, note=options.note)
        print(f'retired {options.identifier}: not the owner\'s words')
    else:
        items = owner_words(cfg.root)['rows']
        sources = Counter('unverifiable here' if item['unverified'] else item['protection']
                          for item in items if item['protection'] or item['unverified'])
        counts = ', '.join(f'{count} {source}' for source, count in sorted(sources.items()))
        print(f'requests: {len(items)}' + (f' ({counts})' if counts else '') + '; show ID for the stored words')
        for location in request_checkout_lines(cfg.root):
            print(f'  {location}')
        for item in items:
            state = 'retired' if item.get('retired') else 'stored'
            if item.get('invalid') or item.get('edited'):
                state = item.get('invalid') or item.get('edited')
            else:
                if item['superseded_by']:
                    state = ('retired, ' if item['retired'] else '') + 'superseded by ' + ', '.join(item['superseded_by'])
                if item['supersedes']:
                    state += ' (supersedes ' + ', '.join(item['supersedes']) + ')'
                if item['retire_note']:
                    state += (' (' + item['retire_note'] + ')' if item['retired'] else '; ' + item['retire_note'])
                if item['unverified']:
                    reason = item['protection_unavailable']
                    if reason == NO_ORIGINAL_FACT:
                        reason = 'no first commit, receipt or release snapshot'
                    state += f', unverifiable here: {reason}'
                elif item['protection']:
                    state += f' ({item["protection"]})'
                if item['kind'] == 'choice':
                    state += (f' ({len(item["picked"])} picked; '
                              + ('selected with no words of their own)' if item['reply'] == 'selected' else 'their reply typed)'))
                for notice in item['notices']:
                    state += f'; {notice}'
            print(f'  {item["id"]} {item["kind"] or "unverified"} {item["received"]} {state}')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = None
    if '--root' in argv:
        at = argv.index('--root')
        if at + 1 == len(argv):
            raise SystemExit('--root needs a project directory')
        root = argv[at + 1]
        del argv[at:at + 2]
    parser = argparse.ArgumentParser(prog='flowguard')
    parser.add_argument('--version', action='version', version=__version__)
    commands = parser.add_subparsers(dest='command', metavar='{' + ','.join(COMMANDS) + '}')
    def add_parser(name):
        return commands.add_parser(name, **({'help': COMMANDS[name]} if name in COMMANDS else {}))
    show_parser = add_parser('show')
    show_parser.add_argument('query', nargs='?', help='A name or source path, such as src/schema.prisma:Model.field '
                             'to query a field at a file')
    show_parser.add_argument('--draft', action=_RemovedOption, what='show --draft', replacement='python -m flowguard show NAME')
    show_parser.add_argument('--gaps', action=_RemovedOption, what='show --gaps', replacement='python -m flowguard show NAME')
    show_parser.add_argument('--full', action='store_true', help='Include decision sites and full candidate metadata')
    show_parser.add_argument('--last', action='store_true', help='Every line of the last run, with its details')
    check_parser = add_parser('check')
    check_parser.add_argument('--all', action='store_true')
    check_parser.add_argument('--deep', action=_RemovedOption, nargs=0, what='check --deep', release='8.0',
                              replacement='check --all runs every check that remains')
    check_parser.add_argument('--since', action=_RemovedOption, what='check --since',
                              replacement='python -m flowguard check --base REV')
    check_parser.add_argument('--base', type=cache.base_commit,
                              help='Compare behavior with this commit instead of the remembered session baseline')
    check_parser.add_argument('--static', action='store_true',
                              help='Map checks only, without pytest (any language FlowGuard reads, e.g. TS/JS, Prisma, SQL)')
    check_parser.add_argument('--leads', action=_RemovedOption, nargs=0, what='check --leads',
                              replacement='python -m flowguard show --last')
    add_parser('init')
    add_parser('new-task').add_argument('task', nargs='?', metavar='-',
                                        help='Read the task verbatim from UTF-8 stdin to order rules in this brief only')
    add_parser('docs')
    known_parser = add_parser('known')
    known_operations = known_parser.add_subparsers(dest='operation', required=True)
    known_add = known_operations.add_parser('add', help="Append one entry; its sites are the places of the last run's lines of FINDING")
    known_add.add_argument('finding', help="a finding's name as show --last lists it, or - for a matter no check finds")
    from .sources import ACTS
    known_add.add_argument('--act', required=True, choices=ACTS)
    known_add.add_argument('--why', required=True, help='what the matter is')
    known_add.add_argument('--evidence', default='', help='review evidence (with --act reviewed)')
    known_add.add_argument('--ask', default='', help='the question for the owner (with --act ask)')
    known_add.add_argument('--id', dest='identifier', default='', help="the entry's id; the finding's name by default")
    known_add.add_argument('--site', action='append', default=[], help='path:symbol, instead of the finding\'s places')
    ledger_parser = add_parser('ledger')
    ledger_operations = ledger_parser.add_subparsers(dest='operation', required=True)
    ledger_operations.add_parser('init', help='Record every existing fallback as legacy')
    ledger_operations.add_parser('check', help='List every difference between the ledger and the code')
    req_parser = add_parser('req')
    operations = req_parser.add_subparsers(dest='operation', required=True)
    add = operations.add_parser('add')
    add.add_argument('file')
    add.add_argument('--id', dest='identifier')
    add.add_argument('--kind', action=_KindOption, what='req add --kind {value}',
                     replacement='python -m flowguard req add FILE --id R<n>')
    add.add_argument('--supersedes', action='append', default=[])
    add.add_argument('--offer', metavar='FILE', help="the options you offered the owner, byte for byte: FILE is their reply, "
                     "stored with the options as your words")
    add.add_argument('--picked', action='append', default=[], metavar='TEXT',
                     help='with --offer: the whole text of an option they picked, as the offer spells it (once for each)')
    add.add_argument('--selected', action='store_true',
                     help='with --offer: they picked without typing; FILE is the answer as the interface returned it')
    operations.add_parser('list')
    retire = operations.add_parser('retire')
    retire.add_argument('identifier')
    retire.add_argument('--not-owner', action='store_true', required=True)
    retire.add_argument('--note')
    try:
        if argv and argv[0] in REMOVED_COMMANDS:
            raise Removed(REMOVED_COMMANDS[argv[0]], NEW_COMMANDS)
        if argv and argv[0] in EARLIER_COMMANDS:
            _, release, replacement = EARLIER_COMMANDS[argv[0]]
            raise Removed(argv[0], replacement, release)
        if argv[:1] == ['new-task']:
            # Do not echo task text accidentally passed as an argument in the parser's error.
            options, extra = parser.parse_known_args(argv)
            if extra or options.task not in (None, '-'):
                parser.error('new-task: pass - and send the UTF-8 task on stdin')
        else:
            options = parser.parse_args(argv)
        command = 'check --static' if options.command == 'check' and options.static else options.command
        with command_steps(command):
            with timed_step('configuration'):
                cfg = load_config(root or find_root())
            if options.command == 'show':
                return show(cfg, options.query, full=options.full, last=options.last)
            if options.command == 'check' and options.static:
                with git_read_scope(cfg.root):
                    return static_check(cfg, everything=options.all, base=options.base)
            if options.command == 'check':
                return check(cfg, everything=options.all, base=options.base)
            if options.command == 'init':
                return init(cfg)
            if options.command == 'docs':
                return write_docs(cfg)
            if options.command == 'known':
                return add_known_entry(cfg, options)
            if options.command == 'ledger':
                return ledger(cfg, options.operation)
            if options.command == 'req':
                return requests(cfg, options)
            if options.command == 'new-task':
                task = _input_bytes(options.task).decode('utf-8') if options.task else ''
                with git_read_scope(cfg.root):
                    return screen(cfg, new_task=True, task=task)
            return screen(cfg)
    except ClosedOutputPipe:
        raise               # The command entry exits quietly when the consumer closes stdout.
    except (ValueError, MapError, OSError) as error:
        if isinstance(error, RemovedConfigKey) and (options.command == 'check' or
                                                   (options.command == 'ledger' and options.operation == 'check')):
            from . import signals
            text, _, step = str(error).partition(' -> ')
            line = signals.Line('red', 'input:pyproject.toml', text=text, step=step, family='input')
            heading = f'FlowGuard {signals.version()} (configuration refused): 1 red; checks did not run'
            _show_signals(signals.render_block((line,), title=heading), 1)
            return 1
        print(f'flowguard: {error}', file=sys.stderr)
        return 2
