"""Saved-run details and brief summaries, using the existing intent receipts."""
from __future__ import annotations

import json
import os
import time

from . import cache


def _rule_colour(item, result):
    if item.get('superseded_by'):
        return 'superseded'
    values = list(result.get('items', {}).values())
    if not values:
        return 'grey'
    if any(value.get('verdict') == 'red' for value in values):
        return 'red'
    if any(value.get('verdict') == 'grey' for value in values):
        return 'grey'
    return 'green*' if any(value.get('provisional') for value in values) else 'green'


BRIEF_WIDTH = 200
# The findings whose red is judged against the task's baseline: after new-task they are before, unless a file of
# theirs is still dirty. Intent, test and input reds stay red under any baseline (D3, D4).
BASELINE_FAMILIES = frozenset({'pair', 'writer', 'values', 'same', 'changed-alone', 'source', 'ledger'})


def _brief_suffix(more, tail):
    return f'; +{more} more: python -m flowguard show rules{tail}' if more else tail


def _brief_line(text, more=0, tail='', *, before_suffix=''):
    """A rule or known line of the brief or of `show`: at most BRIEF_WIDTH characters with `tail` (show's place to
    read the whole entry) kept whole; in the brief the last of its kind ends with the count of the entries `show
    rules` lists besides."""
    if more:
        text = text.removesuffix('.')
    tail = before_suffix + _brief_suffix(more, tail)
    width = BRIEF_WIDTH - len(tail)
    return (text if len(text) <= width else text[:width - 3] + '...') + tail


def _rule_line(said, more=0, tail='', *, pointer=False, every_task=False, tentative=False):
    """A rules.toml rule's line in the brief (`more` and `tail` as `_brief_line`) and, with `pointer`, in `show NAME`,
    where it ends with the command that shows the whole entry. One formatter names whose words its text is
    (`sources.Wording.heading`): the owner's own words are quoted whole, and where they do not fit the line says where to
    read them instead, never a cut quote (a cut can invert them)."""
    name = f'rule.{said.rule.id}'
    delivery = ' (every task, not in AGENTS.md yet)' if every_task else ' (may apply)' if tentative else ''
    command = f'python -m flowguard show {name}'
    catalog = 'python -m flowguard show rules --full'
    available = BRIEF_WIDTH - len(_brief_suffix(more, tail))
    show = f' ({command})' if pointer else ''
    if said.holds is False:
        delivery = ''
        from .sources import ORIGINAL_UNVERIFIED
        status = f'; {ORIGINAL_UNVERIFIED}' if said.unverified else ' does not hold'
        if said.retire_unverified:
            status = '; ' + said.source_problem()
        origin = said.source.rids[0] if said.source.rids else said.source.path
        notice = f' (source {origin}{status})'
        show = f' ({command})'
        if len(name + delivery + notice + show) > available:
            show = f' ({catalog})'
        if len('rule....' + delivery + notice + show) > available:
            notice = f' (source{status})'
        room = available - len(delivery + notice + show)
        if len(name) > room:
            name = name[:room - 3] + '...'
        return _brief_line(name + delivery + notice, more, tail + show)
    if said.request_quote:
        text = f'{said.heading(name + delivery)} "{said.rule.text}"'
        if len(text) + len(show) <= available and len(text.splitlines()) == 1:
            return _brief_line(text, more, tail + show)
        quote_pointer = f' (quote: {command})'
        notice = f': {said.quote_notice()}'
        short_notice = f': {said.quote_notice(include_id=False)}'
        room = available - len('rule....') - len(delivery)
        if len(quote_pointer) + len(short_notice) > room:
            quote_pointer = f' (quote: {catalog})'
        if len(quote_pointer) + len(notice) > room:
            notice = short_notice
        name_width = available - len(notice) - len(quote_pointer) - len(delivery)
        if len(name) > name_width:
            name = name[:name_width - 3] + '...'
        return _brief_line(name + delivery + notice, more, quote_pointer + tail)

    label_width = len(said.heading(delivery))
    if len(show) + len('rule.... ...') + label_width > available:
        show = f' ({catalog})'
    name_width = available - len(show) - label_width - len(' ...')
    if len(name) > name_width and not show:
        show = f' ({catalog})'
        name_width -= len(show)
    if len(name) > name_width:
        name = name[:name_width - 3] + '...'
    text = ' '.join(said.rule.text.splitlines())
    return _brief_line(f'{said.heading(name + delivery)} {text}', more, tail + show)


KNOWN_ORDER = {'ask': 0, 'fix': 2, 'leave': 3, 'ignore': 4, 'reviewed': 5}
KNOWN_WORDS = {'fix': 'to fix when its code changes', 'leave': 'left as it is', 'ignore': 'ignored, not reported',
               'reviewed': 'structural review recorded'}


def _known_order(entries):
    """known.toml entries in the order the brief and `show` list them: questions not asked yet, asked ones, fix,
    leave, then ignore (which the brief leaves out); file order within each act."""
    return sorted(entries, key=lambda entry: 1 if entry.act == 'ask' and entry.asked else KNOWN_ORDER[entry.act])


def _known_brief(entry, runs=()):
    """The words of a known.toml entry, one line in the brief and in `show`."""
    if entry.act == 'ask':
        return (f'known.{entry.id}: asked the owner on {entry.asked}, no answer yet: {entry.ask}' if entry.asked
                else f'known.{entry.id}: open question for the owner: {entry.ask}')
    words = KNOWN_WORDS[entry.act]
    if entry.finding and _finding_state(runs, entry) == 'not found in the last run (known fixed?)':
        words += '; not found in the last run'
    return f'known.{entry.id}: {words}: {entry.why}'


def _brief_reds(cfg, data):
    """(reds, failed) the last checks left that no baseline moves, the one source of the brief's counts of them and of
    the list `show --last` gives. `reds` maps where each was read to its messages, one per message: `files` the load
    errors the static scan finds in the intent files now, `results` the red intent results of the last complete
    collection (a load error the scan also finds is counted there, once), `attempt` a failed verification of the
    last pytest attempt. A run that collected only part of the intent items is no red (`_selected`). `failed` are the
    failed tests of pytest's scope as (test id, reading), each reading the outcome of the last run that ran its
    test, the most recent first (an ordinary failed test is no red)."""
    from .deps import test_scope
    summary, attempt = data['summary'], data['attempt'] or {}
    result_rules = set()
    results = [f'load {message}' for result in data['results'].values() for value in result['items'].values()
               if value.get('kind') == 'load' for message in value.get('red', [])]
    for rid, item in summary['rules'].items():
        result = data['results'].get(rid, {})
        if _rule_colour(item, result) == 'red':        # a red colour has items
            result_rules.add(rid)
            messages = [message for value in result['items'].values() for message in value.get('red', [])]
            results.extend(f'{rid}: {message}' for message in messages or ['reported red'])
    results = list(dict.fromkeys(results))
    files = [red for red in dict.fromkeys(f'load {error["file"]}:{error["line"]}: {error["msg"]}' for error in summary['errors'])
             if red not in results]
    reds = dict(files=files, results=results, result_rules=result_rules,
                attempt=list(dict.fromkeys('verification: ' + message for message in attempt.get('errors', []))))
    in_scope = test_scope(cfg)
    failed = sorted(((test, reading) for test, reading in data['tests'].items()
                     if reading['outcome'] == 'failed' and in_scope(test.partition('::')[0])),
                    key=lambda item: (-item[1]['stamp'], item[0]))
    return reds, failed


def _selected(data):
    """The fact `show --last` states when the last pytest run stored no intent results (it selected part of the
    intent items, its sentinel failed or did not run, or its verification failed), '' otherwise: `the last pytest run
    selected 0 of 3 intent items; the intent results are those of the complete collection at 2026-11-23 12:54:36`."""
    attempt, collection = data['attempt'] or {}, data['collection'] or {}
    if not attempt.get('declared') or attempt.get('stamp') == collection.get('stamp'):
        return ''
    stored = (f'the intent results are those of the complete collection at {_when(collection["stamp"])}'
              if collection.get('stamp') else 'no complete collection is recorded')
    return f'the last pytest run selected {attempt["selected"]} of {attempt["declared"]} intent items; {stored}'


def _dirty(cfg):
    """The files of the working tree that differ from HEAD, untracked ones too."""
    from flowguard.map.common import git_run
    listed = git_run(cfg.root, 'diff', '--name-only', '-z', '--relative', 'HEAD', '--').stdout
    listed += git_run(cfg.root, 'ls-files', '--others', '--exclude-standard', '-z').stdout
    return {os.fsdecode(name) for name in listed.split(b'\0') if name}


def _recounted(cfg, line, stamp, collection, result_rules):
    """Is this red of the last run one the brief counts from where it is read now: an intent rule's or a test's
    (the intent cache and the test readings, `_brief_reds`), or an input problem of an intent file or a catalog file
    (the static scan and `sources.catalog`)? A rule red from a newer run is counted here unless the complete intent
    collection already holds a red for the rule. `check`'s own red that pytest failed with no finding to say why
    (`test:pytest`) is no test's reading: it counts as a red of that run."""
    from .signals import family_of
    from .sources import CATALOG_FILES
    family = family_of(line['name'])
    if family == 'rule':
        covered = (collection or {}).get('stamp')
        return (covered is not None and stamp is not None and covered >= stamp
                or line['name'].partition(':')[2] in result_rules)
    if family == 'test' and line['name'] != 'test:pytest':
        return True
    intent = cfg.rel(cfg.intent)
    files = [place.rpartition(':')[0] for place in line['places']]
    return family in ('input', '') and bool(files) and all(
        file in CATALOG_FILES or file == intent or file.startswith(intent + '/') for file in files)


def _package(run):
    """The folder of a vitest slot's package as the lines name it (`web/`), '' for the repository's top folder, for the
    `repo` slot and for a vitest run 5.0 recorded without its package."""
    scope = run['scope']
    folder = scope.partition(':')[2] if scope.startswith((cache.VITEST, cache.VITEST_PARTIAL)) else ''
    return '' if folder in ('', '.') else folder + '/'


def _slot_label(run):
    """What the brief calls a slot's last run: a vitest package's by its folder (`web/`, `vitest` for the top folder), the
    other slots by their run (`pytest`, `check`, `check --static`)."""
    scope = run['scope']
    if scope == cache.PARTIAL:
        return 'partial pytest'
    package = _package(run)
    if scope.startswith(cache.VITEST_PARTIAL):
        return f'partial vitest {package}'.rstrip()
    return package or run['run']


def _ledger_red(line):
    return line['kind'] == 'red' and line['name'].startswith(('ledger:', 'ledger-section:'))


def _past_static_ledger(runs, baseline):
    if baseline is None:
        return None
    return next((run for run in runs if run['scope'] == cache.STATIC and run['baseline'] not in (None, baseline)
                 and any(map(_ledger_red, run['lines']))), None)


def _past_ledger_tail(run, current):
    """The saved static result and, if available, the ledger proof from this task's preview."""
    if run is None:
        return ''
    when = f' at {_when(run["stamp"])}' if run['stamp'] is not None else ''
    count = sum(map(_ledger_red, run['lines']))
    saved = f'last saved check --static{when}: {count} ledger red'
    if current is None or not current.present:
        return saved + '; check the current ledger with python -m flowguard ledger check'
    before = f', {len(current.before)} before' if current.before else ''
    return (f'{saved}; current ledger recheck: {len(current.red) + len(current.sections)} red{before}, '
            f'{len(current.grey)} unverified; python -m flowguard show --last has the saved result')


def _last_reds(cfg, baseline, runs, collection, result_rules, *, past_ledger=None):
    """(now before, {slot label: still red}) of the reds of each slot's last run (`cache.read_runs`), newest first, but
    those the brief counts where they are read now (`_recounted`). Count a finding member at its newest appearance.
    When a slot's run compared with another commit than
    `baseline` (new-task has moved it since), a red of a baseline-judged family whose places' files are all clean
    against HEAD is before now (D26); one that names no place, one with a dirty file and every red of another family
    still count. A saved standalone ledger result against an older baseline is described separately as history."""
    from .signals import family_of
    before, still, dirty = 0, {}, None
    seen = set()
    for run in runs:
        reds = []
        for line in run['lines']:
            if line['kind'] != 'red' or _recounted(cfg, line, run['stamp'], collection, result_rules):
                continue
            if run is past_ledger and _ledger_red(line):
                continue
            key = (line['name'], line['function']) if line['name'] else ('', line['text'])
            if key not in seen:
                seen.add(key)
                reds.append(line)
        judged = [line for line in reds if family_of(line['name']) in BASELINE_FAMILIES]
        moved = 0
        if judged and baseline is not None and run['baseline'] not in (None, baseline):
            dirty = _dirty(cfg) if dirty is None else dirty
            moved = sum(bool(line['places']) and not any(place.rpartition(':')[0] in dirty for place in line['places'])
                        for line in judged)
        before += moved
        if len(reds) > moved:
            still[_slot_label(run)] = still.get(_slot_label(run), 0) + len(reds) - moved
    return before, still


def _red_tail(still, runs, last, reds, collection):
    """The brief's count of the reds that still stand, by where they come from (`_brief_reds`): the load errors of the
    intent files, `1 red in the intent files now`; the red intent results, `2 red in the intent results (complete
    collection at 2026-11-23 12:54:36)`, counted with the latest pytest or `check` when that run made the collection;
    and the reds of each slot's last run (`_last_reds`) with the last pytest attempt's, `1 red in the last run`,
    naming the runs when a vitest package holds reds or a standalone static check is visible (`1 red in the last run
    of web/`, `1 red in the last run of pytest`); one command lists them all, `: python -m flowguard show --last`.
    '' for none."""
    latest = _slot_label(last) if last is not None else 'pytest'
    made = (collection or {}).get('stamp')
    merged = bool(reds['results']) and made is not None and last is not None and last['stamp'] is not None \
        and made >= last['stamp']
    added = len(reds['attempt']) + len(reds['results']) * merged
    if added:
        still = dict(still, **{latest: still.get(latest, 0) + added})
    parts = [f'{len(reds["files"])} red in the intent files now'] if reds['files'] else []
    if reds['results'] and not merged:
        parts.append(f'{len(reds["results"])} red in the intent results'
                     + (f' (complete collection at {_when(made)})' if made is not None else ''))
    if still:
        single_full = list(still) == [latest] and all(run['stamp'] is None or
                                                    (run['scope'] not in cache.NARROW_RUNS
                                                     and not run['scope'].startswith(cache.VITEST_PARTIAL))
                                                    for run in runs)
        where = '' if single_full else f'{"s" * (len(still) > 1)} of {" and ".join(still)}'
        parts.append(f'{sum(still.values())} red in the last run{where}')
    return '; '.join(parts) + ': python -m flowguard show --last' if parts else ''


def _failed_tail(failed, runs=()):
    """A pytest start still waiting for a verdict, and previous failures the brief keeps from their last runs."""
    facts = []
    if pending := next((run['started'] for run in runs if run['run'] == 'pytest' and run.get('started')), None):
        facts.append(f'the last pytest run (started {_when(pending)}) gave no result: killed or crashed before '
                     "FlowGuard's verdict -> rerun it; python -m flowguard show --last")
    if failed:
        count = len(failed)
        more = f' and {count - 1} more: python -m flowguard show --last' if count > 1 else ''
        facts.append(f'{count} test{"s" * (count != 1)} failed when last run and {"have" if count != 1 else "has"} '
                     f'not run since: {failed[0][0]}{more}')
    return '; '.join(facts)


def _brief_selection(last, attempt, failed):
    """The latest partial pytest run's selection and any earlier failures it left unread."""
    if last is None or last['scope'] != cache.PARTIAL:
        return '', failed
    current = [item for item in failed if item[1]['stamp'] == last['stamp']]
    earlier = len(failed) - len(current)
    if not earlier:
        return '', failed
    facts = [f'{earlier} earlier failure{"s" if earlier != 1 else ""} not rerun']
    if attempt and attempt.get('stamp') == last['stamp'] and attempt.get('declared'):
        facts.append(f'{attempt["selected"]} of {attempt["declared"]} intent items selected')
    return '; '.join(facts), current


def _when(stamp):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stamp))


def _pytest_line(outcome):
    """pytest's own outcome of a session (`plugin.session_outcome`) as `show --last` prints it beside FlowGuard's lines:
    `pytest: exit 1, 1 failed, stopped early (-x)` or `pytest --collect-only: exit 0, no test ran`."""
    errors = outcome['errors']
    mode = outcome.get('mode')
    if not mode and outcome['exit'] == 1 and outcome.get('flowguard_red') and not (outcome['failed'] or errors or outcome['stopped']):
        return 'pytest: exit 1 (FlowGuard red; 0 tests failed)'
    command = f'pytest {mode}' if mode else 'pytest'
    result = 'no test ran' if mode else f'{outcome["failed"]} failed'
    return (f'{command}: exit {outcome["exit"]}, {result}' + (f', {errors} error{"s" * (errors != 1)}' if errors else '')
            + (f', {outcome["stopped"]}' if outcome['stopped'] else ''))


def _timing_lines(timing):
    """The measured phase line and, when there were observations, the busiest recording sites. The change size names
    what its receipt counted (`signals.COUNTED`): since 7.0 the changed agreement functions the run observed, before
    every changed function its comparison observed."""
    from .signals import COUNTED
    changed, files = timing['changed'], timing['files']
    noun = 'changed agreement function' if timing.get('counted') == COUNTED else 'changed function'
    size = f' for {changed} {noun}{"s" * (changed != 1)} in {files} file{"s" * (files != 1)}'
    if 'hooked' in timing:
        hooked = timing['hooked']
        size += f' ({hooked} method{"s" * (hooked != 1)} hooked)'
    parts = []
    for phase in timing['phases']:
        name = phase['name']
        label = f'{name} {phase["seconds"]:.1f} s'
        if 'jobs' in phase:
            count = phase['jobs']
            label += f' ({count} job{"s" * (count != 1)})'
        if 'parsed' in phase:
            label += f' ({phase["parsed"]} parsed, {phase["linked"]} linked)'
        if name in ('baseline runs', 'sealed compare'):
            label += size
        parts.append(label)
    lines = ['time: ' + ', '.join(parts)]
    if timing['observations']:
        lines.append('slowest observations: ' + ', '.join(f'{site} {seconds:.3f} s' for site, seconds in timing['observations']))
    return lines


def _finding_line(line, *, locations=None, detail=None):
    """The same complete finding and details in both saved-run views."""
    from .signals import family_of, not_compared_details
    family = family_of(line['name'])
    if detail is None:
        detail = not_compared_details(line['detail'])[2] if line['kind'] == 'not compared' else line['detail']
    if line['kind'] == 'before' and family == 'same' and line['function'] not in line['places']:
        # A compared copy group uses joined `path:function` pairs as its member identity. In the stored
        # detail, deliver names that identity after the first colon even for a file-only touch.
        member = line['function'].partition(':')[2]
        _, separator, partner = member.partition('|')
        if separator and ':' in partner:
            leaked = f'this change edits {member}'
            detail = ('this change touches a file in this agreement' if reason == leaked else reason for reason in detail)
    result = [f'{line["kind"]}: {line["text"]}' + (f' -> {line["step"]}' if line['step'] else '')]
    result.extend('    ' + reason for reason in detail)
    if locations is not None:
        places = line['places'] or [locations.get(line['function'])]
        result.extend(f'    at {place}' for place in dict.fromkeys(places) if place)
    if family not in ('', 'input'):
        result.append(f'    finding {line["name"]}')
    return result


_BLIND_SPOT_ORDER = {'scope': 0, 'needs_review': 1}
# A receipt written before 7.0 can hold changed functions that ran in no test (`signals.NO_OBSERVED_CALL`, or a test
# count of 0): they follow the two groups above.
_NO_TEST = len(_BLIND_SPOT_ORDER)


def _saved_findings(run, *, site_details=False):
    """Place actual gaps first, keeping the receipt's order within each group and for the remaining lines."""
    from .signals import NOT_CHECKED, STANDING_BACKLOG, not_compared_details
    evidence = run.get('function_tests')
    evidence = evidence if isinstance(evidence, dict) else {}
    findings = []
    for line in run['lines']:
        if line['name'] == STANDING_BACKLOG:
            continue
        order, count, detail, test_ids = _NO_TEST + 1, None, line['detail'], ()
        if line['kind'] == 'not compared':
            group, count, detail = not_compared_details(detail)
            order = _BLIND_SPOT_ORDER.get(group, _NO_TEST if count == 0 else _NO_TEST + 1)
        if line['kind'] == 'not compared' or (site_details and line['kind'] == NOT_CHECKED):
            saved = evidence.get(line['function']) if line['function'] else None
            if isinstance(saved, (list, tuple)) and all(isinstance(test, str) and test for test in saved):
                test_ids = tuple(dict.fromkeys(saved))
            if count is None and test_ids:
                count = len(test_ids)       # 6.0 saved calls but did not store their count on each line
            if count:
                # Native tests can observe a call whose inputs and outputs FlowGuard could not capture.
                detail = tuple(reason.replace('its calls are not recorded',
                                              'its inputs and results were not recorded for sealed replay')
                               if reason.endswith('its calls are not recorded') else reason for reason in detail)
        findings.append((order, line, detail, count, test_ids))
    return sorted(findings, key=lambda finding: finding[0])


def _test_coverage(count, test_ids, *, full):
    """The actual call count, with each recorded test ID when requested."""
    text = f'    ran in {count} test{"s" if count != 1 else ""}'
    if full and count and test_ids:
        assertions = 'their' if len(test_ids) > 1 else 'its'
        text += f': {", ".join(test_ids)}; FlowGuard did not read {assertions} assertions'
    return text


def _report_name(run):
    package = _package(run)
    return f'{run["run"]} {package}' if package and run['scope'].startswith(cache.VITEST) else _slot_label(run)


def _start_scope(run):
    # Pytest starts in the partial slot, Vitest in its package's full slot.
    scope = run['scope']
    return cache.PARTIAL if scope == cache.REPO else cache._vitest_full_scope(scope)


def saved_gaps(runs, selected):
    """A start can warn about an older report. Never pool observations across reports."""
    starts = {}
    for run in runs:
        if run.get('started'):
            key = _start_scope(run)
            starts[key] = max(starts.get(key, 0), run['started'])
    for run, gaps in selected:
        if run['stamp'] is None:
            continue
        pending = ''
        started = starts.get(_start_scope(run))
        if started is not None:
            pending = '; newer run did not report' if started > run['stamp'] else '; a run did not report'
        label = f'saved gap ({_report_name(run)} at {_when(run["stamp"])}{pending}): '
        yield from _gap_details(dict(run, lines=gaps), label)


def _gap_details(run, label):
    for _, line, detail, count, tests in _saved_findings(run, site_details=True):
        parts = _finding_line(line, locations={}, detail=detail)
        if count is not None:
            parts.append(_test_coverage(count, tests, full=True))
        yield label + '\n'.join(parts)


def _run_lines(run, full=False, *, locations=None, has_full=False):
    """One slot's last run as `show --last` prints it: which run it was, with the full version of the FlowGuard that
    ran it and when (`FlowGuard 6.2.0 last run: vitest web/ at 2026-11-23 08:21:55`, local time; a record of 5.0 names
    no version), a later start of the slot that did not report, pytest's own outcome, the run's first line, then every
    one of its lines (no budget, no cut, full paths) with its detail indented under it; how many members an
    `act = "ignore"` entry of known.toml covered, when any did; and the unchanged points an explicit comparison
    compared. A standing backlog snapshot names items that were left out even with no budget."""
    from .signals import Line, PLACES, STANDING_BACKLOG, saved_backlog
    version = run.get('version')
    who = f'FlowGuard {version}' if version else 'FlowGuard'
    package = _package(run)
    name = _report_name(run)
    started = run.get('started') and (f'a {run["run"]} run' + (f' of {package}' if package else '')
                                      + f' started at {_when(run["started"])} did not report')
    if run['stamp'] is None:        # a start note alone (`cache.stamp_start`)
        place = f' of {package}' if package else ''
        earlier = '' if run['scope'] == cache.PARTIAL and has_full else f'; no earlier run{place} is recorded'
        return [f'{who}: {started}{earlier}']
    selection = run.get('selection')
    suffix = f' ({"; ".join(selection)})' if selection else ''
    lines = [f'{who} last run: {name} at {_when(run["stamp"])}{suffix}']
    if started:
        lines.append(f'{started}; the lines below are from the run at {_when(run["stamp"])}')
    if run.get('pytest'):
        lines.append(_pytest_line(run['pytest']))
    lines.append(run['title'])
    if (cache.saved_pytest_tests(run) is None and run['run'] == 'pytest'
            and isinstance(version, str) and (version + '.').startswith('7.0.')):
        lines.append('tests not recorded by FlowGuard 7.0')
    if tests_line := run.get('tests_line'):
        lines.append(tests_line)
    if edits := run.get('untested_edits'):
        if reason := edits.get('unavailable'):
            lines.append(f'edited functions: not counted ({reason})')
        elif missing := edits.get('missed'):
            noun = 'function' if len(missing) == 1 else 'functions'
            scope = 'In this Python process, ' if run['run'] != 'vitest' else ''
            lines.append(f'{scope}{len(missing)} edited {noun} ran in no test of this run')
            lines.extend('    ' + place for place in missing)
        if files := edits.get('unobserved'):
            lines.append('edited functions: not counted in ' + ', '.join(files) + ' (no verified module entry)')
    reasons = {}
    for _, line, detail, count, test_ids in _saved_findings(run):
        lines.extend(_finding_line(line, locations=locations if locations is not None else {}, detail=detail))
        if count is not None:
            lines.append(_test_coverage(count, test_ids, full=full))
        if line['kind'] == 'not compared':
            for reason in detail:
                group = reasons.setdefault(reason, set())
                group.update(line['places'])
    internals = list(run.get('pytest_internal_errors', ()))
    internal = (run.get('pytest') or {}).get('internal_error')
    if internal and internal['origin'] == 'pytest':
        internals.append(internal)
    for internal in internals:
        lines.append(internal['text'])
        lines.extend('    ' + row for row in internal['detail'])
    if snapshot := next((line for line in run['lines'] if line['name'] == STANDING_BACKLOG), None):
        shown = (Line(**line) for line in run['lines'] if line['kind'] in ('before', 'known') and line is not snapshot)
        lines.extend(saved_backlog(Line(**snapshot), tuple(shown)))
    # A short index distinguishes what happened at each copy. For longer lists,
    # keep connections across sites and leave local reasons on the findings above.
    if not full and len(reasons) > PLACES:
        reasons = {reason: group for reason, group in reasons.items() if len(group) > 1}
    if len(reasons) > 1 or any(len(group) > 1 for group in reasons.values()):
        lines.append('not compared by reason:')
        for reason, places in sorted(reasons.items(), key=lambda group: (-len(group[1]), group[0])):
            shown = ', '.join(sorted(places)[:5])
            more = f' (+{len(places) - 5} locations)' if len(places) > 5 else ''
            lines.append(f'    {len(places)}: {reason} ({shown}){more}')
    if run['ignored']:
        from .owners import _counted
        if entries := run.get('ignored_entries'):
            lines.append(f'ignored: {_counted(len(entries), "entry", "entries")} ({_counted(run["ignored"], "member")}) (act = "ignore")')
        else:
            lines.append(f'ignored: {run["ignored"]} (act = "ignore")')
    if run.get('compared'):
        lines.append('compared:' if run['run'] == 'vitest' else 'compared, unchanged:')
        lines.extend('    ' + text for text in run['compared'])
    if 'timing' in run:
        lines.extend(_timing_lines(run['timing']))
    return lines


def _brief_backlog_details(cfg, runs):
    """Keep the saved brief's inventory visible even before another check records its full receipt."""
    from .signals import STANDING_BACKLOG

    inventory = (cache.structure_summary(cfg) or {}).get('backlog')
    if not inventory:
        return []
    shown = set()
    for run in runs:
        for line in run['lines']:
            shown.add(line['name'])
            if line['name'] == STANDING_BACKLOG:
                structure, _ = json.loads(line['detail'][0])
                shown.update(name for name, _ in structure)
    remaining = [f'    {name}: {short}' for name, short in inventory if name not in shown]
    return ['Baseline preview from the last saved map:', *remaining] if remaining else []


def _kept_lines(cfg, data):
    """What the brief counts besides the runs' own lines (`_brief_reds`), as `show --last` lists it after them: whether
    the last pytest run stored the intent results (`_selected`), the reds by where they come from, and each failed
    test kept from its last run with its outcome, phase and reason, when it ran and whether the last pytest run
    selected it (a test that run did not select is not known to pass now)."""
    reds, failed = _brief_reds(cfg, data)
    made = (data['collection'] or {}).get('stamp')
    lines = [fact for fact in [_selected(data)] if fact]
    attempt, collection = data['attempt'] or {}, data['collection'] or {}
    unverified = set(attempt.get('unverified', ()))
    if unverified and made is not None and made != attempt.get('stamp') and 'unverified' in collection:
        earlier = len(unverified.intersection(collection['unverified']))
        lines.append(f'{len(unverified)} unverified: {earlier} also in the complete collection at {_when(made)}, '
                     f'{len(unverified) - earlier} new')
    for key, where in (('files', 'red in the intent files now'),
                       ('results', 'red in the intent results' + (f' of the complete collection at {_when(made)}' if made else '')),
                       ('attempt', 'red in the last pytest attempt')):
        if reds[key]:
            lines.append(where + ' (the brief counts these):')
            lines.extend('    ' + red for red in reds[key])
    if failed:
        last = (data['attempt'] or {}).get('stamp')
        lines.append('tests that failed when last run and have not run since (the brief counts these):')
        for test, reading in failed:
            why = ', '.join(part for part in (reading['phase'], reading['reason']) if part)
            selected = '' if last is None else '; the last pytest run selected it' if reading['stamp'] == last else \
                f'; not selected by the last pytest run, at {_when(last)}'
            lines.append(f'    {test}: {reading["outcome"]}' + (f' ({why})' if why else '') + f' at {_when(reading["stamp"])}{selected}')
    if data['retired_tests']:
        lines.append('tests that failed and are no longer collected:')
        for test in sorted(data['retired_tests']):
            stamp = data['test_collection'][test.partition('::')[0]]['stamp']
            lines.append(f'    {test}: no longer collected (file collected at {_when(stamp)})')
    return lines


def _finding_state(runs, entry):
    """What the last runs (`cache.read_runs`, one per slot) said of a known entry's finding."""
    if not runs:
        return 'no run recorded'
    identifier = f'known.{entry.id}'
    for run in runs:
        if any(line['kind'] == 'known fixed?' and line['name'] == identifier for line in run['lines']):
            return 'not found in the last run (known fixed?)'
        if any(line['name'] == entry.finding or (line['kind'] == 'known' and line['name'] == identifier
                and f'finding: {entry.finding}' in line.get('detail', ())) for line in run['lines']):
            return 'found in the last run'
    return ('not listed in the last run (an old finding is listed only when the change touches it; '
            'check --static --all lists it)')


def _catalog_result(data, item):
    """Last receipt and the state needing an input check, if any."""
    from .loader import item_names
    from .signals import _ranked_reasons, _reason_summary, split_step

    identifier = item['id']
    prefix = f'{item["file"]}::{identifier}['
    previous = {node: result for node, result in data['results'].get(identifier, {}).get('items', {}).items()
                if node.startswith(prefix)}
    latest = (data['attempt'] or {}).get('stamp')
    current = {node: result for node, result in previous.items() if latest is not None and result['stamp'] == latest}
    if not current:
        stamp = max((result['stamp'] for result in previous.values() if result['stamp'] is not None), default=None)
        return (f'not run since {_when(stamp)}' if stamp is not None else 'last run: no result recorded'), None
    values = current.values()
    if any(result['verdict'] == 'red' or result.get('contract_failure') for result in values):
        return 'last run: failed', None
    kind = 'flow' if item['kind'] == 'flow' else 'rules'
    decision = current.get(f'{prefix}{kind}]')
    if not decision or decision['kind'] != kind:
        return f'last run: unverified (missing {item["kind"]} result)', None
    contract = decision.get('own_contract') or {}
    if contract.get('verdict') == 'red':
        return 'last run: failed', None
    unchecked = [result for result in values if result['verdict'] != 'ok']
    if unchecked:
        reasons = _ranked_reasons([[split_step(reason)[0] for reason in result.get('grey', ())] for result in unchecked])
        return f'last run: {len(unchecked)} not compared ({_reason_summary(reasons)}) -> show {identifier}', None
    if before := [result['before'] for result in values if result.get('before')]:
        return f'last run: unverified ({_reason_summary(_ranked_reasons(before))})', None
    if kind == 'rules':
        expected = item_names(identifier, contract.get('homes', ()))
        if not contract or any(f'{item["file"]}::{name}' not in current for name in expected):
            return 'last run: unverified (missing check results)', None
        if contract.get('verdict') != 'ok' or not contract.get('complete'):
            return 'last run: unverified (incomplete contract)', None
    if contract.get('provisional') or any(result.get('provisional') for result in values):
        return 'last run: checks ran, independent confirmation pending (rerunning alone will not clear this)', 'provisional'
    if kind == 'flow':
        return 'last run: passed', 'checked'
    cells = decision['cells']
    return f'last run: held on {cells} cell{"s" if cells != 1 else ""}', 'checked'


def _known_line(entry, runs=()):
    """A known.toml entry as `show` lists it: the brief's line with the command that prints the whole entry."""
    return _brief_line(_known_brief(entry, runs), tail=f' (python -m flowguard show known.{entry.id})')
