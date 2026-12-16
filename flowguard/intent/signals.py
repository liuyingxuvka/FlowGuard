"""Small, bounded views over comparison facts; never runs application code."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
import json
import re
from decimal import Decimal, InvalidOperation

from . import cells as C
from ..map.common import NO_TEXT
from .readings import FLOWGUARD_PYTEST_FAILURE
from .sources import ACTS, CHOICE_NOTE, ORIGINAL_UNVERIFIED, SHA, quote_label


def _shown(value):
    return C.show(value)


def _distinct(values):
    """Each recorded value once, in the order first seen: values with equal JSON are one value (a list or a dict too,
    which cannot be hashed; an int and a float stay apart)."""
    import json
    kept = {}
    for value in values:
        kept.setdefault(json.dumps(value, sort_keys=True), value)
    return list(kept.values())


def _ordered(values):
    """`_distinct` values in the order `cells.smallest` reads a field's points: by type, then value; a list or a dict
    by its JSON."""
    import json
    return sorted(_distinct(values), key=lambda value: (type(value).__name__, json.dumps(value, sort_keys=True))
                  if type(value) in (dict, list) else C._k(value))


# ---- kinds of report line --------------------------------------------------------------------------
# Every finding reaches the agent as `Line`s of these kinds, in this order. `deliver` gives each member of a
# finding its kind from the finding's family, whether this change added it (`Issue.fresh`), what this change
# touches and the entries of `.flowguard/known.toml`; it reads no map, no Git and no file.

NOT_CHECKED = 'not checked in this run'
AGREEMENT_PLUGIN_STEP = 'the project tests with the FlowGuard plugin compare them'
WEB_RULE = 'not run: a web rule needs a recorded call from the project tests'
VITEST_STEP = "the project's Vitest run with the FlowGuard adapter checks it"
RUN_FULL_SUITE = 'run the full suite before reporting the tests as passed'
# The not checked line of an agreement this change edits that no test of the run reached (`unreached`), as pytest
# (`plugin.Observations._unreached`) and vitest (`vitest.judge`) both say it.
UNREACHED = 'not reached by any test'
UNREACHED_STEP = 'run or add a test that calls it'
KINDS = ('red', 'before', 'known', 'known fixed?', 'resolved', 'changed', 'impact', 'loosened', 'recorded', NOT_CHECKED,
         'not compared')
RECORD_CHANGES = 'agreement record changes'
FALLBACK_ROUTING = 'ledger fallback routing'
RULE_SITE_STEP = ('keep to these words; if the code departs from them on purpose, '
                  'ask the owner before changing either')


@dataclass(frozen=True)
class RuleSiteQuote:
    """The two complete ways to disclose a rule site's source, alongside its total number of sites."""
    total: int
    exact: str
    pointer: str
    path: str = ''


@dataclass(frozen=True)
class Line:
    """One line of the end-of-run block, `{kind}: {text} -> {step}`; (kind, name, function) is its identity."""
    kind: str                   # one of KINDS
    name: str                   # the finding's name (Issue.name), 'known.<id>', 'changed:<function>', ...
    function: str = ''          # the finding's member; '' for a file-level one
    text: str = ''              # between '{kind}: ' and ' -> ', paths relative to the repository
    step: str = ''              # after ' -> '
    places: tuple = ()          # the repository-relative places `text` names; a copies line's also those of the
                                # finding's other copies, which its text may leave unnamed (`deliver`)
    detail: tuple = ()          # further lines only `show --last` prints
    family: str = field(default='', kw_only=True)  # red finding family when the name does not identify it
    coverage_affected: bool = field(default=False, kw_only=True)  # a verified edit to a binding this site reads
    rule_site: RuleSiteQuote | None = field(default=None, kw_only=True)


def line_data(line, *, include_family=False):
    """The saved line shape, optionally with its family for a pending combined report."""
    data = asdict(line)
    del data['coverage_affected']
    if not include_family or not line.family:
        data.pop('family')
    if line.rule_site is None:
        data.pop('rule_site')
    return data


@dataclass(frozen=True)
class KnownRemoval(Line):
    """A catalog removal awaiting the run's actual finding coverage."""
    finding: str = ''


@dataclass(frozen=True)
class HealthItem:
    """One current inventory entry for displaying a full static review."""
    name: str
    category: str
    places: tuple = ()
    count: int | None = None
    state: str = 'open'
    can_review: bool = False


# family: (can it be red, the kind of a member this change added when it cannot, may known.toml ignore it)
FAMILIES = {
    'pair': (True, None, False), 'writer': (True, None, False), 'values': (True, None, False),
    'same': (True, None, False), 'changed-alone': (True, None, False), 'source': (True, None, False),
    'rule': (True, None, False), 'flow': (True, None, False), 'test': (True, None, False),
    'ledger': (True, None, False), 'input': (True, None, False),
    'delete': (False, 'impact', True), 'columns': (False, 'impact', True), 'ondelete': (False, 'impact', True),
    'labels': (False, 'impact', True), 'uncreated': (False, 'impact', True), 'copies': (False, 'impact', True),
    'declarations': (False, 'impact', True),
    'writers': (False, None, True),     # fields several files write without an agreement: shown in impact lines
}
BEFORE_STEP = 'there at task start; yours to change if your task is about it'
# What a before line says of an old member, unless its finding says it (`Issue.broken`); else 'was broken at task start'.
# A structural resemblance breaks nothing. A before line of these families whose text names its places reads on after a
# colon (`rule SCOPE was broken at task start: same anchor PROJECT_SCOPE: ...`). The one input finding that can be
# before is a rule site that named nothing at task start (`sources.catalog_sites`): `rule.x was broken at task start:
# site app/fees.py:late_fee names nothing ...`.
BROKEN = {'same': 'disagreed at task start', 'copies': 'differed from its same-named copies at task start',
          'rule': 'was broken at task start', 'ledger': 'was already inconsistent at task start',
          'input': 'was broken at task start'}
IMPACT_STEP = 'fix it, or say why in your report'
# The family whose members are copies of one another. Its finding's own step says how they resemble and who decides
# (`health.copies_step`, R101): its impact line states it in place of IMPACT_STEP, and its before line, whose step is
# BEFORE_STEP, keeps it in its detail. A member's line also holds the places of the finding's other members, which its
# text need not name, so that `known add` records every copy's site (PEMEL23-15a).
COPIES = 'copies'
COPY_PEER_NOTICE = 'copy-peers:'
# The families whose impact line states its finding's own step in place of IMPACT_STEP: a new writer has nothing to
# fix, only a design matter; copies say how they resemble and who decides (COPIES); a table no code FlowGuard reads
# creates rows of may be filled elsewhere, and `fix it` would ask for a creation path no one asked for (PTWF-V116a).
OWN_STEP = ('writers', COPIES, 'uncreated', 'declarations', 'ondelete')
# The steps of known lines say what is known and who decides (R101): FlowGuard orders no question to the owner; the
# agent decides when to raise one.
KNOWN_STEPS = {'leave': 'left as it is on purpose; yours to change only if your task is about it',
               'fix': 'marked to fix when its code changes, as this change does'}
FIXED_STEPS = {'leave': 'it was left on purpose: if you meant to fix it, remove known.{id} and say so in your report',
               'ask': 'the owner has not answered known.{id}: if this change settles it, say so in your report',
               'fix': 'if you fixed it, remove known.{id} and say so in your report',
               'ignore': 'if it is fixed, remove known.{id} and say so in your report'}
LOOSENED_STEP = "name it in your report; loosening an agreement is the owner's decision"


def family_of(name):
    """The family of a finding name by its prefix ('pair:A>B' -> 'pair'); '' when the prefix is none."""
    head = name.partition(':')[0]
    return head if head in FAMILIES else ''


def ignore_covers(issue, entries):
    """Whether known.toml's `act = "ignore"` entries cover the finding `issue`: its family may be ignored, an ignore
    entry names it and no entry of another act does. `deliver` counts its members without a line, and the session
    brief leaves it out of its count of open structure problems (`health.assess`)."""
    acts = [entry.act for entry in entries if entry.finding == issue.name and entry.act != 'reviewed']
    return FAMILIES[issue.family][2] and bool(acts) and all(act == 'ignore' for act in acts)


class Ignored(int):
    """The member count and distinct catalog entries covering those members."""

    def __new__(cls, members, entries=()):
        count = super().__new__(cls, members)
        count.entries = frozenset(entries)
        return count


def _known_step(entry):
    if entry.act == 'ask':
        return f'asked the owner on {entry.asked}; no answer yet' if entry.asked else 'an open question for the owner, not asked yet'
    return KNOWN_STEPS[entry.act]


def _asked(entry):
    """What a known line says after its places: an ask entry's question (`: Which scale ...?`), else nothing."""
    return f': {entry.ask}' if entry.act == 'ask' and entry.ask else ''


def _touched_sites(entry, touched_functions, touched_files):
    return tuple(site for site, (nodes, files) in zip(entry.sites, entry.resolved)
                 if nodes & touched_functions or files & touched_files)


def _known_sites(entry, touched_functions, touched_files):
    """(text, places) of a known line of `entry` itself: the sites this change touches (`Known.resolved`), with how
    many sites the entry has when it has others (`at capacity.service.ts:capacityService.updateCalendarEntry (1 of
    12 places)`), counted as places as the line of the entry's finding counts its places (`_finding_places`) and the
    block counts what a line leaves out (`_more_places`), so that one entry's line reads alike whichever route gives it
    in check --static, pytest, `check` and vitest; every site when it touches none (`--all`)."""
    named = _touched_sites(entry, touched_functions, touched_files) or entry.sites
    counted = f' ({len(named)} of {len(entry.sites)} places)' if len(named) < len(entry.sites) else ''
    return f'known.{entry.id} at {", ".join(named)}{counted}{_asked(entry)}', tuple(named)


def _rule_site_quote(said, name):
    source = said.source
    total = len(said.rule.sites)
    if not said.holds:
        return RuleSiteQuote(total, said.source_problem(), '')
    exact = quote_label(source)
    path = source.path if source.kind == 'doc' else ''
    if path:
        origin = f'doc {path}'
    elif said.unverified:
        description = 'picked option' if source.kind == 'picked' else 'stored quote'
        origin = f'{description} {source.rids[0]}; {ORIGINAL_UNVERIFIED}'
        exact = f'{origin}: "{source.quote}"'
    elif source.kind == 'picked':
        origin = f'owner {source.rids[0]} picked ({CHOICE_NOTE})'
    else:
        origin = f'owner {source.rids[0]}'
    return RuleSiteQuote(total, exact, f'{origin} (quote: python -m flowguard show {name})', path)


def _rule_site_line(said, places):
    name = f'rule.{said.rule.id}'
    quote = _rule_site_quote(said, name)
    counted = f' ({len(places)} of {quote.total} places)' if quote.total > 1 else ''
    multiline = len(quote.exact.splitlines()) != 1
    text = f'{name} at {", ".join(places)}{counted}: ' + (quote.pointer if multiline else quote.exact)
    step = RULE_SITE_STEP if said.holds else 'check the source and its scope before relying on this rule'
    line = Line('impact', name, text=text, step=step, places=places,
                detail=(quote.exact,) if multiline else (), rule_site=quote)
    if quote.pointer and not multiline and _fit_rule_site(line, {}, ('',)) is None:
        return replace(line, detail=(quote.pointer,))
    return line


def _finding_places(entry, places, touched_functions, touched_files):
    """(places, count) of a known line that an entry's finding gives (code-1): the finding's places this change
    touches, a place being touched when it is one of the entry's sites and this change touches that site
    (`Known.resolved`), with how many places the finding names when it names others (`at fees.py:preview_fee (1 of 2
    places)`), as `_known_sites` names the touched sites; every place when it touches none (`--all`, or a site of the
    entry that is no place of the finding)."""
    sites = dict(zip(entry.sites, entry.resolved))
    touched = [place for place in places if place in sites and (sites[place][0] & touched_functions
                                                                or sites[place][1] & touched_files)]
    named = tuple(touched) or tuple(places)
    return named, f' ({len(named)} of {len(places)} places)' if len(named) < len(places) else ''


def _known_detail(entry, *, present=False):
    detail = tuple(f'{key}: {getattr(entry, key)}' for key in ('why', 'ask', 'fix', 'source') if getattr(entry, key))
    return detail + ((f'finding: {entry.finding}',) if present else ())


def _not_found(finding, names, ran, *, covered=None):
    if covered is None:
        covered = finding in ran or family_of(finding) in ran
    return bool(finding and finding not in names and covered)


def deliver(issues, *, touched_functions, touched_files, known=(), rules=(), ran=frozenset(), everything=False,
            extra=(), copy_entry_coverage=None):
    """(lines, ignored): the findings as `Line`s in KINDS order, and the number of members an `act = "ignore"`
    entry of known.toml covers (counted, never a line).

    A member this change added (in `Issue.fresh`) is red when its family can be red, also when a known entry
    names its finding (the entry goes into the line's detail: an entry never silences a new finding); otherwise
    it gets its family's new kind (impact), unless an ignore entry covers it. Every other member counts when this
    change touches it (its function; for a file-level member, one of the finding's files, as for the parameters of
    same-name copies, PARAMETERS, which their files hold; or the saved record the finding is about,
    `Issue.record_touched`), and with `everything` always: a known entry naming its finding gives a `known` line when
    the change also touches the entry's sites (else nothing: `known` needs the entry's sites touched, `before` no
    entry), naming the finding's places this change touches with their count (`_finding_places`), an ignore entry
    alone counts it,
    and without an entry it is `before`, whose step is BEFORE_STEP, a finding's own step in its detail (a rule's
    finding begins its detail with its `rule_steps`, a copies line adds it). An ignore entry covers only a family that
    may be ignored, and an entry of another act beside it keeps the member shown. Fields several files write without an agreement (family 'writers')
    have no line of their own except with `everything`. A known entry whose finding belongs to a family that ran
    (`ran`: a family whose checks judged the whole project, or a finding name whose own check ran, as a pytest
    session's sealed comparison of the copies of one same name) and is not among the findings is `known fixed?`
    (`copies of NAME now agree` for same-name copies); any other entry, except an ignore entry, whose
    sites this change touches (`Known.nodes` in `touched_functions` or `Known.files` in `touched_files`, every
    entry with `everything`) and that has no line yet is `known`, naming the sites this change touches (every site
    when it touches none) and how many sites the entry has. A known line of an ask entry gives its question after
    its places. `extra` are lines already of their kind
    (changed, impact, loosened, not compared), and pending known removals. Located reviews and unfinished comparisons
    outside the change stay in the receipt but leave the ordinary title and block. A removed entry without an open question
    whose finding was checked and is absent becomes `resolved`. Lines are unique by (kind, name, function), the first one kept.
    Each rule in `rules` gives one impact where this change touches its sites, with its source's exact words or a
    pointer to them. A part's place is one 'path:symbol' (the line reads `{subject}: {place} {what}`, before `{subject} at {place} was
    broken at task start`) or a tuple of them that `what` names itself (`{subject}: {what}`; before: `{subject}
    disagreed at task start {what}` for same-name copies, `was broken at task start` otherwise). A finding that
    breaks no agreement states its `held` fact instead (pt-smoke-3, a field several files write without a writers
    agreement): `Job.status has no writers agreement and 4 files write it, cancel.py:cancel among them; so at task
    start`. An impact line takes the part's step in the families OWN_STEP names, IMPACT_STEP in any other. The `copies`
    family (COPIES): a before line keeps the part's step in its detail
    (`copies _literal at model_source.py:_literal differed from its same-named copies at task start`), every line of a
    member holds the other members' places too, and a finding that gives `Issue.joint` and whose members this change
    all added is one impact line, `{subject}: {joint}`, holding every member's place, its members still counted one by
    one when an ignore entry covers it.
    Pure: no map, no Git, no file."""
    touched_functions, touched_files = frozenset(touched_functions), frozenset(touched_files)
    entries = [entry for entry in known if entry.act != 'reviewed']
    for entry in entries:
        if entry.act not in ACTS:
            raise ValueError(f'known.{entry.id}: act is one of {", ".join(ACTS)}, not {entry.act!r}')
    extra = tuple(extra)
    copy_entry_coverage = copy_entry_coverage or {}
    expired = {line.name for line in extra if review_expiry(line)}
    # A coverage line can keep an exact finding unjudged even when the rest of that family ran.
    names = {line.name for line in extra if line.kind == 'not compared' and family_of(line.name)}
    lines, ignored, ignored_entries, said = [], set(), set(), set()
    for issue in issues:
        if issue.family not in FAMILIES:
            raise ValueError(f'{issue.name}: family {issue.family!r} is not a key of signals.FAMILIES')
        if not issue.subject or not issue.parts:
            raise ValueError(f'{issue.name}: a finding needs its subject and one part per member')
        if not issue.fresh <= {part[0] for part in issue.parts}:
            raise ValueError(f'{issue.name}: fresh names a function that is no part: {sorted(issue.fresh)}')
        red, new, _ = FAMILIES[issue.family]
        shown = issue.family != 'writers' or everything
        naming = [entry for entry in entries if entry.finding == issue.name]
        speaking = [entry for entry in naming if entry.act != 'ignore']
        ignoring = ignore_covers(issue, entries)
        if ignoring:
            ignored_entries.update(entry.id for entry in naming)
        names.add(issue.name)
        verb = issue.broken or BROKEN.get(issue.family, 'was broken at task start')
        copies = issue.family == COPIES
        replaced = issue.name in expired and (not copies or issue.review_sites)
        members = tuple(dict.fromkeys(part[1] for part in issue.parts if part[1] and isinstance(part[1], str))) if copies else ()
        # one impact line for a finding this change added every member of, when it gives the text naming them all
        joint = bool(issue.joint) and issue.fresh == {part[0] for part in issue.parts}
        before = []
        for function, place, what, step in issue.parts:
            # A tuple of places is named by `what` itself, which reads on after the subject (and after the verb of a
            # before line: `same N disagreed at task start on year=2025: ...`).
            many = isinstance(place, tuple)
            places = tuple(place) if many else (place,) if place else ()
            text = f'{issue.subject}: {place} {what}' if place and not many else f'{issue.subject}: {what}'
            held = places + tuple(other for other in members if other not in places)   # a line's places
            if function in issue.fresh and red:
                lines.append(Line('red', issue.name, function, text, step, places,
                                  issue.detail + tuple(f'known.{entry.id} names this finding; this change added it, '
                                                       'so it stays red' for entry in naming),
                                  family=issue.family if family_of(issue.name) != issue.family else ''))
                said.update(entry.id for entry in naming)
            elif function in issue.fresh:
                if ignoring:
                    ignored.add((issue.name, function))
                elif shown and joint:
                    if function == issue.parts[0][0]:
                        lines.append(Line(new or 'impact', issue.name, function, f'{issue.subject}: {issue.joint}',
                                          step if issue.family in OWN_STEP else IMPACT_STEP, held, issue.detail))
                elif shown:
                    lines.append(Line(new or 'impact', issue.name, function, text,
                                      step if issue.family in OWN_STEP else IMPACT_STEP, held, issue.detail))
            elif ignoring:
                ignored.add((issue.name, function))
            elif shown and (everything or issue.record_touched
                            or (function in touched_functions if function and function != PARAMETERS
                                else bool(issue.files & touched_files))):
                for entry in speaking:
                    if everything or entry.nodes & touched_functions or entry.files & touched_files:
                        named, counted = _finding_places(entry, places, touched_functions, touched_files)
                        lines.append(Line('known', f'known.{entry.id}', function, f'known.{entry.id}'
                                          + (f' at {", ".join(named)}{counted}' if named else '') + _asked(entry),
                                          _known_step(entry), named, _known_detail(entry, present=True)))
                        said.add(entry.id)
                if not speaking and not replaced and (issue.held or copies):
                    before.append((function, places, what, step))
                elif not speaking and not replaced:
                    # `same N disagreed at task start on x=3: ...`; a copies line of no input reads on after a colon
                    colon = ': ' if issue.family in BROKEN and not what.startswith('on ') else ' '
                    detail = issue.detail + ((what,) if what and not many else ())
                    if function and function in touched_functions:
                        detail += (f'this change edits {function.partition(":")[2] or function}',)
                    lines.append(Line('before', issue.name, function,
                                      f'{issue.subject} {verb}{colon}{what}' if many else
                                      f'{issue.subject} at {place} {verb}' if place else f'{issue.subject} {verb}',
                                      step if everything else BEFORE_STEP, held, detail))
        if before:
            function, places, what, step = before[0]
            detail = list(issue.detail)
            for member, sites, fact, own_step in before:
                if fact:
                    detail.append(f'{", ".join(sites)}: {fact}' if sites else fact)
                if member and member in touched_functions:
                    detail.append(f'this change edits {member.partition(":")[2] or member}')
                if own_step and not everything:
                    detail.append(own_step)
            if issue.held:
                places = tuple(dict.fromkeys(site for _, sites, _, _ in before for site in sites))
                files_at_places = set(map(_path_of, places))
                files = ', '.join(issue.held_files or dict.fromkeys(map(_path_of, places)))
                places += tuple(file for file in issue.held_files if file not in files_at_places)
                text = issue.held + (f' ({files})' if files else '') + '; so at task start'
            else:
                partner = next((other for other in members if other not in places), '')
                place = places[0] if len(places) == 1 else ''
                text = (f'{issue.subject} at {place} differed from {partner} at task start' if place and partner else
                        f'{issue.subject} at {place} {verb}' if place else f'{issue.subject} {verb}: {what}')
                places += tuple(other for other in members if other not in places)
            lines.append(Line('before', issue.name, function, text, step if everything else BEFORE_STEP, places,
                              tuple(dict.fromkeys(detail))))
    for entry in entries:
        if entry.id in said:
            continue
        if _not_found(entry.finding, names, ran, covered=copy_entry_coverage.get(entry.id)):
            touched = bool(entry.nodes & touched_functions or entry.files & touched_files)
            gone = f'{entry.finding} no longer found'
            step = FIXED_STEPS[entry.act].format(id=entry.id)
            if not touched:
                gone += '; this change touches none of its sites'
                if entry.act != 'ask':
                    step = f'whether it still applies is yours to judge; known.{entry.id} can then be removed'
            elif family_of(entry.finding) == 'same':
                gone = f'copies of {entry.finding.partition(":")[2]} now agree'
            lines.append(Line('known fixed?', f'known.{entry.id}', '', f'known.{entry.id}: {gone}',
                              step, (), _known_detail(entry)))
        elif entry.act != 'ignore' and (everything or entry.nodes & touched_functions or entry.files & touched_files):
            text, places = _known_sites(entry, touched_functions, touched_files)
            lines.append(Line('known', f'known.{entry.id}', '', text, _known_step(entry), places, _known_detail(entry)))
    for said_rule in rules:
        if places := _touched_sites(said_rule.rule, touched_functions, touched_files):
            lines.append(_rule_site_line(said_rule, places))
    for line in extra:
        if isinstance(line, KnownRemoval):
            if _not_found(line.finding, names, ran):
                subject = line.name.removeprefix('loosened:')
                line = Line('resolved', f'resolved:{subject}', '', f'{subject} removed; {line.finding} is no longer found',
                            places=line.places, detail=line.detail)
            else:
                line = Line(line.kind, line.name, line.function, line.text, line.step, line.places, line.detail)
        if line.kind not in KINDS:
            raise ValueError(f'{line.name}: kind {line.kind!r} is not one of signals.KINDS')
        lines.append(_coverage_visibility(line, touched_functions, touched_files, everything))
    unique = {}
    for line in lines:
        unique.setdefault((line.kind, line.name, line.function), line)
    return sorted(unique.values(), key=lambda line: KINDS.index(line.kind)), Ignored(len(ignored), ignored_entries)


# ---- the end-of-run block (4.3) -------------------------------------------------------------------
# One renderer for every run: the first line counts each kind and FlowGuard's own time, then the current findings
# and the standing backlog. `show --last` prints every line with its detail. A run
# that has findings of its own gives them to `delivery` (Issues, and lines already of their kind); `collect`
# turns them, with the static findings, into lines (`deliver`); `title` and `render_block` print them, and the run
# keeps them with `cache.save_last`. The pytest plugin does so for a session (`Observations.report`); a check that
# runs pytest in batches finds each batch's delivery in `plugin.collect_signals().deliveries` and passes them, with
# its own (`finding`, `copies_issue`, `not_compared`) and the static findings, to one `collect`; the vitest report
# builds its delivery from its judged points the same way (`changed_line`, `copy_says` through `copy_partition`).

MORE = 'python -m flowguard show --last'
WIDTH = 200                 # characters of one compact line, its paths not counted
RED_LINES = 5
_COMPACT_ORDER = ('red', 'changed', 'loosened', 'recorded', 'known', 'known fixed?', 'resolved', 'impact',
                  'not compared', NOT_CHECKED, 'before')
_RECORD_NOTICES = ('loosened', 'recorded')
PLACES = 3                  # places one line names; more are counted
STANDING_BACKLOG = 'standing backlog'
BACKLOG_STEP = 'not blocking; flowguard check --static --all'
REVIEW_EXPIRED = 'review expired'
NOT_COMPARED_STEP = 'not a failure'
# The reason of the one not compared item a vitest run gives when its package's static test did not report to it (a
# filtered run): the map checks (every agreement, known entry and ledger entry) did not run, so the block explicitly
# names that scope, outside the background reasons of individual functions.
MAP_CHECKS_NOT_RUN = 'map checks did not report to this vitest run'
VITEST_RECORDING_INCOMPLETE = 'vitest recording incomplete'
CHANGED_STEP = 'if you meant it, say so'
LEDGER_STEP = 'python -m flowguard ledger check prints what to change'


def version():
    """FlowGuard's MAJOR.MINOR, as the first line names it."""
    from flowguard import __version__
    return '.'.join(__version__.split('.')[:2])


def baseline_label(baseline, kind, ahead=None, option='--flowguard-base', context=''):
    """What the first line says a run compared with: the task start (`since 99f025e`, and how many commits HEAD
    lies after it), HEAD standing in (`since HEAD 99f025e`), an explicit baseline by the option that named it
    (`since --base release/task-start`), a recorded start this repository lacks, or none. A full commit id is
    shortened to its first seven characters; anything else (a branch, a tag, HEAD~1, an abbreviated id) is printed
    as it was given. A live run can include the recovery or comparison context it established."""
    if not baseline:
        return 'no baseline: nothing compared'
    short = baseline[:7] if SHA.fullmatch(baseline) else baseline
    if kind == 'missing':
        return f'since {short}, not in this repository: nothing compared; {context or "run python -m flowguard new-task"}'
    if kind == 'base':
        return f'since {option} {short}'
    if kind == 'recorded':
        return f'since {short}, recorded by this run'
    if kind == 'HEAD':
        return f'since HEAD {short}'
    if ahead:
        return f'since {short}, {ahead} commit{"" if ahead == 1 else "s"} before HEAD'
    return f'since {short}' + (f', {context}' if context else '')


UNTOUCHED_COMPARISON = 'not touched by this change'
NOT_COMPARED_REVIEW = 'flowguard:not-compared:review'
NOT_COMPARED_SCOPE = 'flowguard:not-compared:scope'
NOT_COMPARED_UNFINISHED = 'flowguard:not-compared:unfinished'
# What a receipt written before 7.0 says of a changed function its comparison of every changed function observed: in
# how many tests it ran (NOT_COMPARED_TESTS and the count), or that it ran in none (NO_OBSERVED_CALL). 7.0 compares only
# agreements and writes neither; `not_compared_details` reads them, and `show --last` prints that count as it did.
NO_OBSERVED_CALL = 'ran in no test of this run'
NOT_COMPARED_TESTS = 'flowguard:not-compared:tests='
TEST_SELECTION_ALL = 'check:test selection used the full scope'


def not_compared_details(detail):
    """Read (group, observed test count, reasons) from a not compared line's detail: its group is 'scope' or
    'needs_review' by its markers, else 'unknown'. Only a receipt written before 7.0 holds a test count (exact
    NOT_COMPARED_TESTS, or NO_OBSERVED_CALL for none); a missing, invalid or conflicting count is unknown (None), not
    zero."""
    reasons, counts = [], set()
    for item in detail:
        if item.startswith(NOT_COMPARED_TESTS):
            value = item.removeprefix(NOT_COMPARED_TESTS)
            if value.isascii() and value.isdecimal() and len(value) <= 10:
                counts.add(int(value))
        elif item not in (NOT_COMPARED_REVIEW, NOT_COMPARED_SCOPE, NOT_COMPARED_UNFINISHED):
            reasons.append(item)
    tests = next(iter(counts)) if len(counts) == 1 else None
    if NO_OBSERVED_CALL in reasons:
        tests = 0
    if NOT_COMPARED_SCOPE in detail or MAP_CHECKS_NOT_RUN in reasons:
        group = 'scope'
    elif NOT_COMPARED_REVIEW in detail:
        group = 'needs_review'
    else:
        group = 'unknown'
    return group, tests, tuple(reasons)


def _untouched(line):
    return line.kind == 'not compared' and UNTOUCHED_COMPARISON in line.detail


def _coverage_visibility(line, functions, files, everything):
    """Keep old, located coverage gaps for inspection without including them in the ordinary block."""
    if line.kind != 'not compared':
        return line
    detail = line.detail
    marked = _untouched(line)
    if not marked and NOT_COMPARED_REVIEW not in detail and NOT_COMPARED_UNFINISHED not in detail:
        return line
    paths = {_path_of(place) for place in line.places if place}
    scope = NOT_COMPARED_SCOPE in detail or MAP_CHECKS_NOT_RUN in detail
    # An existing mark on a specific function comes from the producer's comparison of that function.
    touched = line.function in functions or (not (marked and line.function) and bool(paths & files))
    if scope or line.coverage_affected or touched:
        return replace(line, detail=tuple(item for item in detail if item != UNTOUCHED_COMPARISON)) if marked else line
    if not everything and not marked and (line.function or paths):
        return replace(line, detail=(*detail, UNTOUCHED_COMPARISON))
    return line


def review_expiry(line):
    return line.kind == 'before' and line.text.startswith(REVIEW_EXPIRED + ': ')


def review_expiry_count(count):
    return f'{count} review{"s" if count != 1 else ""} expired' if count else ''


# flowguard: rule standing-backlog
def standing_backlog(structure, legacy=None, *, expired=()):
    """One snapshot of open structure issues (ID and short name, priority order) and unreviewed legacy fallbacks.

    This is transport, not a finding. Reuse the receipt's existing Line shape so static checks, Vitest and
    show --last keep the same snapshot. Presentation decides which individual findings it duplicates.
    """
    structure = list(dict(structure).items())
    legacy = {key: legacy.get(key, 0) for key in ('total', 'broad', 'substitute', 'empty')} if legacy else {}
    if structure or legacy.get('total'):
        detail = (json.dumps([structure, legacy], separators=(',', ':')),)
        if expired := sorted(set(expired) & dict(structure).keys()):
            detail += (json.dumps(expired, separators=(',', ':')),)
        return Line('before', STANDING_BACKLOG, text=STANDING_BACKLOG, step=BACKLOG_STEP,
                    detail=detail)
    return None


# flowguard: rule standing-backlog
def _remaining_backlog(snapshot, shown):
    if snapshot is None:
        return [], {}, set()
    named = {line.name for line in shown if line.kind == 'before'}
    named.update(item.removeprefix('finding: ') for line in shown if line.kind == 'known'
                 for item in line.detail if item.startswith('finding: '))
    structure, legacy = json.loads(snapshot.detail[0])
    remaining = [(name, short) for name, short in structure if name not in named]
    expired = set(json.loads(snapshot.detail[1])) & dict(remaining).keys() if len(snapshot.detail) > 1 else set()
    return remaining, legacy, expired


# flowguard: rule standing-backlog
def _backlog_words(structure, legacy, expired=(), width=None, *, examples=True):
    """Keep the two totals first; fit priority names and risk counts in the space left by the action."""
    count, total = len(structure), legacy.get('total', 0)
    problem = f'{count} open structure issue{"s" if count != 1 else ""}' if count else ''
    if note := review_expiry_count(len(expired)):
        problem += f' ({note})'
    fallback = f'{total} unreviewed legacy fallback{"s" if total != 1 else ""}' if total else ''
    if not (problem or fallback):
        return ''
    names = [_unarrowed(' '.join(short.splitlines())) for _, short in structure[:PLACES]] if examples else []
    categories = [('broad', 'broad except', 'broad except'), ('substitute', 'substitute return', 'substitute'),
                  ('empty', 'empty body', 'empty')]
    available_risks = [(legacy[key], full, compact) for key, full, compact in categories if total and legacy.get(key)] \
        if examples else []
    risks = [f'{number} {full}' for number, full, _ in available_risks]

    def words():
        groups = [part + (f' ({", ".join(examples)})' if examples else '')
                  for part, examples in ((problem, names), (fallback, risks)) if part]
        return ', '.join(groups)

    if width is not None:
        while len(words()) > width and len(names) > 1:
            names.pop()
        if len(words()) > width:
            risks = [f'{number} {compact}' for number, _, compact in available_risks]
        while len(words()) > width and risks:
            risks.pop()
        if names and len(words()) > width:
            allowed = width - len(words()) + len(names[0])
            names = [names[0][:allowed - 3] + '...'] if allowed >= 4 else []
    return words()


# flowguard: rule standing-backlog
def _standing_line(snapshot, shown, width=WIDTH, *, examples=True):
    lead = f'before: {STANDING_BACKLOG}: '
    end = f' -> {BACKLOG_STEP}'
    words = _backlog_words(*_remaining_backlog(snapshot, shown), width - len(lead) - len(end), examples=examples)
    return lead + words + end if words else ''


def saved_backlog(snapshot, shown):
    """The saved run's remaining backlog and its complete list of structure IDs, after its detailed findings."""
    structure, legacy, expired = _remaining_backlog(snapshot, shown)
    words = _backlog_words(structure, legacy, expired)
    if not words:
        return []
    return [f'before: {STANDING_BACKLOG}: {words} -> {BACKLOG_STEP}',
            *(f'    {name}: {_unarrowed(short)}' for name, short in structure)]


def title(lines, *, baseline, kind, ahead=None, option='--flowguard-base', seconds, note='', baseline_context='',
          everything=False):
    """The first line of a run: `FlowGuard 4.3 (since 99f025e): 1 red, 2 known; 3.4 s`. Every kind is counted before
    the budget, red always, the others when there are any. The standing backlog, the `not checked in this run` lines and
    untouched comparisons of ordinary reports are outside the counts. `seconds` is FlowGuard's own work in the
    run.
    `note` puts a test failure or a limit on this run's coverage before the time. For a vitest run it can also say
    how long its preparation waited for another FlowGuard run's write to the cache
    (`common.waited_note`: `0 red; waited 9 s for .flowguard/cache/map.sqlite (another FlowGuard run was writing it);
    8.5 s`); '' when there is no note."""
    counts = Counter(line.kind for line in lines
                     if line.name != STANDING_BACKLOG and line.kind != NOT_CHECKED
                     and (everything or not _untouched(line)))
    told = [f'{counts["red"]} red', *(f'{counts[kind]} {kind}' for kind in KINDS[1:] if counts[kind])]
    return (f'FlowGuard {version()} ({baseline_label(baseline, kind, ahead, option, baseline_context)}): {", ".join(told)}'
            + (f'; {_one_line(note)}' if note else '') + f'; {seconds:.1f} s')


@dataclass
class PytestBatch:
    """The current batch's native verdict and ordinary tests, or just the exit if it did not report."""

    outcome: dict
    tests: dict | None = None
    selection: tuple = ()
    own_failure: bool = False
    agreement_stop: bool = False
    execution_failure: bool = False


def pytest_selectors(selection):
    """The ordinary selection reasons, without the intent-only and verdict entries in the receipt."""
    return tuple(reason for reason in selection
                 if reason not in ('ended early', 'collection failed', 'FlowGuard internal error',
                                   '--collect-only', '--setup-only', '--setup-plan')
                 and not reason.startswith(('no test ran (', '--flowguard-rules'))
                 and not (reason.startswith('selected ') and reason.endswith(' intent items')))


def _pytest_item(entry):
    executions = entry.get('executions', (entry,))
    finals = [execution for execution in executions if 'rerun' not in execution['phases'].values()]
    # Retried reports can show a body that started, but only a final report shows a failed item.
    ran = sum(execution['phases'].get('call') not in (None, 'skipped') or bool(execution.get('subtests'))
              for execution in finals)
    if not ran and not finals:
        ran = int(any('call' in execution['phases'] for execution in executions))
    failed = sum(any(status == 'failed' and phase not in execution.get('flowguard_errors', ())
                     for phase, status in execution['phases'].items())
                 or any(status == 'failed' and index not in execution.get('flowguard_subtest_errors', ())
                        for index, status in enumerate(execution.get('subtests', ())))
                 for execution in finals)
    skipped = sum('skipped' in execution['phases'].values() for execution in finals)
    xfailed = sum('xfailed' in execution['phases'].values() for execution in finals)
    selected = entry.get('selected_count', int(entry['selected'] is True))
    reported = entry.get('reported_count', int(any(execution['phases'] or execution.get('subtests')
                                                 for execution in executions)))
    own = any(execution.get('flowguard_errors') or execution.get('flowguard_subtest_errors') for execution in finals)
    return selected, min(ran, reported), min(failed, reported), min(skipped, reported), min(xfailed, reported), reported, own


def complete_pytest_observation(tests, *, selected_only=False):
    """All selected tests accounted for and at least one real test body observed."""
    if not tests['selection_known'] or tests['collection_errors']:
        return False
    any_ran = False
    for entry in tests['items'].values():
        if selected_only and entry['selected'] is False and not entry.get('phases') and 'executions' not in entry:
            continue
        selected, ran, _, skipped, xfailed, reported, own = _pytest_item(entry)
        if not selected or reported != selected or ran + skipped + xfailed < selected or own:
            return False
        any_ran |= bool(ran)
    return any_ran


def edit_summary(missed, unobserved):
    def source_order(place):
        # A file's line 3 comes before line 13, including when a column disambiguates two definitions.
        return re.sub(r':([0-9]+)(?=[: ])', lambda m: ':' + m[1].zfill(12), place)

    summary = {}
    if places := sorted(missed, key=source_order):
        summary['missed'] = places
    if unobserved:
        summary['unobserved'] = sorted(unobserved)
    return summary or None


def untested_edits(batches):
    """An edit reached in any ordinary batch is not missing from the combined run."""
    missed, unobserved = None, set()
    for batch in batches:
        if batch and 'unavailable' in batch:
            return batch
        unobserved.update((batch or {}).get('unobserved', ()))
        absent = set((batch or {}).get('missed', ()))
        missed = absent if missed is None else missed & absent
    return edit_summary(missed or (), unobserved)


def pytest_test_report(batches, *, check=False):
    """Title note and optional tests line, based only on ordinary evidence from this invocation."""
    if not batches:
        return ('no project tests run' if check else ''), ''
    items, deselected, collections = {}, set(), set()
    selectors = tuple(dict.fromkeys(reason for batch in batches for reason in pytest_selectors(batch.selection)))
    modes = {batch.outcome.get('mode') for batch in batches}
    if modes <= {'--collect-only', '--setup-plan'} and all(
            not (batch.outcome['exit'] or batch.own_failure or batch.execution_failure) for batch in batches):
        return '', ''
    known = all(batch.tests is not None and batch.tests['selection_known'] for batch in batches)
    for batch in batches:
        if batch.tests is None:
            continue
        collections.update(batch.tests['collection_errors'])
        for node, entry in batch.tests['items'].items():
            if entry['selected'] is False and not entry.get('phases') and 'executions' not in entry:
                deselected.add(node)
                continue
            counts = _pytest_item(entry)
            # The same ID can occur in several current batches. Keep a failure even after a later pass.
            items[node] = tuple(map(max, zip(items[node], counts))) if node in items else counts
    selected, ran, failed, skipped, xfailed, reported, own = map(sum, zip((0, 0, 0, 0, 0, 0, 0), *items.values()))
    excluded = len(deselected - items.keys())
    unknown = any(batch.tests is None for batch in batches)
    early_batches = [batch for batch in batches if 'ended early' in batch.selection or batch.outcome['exit'] in (2, 3)]
    early = bool(early_batches)
    own_failure = any(batch.own_failure for batch in batches)
    execution_failure = own or any(batch.execution_failure for batch in batches)
    native_empty = any(batch.outcome['exit'] in (4, 5) for batch in batches)
    setup_only = modes == {'--setup-only'}
    no_body = bool((skipped or xfailed) and not ran)
    partial = bool(selectors or excluded or early or unknown or collections or native_empty or setup_only or no_body)
    note = ''
    if early and len(batches) == 1:
        note = f'run ended early (exit {batches[0].outcome["exit"]})'
        if known and selected and not collections:
            note += f': {ran} of {selected} selected test{"s" * (selected != 1)} ran'
            if ran < selected:
                note += ', the rest not checked'
    elif failed:
        note = f'{failed} test{"s" * (failed != 1)} failed'
    elif setup_only:
        note = 'no test body ran (--setup-only)'
    elif early or unknown:
        note = 'run ended early'
    elif native_empty:
        note = 'no test ran'
    elif no_body:
        note = 'no test body ran'
    elif partial and known and selected:
        size = f'{selected} of {selected + excluded}' if excluded else str(selected)
        note = f'partial run ({size} test{"s" * (selected + excluded != 1)} selected)'
    elif check and not ran:
        note = 'no project tests run'
    other_stop = any(not batch.agreement_stop for batch in early_batches)
    if not (failed or other_stop or unknown or collections or native_empty or setup_only or own_failure or execution_failure
            or no_body and not early):
        return note, ''
    if setup_only:
        parts = ['no test body ran (--setup-only)']
        if failed:
            parts.append(f'{failed} failed during setup or teardown')
    elif known and selected and not collections:
        parts = [f'{ran} of {selected} selected ran, {failed} failed']
    elif ran or failed:
        parts = [f'{ran} ran, {failed} failed']
    elif unknown and not native_empty:
        parts = ['pytest did not give a test result']
    else:
        parts = ['no test ran']
    if collections:
        count = len(collections)
        parts.append(f'{count} collection error{"s" * (count != 1)}')
    if skipped:
        parts.append(f'{skipped} skipped')
    if xfailed:
        parts.append(f'{xfailed} xfailed')
    if selected > reported and early:
        unreported = selected - reported
        parts.append(f'{unreported} selected test{"s" * (unreported != 1)} did not run')
    if excluded:
        filters = [reason for reason in selectors if reason.startswith(('-k ', '-m ', '--deselect', '--lf'))]
        how = f' ({", ".join(filters)})' if filters else ''
        parts.append(f'{excluded} deselected{how} not run')
    if own_failure:
        parts.append('FlowGuard failed while recording its verdict')
    if execution_failure:
        parts.append(FLOWGUARD_PYTEST_FAILURE)
    if len(batches) > 1:
        if unknown:
            missing = sum(batch.tests is None for batch in batches)
            parts.append(f'{missing} pytest batch{"es" * (missing != 1)} did not give a test result')
        parts.append(f'across {len(batches)} pytest batches')
    return note, 'tests: ' + '; '.join(parts) + (' -> ' + RUN_FULL_SUITE if partial else '')


def _impact_priority(line):
    if line.rule_site:
        return -1
    if line.name.startswith(('rule.', 'rules:rule.', 'rule-site:rule.')):
        return 0
    return 1 if line.name.startswith(COPY_PEER_NOTICE) else 2


def _daily_reds(lines, names):
    """Show one complete finding from each family first, then the remaining findings in their original order."""
    first, rest = {}, []
    for line in lines:
        family = line.family or family_of(line.name) or 'other'
        if family in first:
            rest.append((family, line))
        else:
            first[family] = line
    ordered = [*first.items(), *rest]
    for _, line in ordered[:RED_LINES]:
        yield _said(line, names, cap=False)
    if hidden := ordered[RED_LINES:]:
        counts = ', '.join(f'{count} {family}' for family, count in Counter(family for family, _ in hidden).items())
        yield f'red: +{len(hidden)} more ({counts}) -> {MORE}'


def render_block(lines, *, title, everything=False, files=(), tests_line=''):
    """Render the headline, an existing tests-status line if supplied, and the findings.

    Ordinary reports show up to five complete reds, every loosening, and a compact line per remaining kind.
    Full reports keep all reds. The complete findings and untouched runtime refusals stay in the receipt.
    """
    lines = tuple(lines)
    snapshot = next((line for line in lines if line.name == STANDING_BACKLOG), None)
    lines = sorted((line for line in lines if line.name != STANDING_BACKLOG and (everything or not _untouched(line))),
                   key=lambda line: KINDS.index(line.kind))
    names = _short_paths((path for line in lines for path in map(_path_of, line.places) if path), files, rooted=not everything)
    groups = defaultdict(list)
    for line in lines:
        groups[line.kind].append(line)
    groups['impact'].sort(key=_impact_priority)
    out = [title, tests_line] if tests_line else [title]
    test_step = RUN_FULL_SUITE if tests_line.endswith(' -> ' + RUN_FULL_SUITE) else ''
    if everything:
        backlog = _standing_line(snapshot, lines)
        for kind in KINDS[:-1]:
            rows = [(_said(line, names, cap=False), (line,)) for line in groups[kind]]
            if rows and kind in ('recorded', NOT_CHECKED):
                out.append(_compact_kind(kind, rows, names, None, step_reported=test_step if kind == NOT_CHECKED else ''))
            else:
                out.extend(text for text, _ in rows)
            if kind == 'before' and backlog:
                out.append(backlog)
        out += _not_compared_block(groups['not compared'], names, everything=True)
        return '\n'.join(out)
    for kind in _COMPACT_ORDER:
        if kind == 'red':
            out.extend(_daily_reds(groups[kind], names))
            continue
        if kind == 'loosened':
            out.extend(_said(line, names, cap=False) for line in groups[kind])
            continue
        if kind == 'not compared':
            sections = _not_compared_block(groups[kind], names, with_sources=True)
        else:
            sections = [('', (line,)) if line.rule_site else (_said(line, names, cap=False), (line,))
                        for line in groups[kind]]
        if kind == 'before' and snapshot and any(review_expiry(line) for line in groups[kind]):
            out.append(_daily_review_expiry(sections, names, snapshot))
            continue
        standing = _standing_line(snapshot, ()) if kind == 'before' else ''
        if standing:
            sections.insert(0, (standing, ()))
        if sections:
            out.append(_compact_kind(kind, sections, names, snapshot if standing else None,
                                     step_reported=test_step if kind == NOT_CHECKED else ''))
    return '\n'.join(out)


def _daily_review_expiry(sections, names, snapshot):
    """Give a touched review first claim on detail space after the two backlog totals."""
    sections = sorted(sections, key=lambda section: not review_expiry(section[1][0]))
    standing = _standing_line(snapshot, (), examples=False)
    prefix = [(standing, ())]
    rendered = _compact_kind('before', [*prefix, *sections], names, snapshot)
    if REVIEW_EXPIRED + ': ' in rendered:
        return rendered
    compact = []
    for text, (line,) in sections:
        if review_expiry(line):
            heading = line.text.partition('): ')[0] + ')'
            text = 'before: ' + heading
        compact.append((text, (line,)))
    rendered = _compact_kind('before', [*prefix, *compact], names, snapshot)
    if REVIEW_EXPIRED + ': ' in rendered:
        return rendered
    compact = [(f'before: {REVIEW_EXPIRED}: {line.name}' if review_expiry(line) else text, (line,))
               for text, (line,) in compact]
    return _compact_kind('before', [*prefix, *compact], names, snapshot)


def _compact_kind(kind, sections, names, snapshot, *, details=MORE, step_reported=''):
    """Fit whole findings in order and leave any overflow in the existing receipt. `+N more: CMD` counts the findings
    the line does not show at all (`_more`); a first finding too long for the line on its own is cut to fit. Where it
    is the line's only finding, it ends with `...` and the pointer, never a count (a cut finding read `+1 more`):
    `impact: copies fee: a.py:fee and b.py:fee differ -> they resemble (structural similarity 1.00)... more: CMD`."""
    prefix = kind + ': '
    parts, steps = [], set()
    comparison_action = ''
    mixed_routes = kind == NOT_CHECKED and len(
        {line.step for _, lines in sections for line in lines}) > 1
    for text, findings in sections:
        if findings and findings[0].rule_site:
            text, cost = _rule_site_report(findings[0], names)
            parts.append((text.removeprefix(prefix), cost - len(prefix), findings, ()))
            continue
        body = text.removeprefix(prefix)
        evidence, arrow, step = body.rpartition(' -> ')
        if step_reported and arrow and step == step_reported:
            body = evidence
        elif mixed_routes and arrow and step != RUN_FULL_SUITE:
            body = f'{evidence} [{_ROUTES.get(step, "check by hand")}]'
        elif arrow and len(sections) > 1:
            if kind == 'not compared' and step in _COMPARISON_STEPS:
                body = evidence
                if not comparison_action and step in _COMPARISON_ACTIONS:
                    comparison_action = step
            elif step in steps and (kind == NOT_CHECKED or step.startswith('every-task block: ')):
                body = evidence
            steps.add(step)
        paths = {path for line in findings for place in line.places if (path := _path_of(place))}
        protected = (*paths, *(names.get(path, path) for path in paths))
        parts.append((body, _width(body, protected), findings, protected))

    separator = ' | '
    total_width = len(prefix) + sum(width for _, width, _, _ in parts) + len(separator) * (len(parts) - 1)
    limit_names = kind == 'recorded' and len(parts) > 2
    if total_width <= WIDTH and not limit_names:
        text = prefix + _compact_steps((body, findings and findings[0].rule_site) for body, _, findings, _ in parts)
        if comparison_action and ' -> ' not in text and total_width + 4 + len(comparison_action) <= WIDTH:
            return text + ' -> ' + comparison_action
        return text

    more = sum(len(findings) for _, _, findings, _ in parts)
    width = len(prefix)
    shown = []
    for body, cost, findings, protected in parts:
        if limit_names and len(shown) == 2:
            break
        count = len(findings)
        joining = len(separator) if shown else 0
        remaining = more - count
        suffix = f' +{remaining} more: {details}' if remaining else ''
        if width + joining + cost + len(suffix) > WIDTH:
            if kind == 'not compared' and findings and (spot := _compact_comparison(findings[0], names)):
                count = 1
                remaining = more - count
                suffix = _more(remaining, details)
                if width + joining + _width(spot, protected) + len(suffix) <= WIDTH:
                    shown.append((spot, False))
                    width += joining + _width(spot, protected)
                    more = remaining
                    continue
            if not shown:
                suffix = _more(remaining, details)
                if findings and findings[0].rule_site:
                    # The exact quote and its decision step are indivisible. Use the ordinary receipt link
                    # when it fits, or just count the findings left to that receipt.
                    suffixes = (suffix, f' +{remaining} more') if remaining else ('',)
                    return _rule_site_report(findings[0], names, suffixes)[0]
                if snapshot is not None:
                    return _standing_line(snapshot, (), WIDTH - len(suffix)) + suffix
                end = '' if remaining else CUT        # with others left out, `+N more` already points past this one
                size = WIDTH - len(prefix) - len(end) - len(suffix)
                places = tuple(_shorten(place, (place,), names) for line in findings for place in line.places if place)
                cut = _compact_detail(prefix, body, size, protected, places)
                return prefix + (cut.rstrip('.') + end if end else cut) + suffix
            break
        shown.append((body, findings and findings[0].rule_site))
        width += joining + cost
        more = remaining
    return prefix + _compact_steps(shown) + _more(more, details)


CUT = '...'         # the end of a line's only finding shortened to fit it, wherever it gave way (a full stop it ended
                    # with becomes part of it); where its middle gave way, `...` stands there too


def _more(unshown, details):
    """The end of a line that leaves part of its findings to the full report (`details`): `+N more: CMD`, N the
    findings it does not show at all; ` more: CMD` where it shows each of them, one cut or shortened to fit."""
    return f' +{unshown} more: {details}' if unshown else f' more: {details}'


def render_record_changes(lines, *, names=None, details=MORE):
    """Render every loosening and the compact record summary for the standalone ledger and full static views."""
    if names is None:
        names = _short_paths(path for line in lines for place in line.places if (path := _path_of(place)))
    yield from (_said(line, names, cap=False) for line in lines if line.kind == 'loosened')
    notices = [(_said(line, names, cap=False), (line,)) for line in lines if line.kind == 'recorded']
    if notices:
        yield _compact_kind('recorded', notices, names, None, details=details)


# How a `not checked in this run` item of a line whose items have different steps says who checks it.
_ROUTES = {AGREEMENT_PLUGIN_STEP: 'project tests', UNREACHED_STEP: 'run or add a test', VITEST_STEP: 'Vitest adapter'}


def _compact_steps(parts):
    """Keep the arrow a single separator before the selected findings' actions."""
    bodies, steps = [], {}
    for part, exact in parts:
        body, arrow, step = part.rpartition(' -> ')
        evidence = body if arrow else part
        bodies.append(evidence if exact else evidence.replace(' -> ', ': '))
        if arrow:
            steps[step] = None
    return ' | '.join(bodies) + (' -> ' + '; '.join(steps) if steps else '')


_COMPARISON_ACTIONS = ('run their tests or check these items',)
_COMPARISON_STEPS = frozenset((NOT_COMPARED_STEP, *_COMPARISON_ACTIONS))


def _compact_comparison(line, names):
    """Where the shared wording will not fit, name a concrete unverified agreement or check with a short reason."""
    group, _, _ = not_compared_details(line.detail)
    if group != 'needs_review' or NOT_COMPARED_UNFINISHED in line.detail:
        return ''
    return f'{_shorten(_not_compared_subject(line), line.places, names)} (unverified)'


def _compact_detail(prefix, body, size, paths, places):
    """Keep the evidence and any complete next step that fits before the full-report link."""
    evidence, arrow, step = body.rpartition(' -> ')
    if not arrow:
        evidence = body
    if _width(evidence, paths) <= size:
        # Keep a complete pointer even when its alternatives only fit in the full report.
        actions = ((step, step.partition(', ')[0], step.rpartition(' on ')[0])
                   if step.startswith('flowguard: rule ') else (step, step.partition('; ')[0]))
        for action in actions:
            if action and _width(evidence + arrow + action, paths) <= size:
                return evidence + arrow + action
        return evidence
    variants = (evidence, body) if prefix == 'changed: ' and _KEYED.search(evidence) else (body, evidence)
    for full in variants:
        capped = _cap(prefix + full, paths, places, limit=size + len(prefix), paths_only=True).removeprefix(prefix)
        if _width(capped, paths) <= size:
            return capped
    if signatures := _signatures(evidence, places):
        if summary := _compact_signatures(signatures, size, paths):
            return summary
    if prefix == 'impact: ' and (clauses := _compact_impact(evidence, size, paths)):
        return clauses

    protected = {piece for piece in (*paths, *places) if piece}
    tokens = sorted(protected, key=len, reverse=True)
    pattern = '(' + '|'.join(map(re.escape, tokens)) + ')' if tokens else None
    pieces = [[piece, None if piece in protected else 0]
              for piece in (re.split(pattern, evidence) if pattern else (evidence,)) if piece]
    _give(pieces, 0, 4, _width(evidence, paths) - size)
    bounded = ''.join(piece for piece, _ in pieces)
    if _width(bounded, paths) <= size:
        return bounded
    clipped = []
    room = size - len('...')
    for piece, rank in pieces:
        cost = _width(piece, paths)
        if cost > room:
            if rank is not None:
                clipped.append(piece[:room].rstrip())
            break
        clipped.append(piece)
        room -= cost
    return ''.join(clipped).rstrip() + '...'


def _compact_signatures(signatures, size, paths):
    """If the signatures cannot fit whole, keep whole copy names and their relationship."""
    head, *copies, tail = signatures
    counted = re.search(r'(\d+) other cop', tail)
    total = len(copies) + (int(counted[1]) if counted else 0)
    for count in range(len(copies), 0, -1):
        more = total - count
        other = f' and {more} other cop{"y" if more == 1 else "ies"}' if more else ''
        names = ', '.join(place for place, *_ in copies[:count])
        said = f'{head}{names}{other} take different parameters'
        if _width(said, paths) <= size:
            return said
    return ''


def _compact_impact(evidence, size, paths):
    """Where all writer changes will not fit, retain whole statements of what moved or changed."""
    clauses = _clauses(evidence)
    important = {'moved': 0, 'via': 0, 'change': 1, 'hidden': 1, 'new-writers': 1, 'kept': 2}
    if not any(kind in ('moved', 'via') for kind, _, _ in clauses):
        return ''
    # A conditional helper or a move phrased as “its writes” needs the caller and fields.
    dependent = {index for index, (kind, _, text) in enumerate(clauses)
                 if kind == 'via' or (kind == 'moved' and text.startswith('its writes of '))}
    needs_subject = clauses[0][0] == 'change' and bool(dependent)
    ranked = sorted(enumerate(clauses),
                    key=lambda item: -1 if needs_subject and item[0] == 0 else important.get(item[1][0], 3))
    shown = {}
    room = size
    for index, (kind, fields, text) in ranked:
        if kind not in important or (needs_subject and index in dependent and 0 not in shown):
            continue
        joining = len('; ') if shown else 0
        if _width(text, paths) + joining > room and kind in ('moved', 'via', 'change'):
            head, model, names, tail = fields
            text = head + _fields_counted(names, names.split(', ', 1)[0], model) + tail
        if _width(text, paths) + joining <= room:
            shown[index] = text
            room -= _width(text, paths) + joining
    summary = '; '.join(shown[index] for index in sorted(shown))
    if needs_subject and any(clauses[index][0] == 'moved' and index not in shown for index in dependent):
        return _compact_move_changes(clauses, size, paths) or summary
    return summary


def _compact_move_changes(clauses, size, paths):
    """Fit the move alongside the caller and other changes by counting dropped writes and shortening the call clause."""
    parts = []
    for kind, fields, text in clauses:
        if kind in ('callers', 'counts'):
            continue
        if kind == 'moved' and text.startswith('its writes of '):
            text = 'writes' + fields[3].replace(', which it calls (', ' (', 1)
        elif kind == 'change' and text.startswith('no longer writes '):
            count = len(fields[2].split(', '))
            text = f'drops {count} write{"s" if count != 1 else ""}'
        elif text.startswith('now deletes '):
            text = text.removeprefix('now ')
        parts.append(text)
    compact = '; '.join(parts)
    return compact if _width(compact, paths) <= size else ''


HEALTH_WIDTH = 8_000
_HEALTH_GROUPS = {
    'legacy-log': ('Legacy fallbacks that only log', 'A caller may carry on after a failure.'),
    'legacy-substitute': ('Legacy fallbacks that substitute a value', 'An error can look like a valid result.'),
    'legacy-callback': ('Legacy fallbacks with a handoff', 'Check that every caller receives the error.'),
    'legacy-empty': ('Legacy fallbacks with an empty body', 'An error can disappear silently.'),
    'legacy-other': ('Other legacy fallbacks', 'Check what the caller sees on failure.'),
    'legacy-unclear': ('Legacy fallbacks with incomplete evidence', 'Check the registration against its source.'),
    'writers': ('Fields without a writers agreement', 'Shared writes lack a rule. Number is writer files.'),
    'values': ('Values outside the declared set', 'A written value might be rejected or handled incorrectly.'),
    'pair': ('Changes with a missing partner', 'Fields that should move together were written separately.'),
    'delete': ('Deletes with dependent rows', 'Dependent rows may remain.'),
    'columns': ('Column differences', 'Schema column lists differ.'),
    'ondelete': ('Deletion rule differences', 'Schema delete rules differ.'),
    'declarations': ('Declaration differences', 'Same name, different values.'),
    'copies': ('Similar copies', 'Separate implementations may disagree.'),
    'uncreated': ('Rows without a mapped creator', 'Check where these rows come from.'),
    'labels': ('Label differences', 'Shared labels differ.'),
}
_HEALTH_ORDER = {category: position for position, category in enumerate(_HEALTH_GROUPS)}
_HEALTH_STATUS = {'reviewed': ' [reviewed]', 'unavailable': ' [evidence unavailable]'}


def render_health_block(lines, *, title, files=(), inventory=()):
    """The full static review: show each historical ID once and keep current reds and coverage gaps in full.

    Owners supply current inventory facts and save complete lines before this view applies its terminal budget.
    Required lines can exceed that budget by themselves. Whole remaining rows go to the existing full report.
    """
    items = {item.name: item for item in inventory}
    lines = sorted(lines, key=lambda line: KINDS.index(line.kind))
    paths = {_path_of(place) for line in lines for place in line.places if _path_of(place)}
    for item in items.values():
        paths.update(map(_path_of, filter(None, item.places)))
    files = set(files)
    names = _short_paths(paths, files)
    locations = _short_paths(paths, files, rooted=True)
    required = [title, *(_said(line, names, cap=False) for line in lines if line.kind == 'red')]
    required.extend(render_record_changes(lines, names=names))
    compared = [line for line in lines if line.kind == 'not compared']
    required.extend(_not_compared_block(compared, names, everything=True))
    unchecked = [(_said(line, names, cap=False), (line,)) for line in lines if line.kind == NOT_CHECKED]
    if unchecked:
        required.append(_compact_kind(NOT_CHECKED, unchecked, names, None))
    reviewed = {item.name for item in items.values() if item.state == 'reviewed'}
    expired = {line.name for line in lines if review_expiry(line)} & items.keys()
    other = [line for line in lines if line.kind not in ('red', *_RECORD_NOTICES, 'not compared', NOT_CHECKED) and
             line.name != STANDING_BACKLOG and (line.kind != 'before' or line.name not in items or review_expiry(line)) and
             (line.kind != 'known' or line.name not in reviewed)]

    guidance = []
    review_step = ('Rows marked * support: python -m flowguard known add "<ID>" --act reviewed '
                   '--why "<reason>" --evidence "<proof>".')
    if items:
        historical = [item for item in items.values() if item.state != 'reviewed']
        legacy = sum(item.category.startswith('legacy-') for item in historical)
        count = len(historical) - legacy
        qualifier = f' ({review_expiry_count(len(expired))})' if expired else ''
        guidance.append(f'Historical findings (non-blocking): {count} open structure{qualifier}, {legacy} unreviewed legacy.')
        guidance.append('Details: python -m flowguard show "<ID>".')
        if any(item.can_review and item.state == 'open' for item in items.values()):
            guidance.append(review_step)
        if legacy:
            guidance.append('Record a legacy review in .flowguard/ledger.toml and run python -m flowguard ledger check.')
    elif snapshot := next((line for line in lines if line.name == STANDING_BACKLOG), None):
        if remaining := _standing_line(snapshot, other):
            guidance.append(remaining)

    groups, shared = _health_groups((item for item in items.values() if item.name not in expired), locations)
    header = required + guidance
    optional = [_said(_health_advisory(line), names, cap=False) for line in other]
    body, _, _ = _health_body(groups, shared, optional)
    if _health_size(header) + _health_size(body) <= HEALTH_WIDTH:
        return '\n'.join(header + body)

    optional = [_health_advisory_id(line, locations) for line in other]
    body, _, _ = _health_body(groups, shared, optional)
    if _health_size(header) + _health_size(body) <= HEALTH_WIDTH:
        return '\n'.join(header + body)

    remaining = len(items) - len(expired) + len(other)
    overflow = f'+{remaining} more: {MORE} --full'
    available = HEALTH_WIDTH - _health_size(header) - _health_size((overflow,))
    if available < 0:
        return '\n'.join(required + ([overflow] if remaining else []))
    body, omitted, reviewable = _health_body(groups, shared, optional, budget=available)
    if not reviewable and review_step in header:
        header.remove(review_step)
    if omitted:
        body.append(f'+{omitted} more: {MORE} --full')
    return '\n'.join(header + body)


def _health_advisory(line):
    if line.step in (BEFORE_STEP, KNOWN_STEPS['leave']):
        return replace(line, step='use the full report to review the recorded context')
    return line


def _health_position(places, names, identifier):
    place = next(filter(None, places), '')
    if not place:
        return ''
    location = identifier.partition(':')[2]
    if location == place or location.startswith((place + ':', place + '~')):
        return ''  # the displayed ID already names this full place
    path, separator, symbol = place.partition(':')
    return names.get(path, path) + separator + symbol


def _health_advisory_id(line, names):
    if line.name.startswith('docs:reference:'):
        return _said(line, names, cap=False)
    place = _health_position(line.places, names, line.name)
    label = REVIEW_EXPIRED + ': ' if review_expiry(line) else ''
    return f'{line.kind}: {label}{line.name}' + (f' @{place}' if place else '')


def _health_size(rows):
    return sum(len(row.encode('utf-8', errors='backslashreplace')) + 1 for row in rows)


def _health_groups(items, names):
    counts = Counter()
    groups = defaultdict(list)
    def order(item):
        return (item.state == 'reviewed', _HEALTH_ORDER.get(item.category, len(_HEALTH_ORDER)), item.category,
                -(item.count or 0), item.name)
    for item in sorted(items, key=order):
        label = f'  {item.name}' + (f' {item.count}' if item.count is not None else '')
        reviewable = item.can_review and item.state == 'open'
        label += _HEALTH_STATUS.get(item.state, ' *' if reviewable else '')
        place = _health_position(item.places, names, item.name)
        if place:
            counts[place] += 1
        group = 'reviewed' if item.state == 'reviewed' else item.category
        groups[group].append((label, place, reviewable))
    shared = {}
    for place, count in sorted(counts.items(), key=lambda entry: (-entry[1], entry[0])):
        key = f'#{len(shared) + 1}'
        footnote = f'  {key} {place}'
        if _health_size((footnote,)) + count * _health_size((key,)) < count * _health_size((place,)):
            shared[place] = key, footnote
    headings = []
    for category, rows in groups.items():
        label, reason = (_HEALTH_GROUPS.get(category, (category, 'Review the current source evidence.')) if category != 'reviewed'
                         else ('Reviewed historical findings', 'The full report keeps the recorded evidence.'))
        headings.append((f'{label} ({len(rows)}): {reason}', rows))
    return headings, shared


def _health_body(groups, shared, optional, *, budget=None):
    out, footnotes = [], {}
    heading = 'Shared positions:'
    room = float('inf') if budget is None else budget
    omitted, reviewable = 0, False
    for line in optional:
        cost = _health_size((line,))
        if cost <= room:
            out.append(line)
            room -= cost
        else:
            omitted += 1
    for label, rows in groups:
        started = False
        for text, place, can_review in rows:
            position, footnote = shared.get(place, (place, ''))
            line = text + (f' @{position}' if position else '')
            additions = [line] if started else [label, line]
            notes = [] if not footnote or place in footnotes else [footnote] if footnotes else [heading, footnote]
            cost = _health_size(additions) + _health_size(notes)
            if cost > room:
                omitted += 1
                continue
            out.extend(additions)
            reviewable |= can_review
            if notes:
                footnotes[place] = footnote
            started = True
            room -= cost
    if footnotes:
        out.extend((heading, *footnotes.values()))
    return out, omitted, reviewable


def sealed_verdict(reason):
    """What stopped a sealed comparison, without printing error text in the daily block."""
    text = reason.removeprefix('not compared: ')
    prefix = 'baseline: ' if text.startswith('baseline: ') else ''
    if text.startswith(prefix + 'sealed execution failed:'):
        return prefix + 'failed'
    if text.startswith(prefix + 'sealed execution timed out ('):
        return prefix + 'timed out'
    return ''


def _not_compared_block(lines, names, *, everything=False, with_sources=False):
    from .sources import unreadable_reason

    groups = defaultdict(list)
    unreadable_sources, unfinished = [], []
    for line in lines:
        group, _, reasons = not_compared_details(line.detail)
        if verdicts := {reason: label for reason in reasons if (label := sealed_verdict(reason))}:
            # Shorten only the rendered copy. Keep the original refusal in the saved receipt.
            detail = tuple(dict.fromkeys(verdicts.get(item, item) for item in line.detail))
            line = replace(line, detail=detail)
            reasons = not_compared_details(detail)[2]
            if group == 'needs_review' or everything:
                label = ' / '.join(dict.fromkeys(verdicts.values()))
                line = replace(line, text=f'{line.text} ({label})')
        if NOT_COMPARED_UNFINISHED in line.detail:
            unfinished.append(replace(line, text=f'{line.text} ({reasons[0]})') if reasons else line)
        elif group == 'needs_review' and (source := unreadable_reason(reasons)):
            fact, _, step = source.rpartition(' -> ')
            unreadable_sources.append(replace(line, text=f'{line.text} ({fact})', step=step))
        else:
            groups[group].append(line)
    out = []
    for line in groups['scope']:
        subject = _not_compared_subject(line)
        if line.name == TEST_SELECTION_ALL:
            out.append((_said(line, names, cap=False), (line,)))
        elif line.name == 'not compared:' + VITEST_RECORDING_INCOMPLETE:
            reasons = not_compared_details(line.detail)[2]
            text = f'{subject}: ' + '; '.join(_one_line(reason) for reason in reasons)
            out.append((_said(replace(line, text=text), names, cap=False), (line,)))
        else:
            reasons = not_compared_details(line.detail)[2]
            if not everything and reasons:
                subject += ' (' + '; '.join(map(_unarrowed, reasons)) + ')'
            out.append((_said(replace(line, text=subject), names, cap=False), (line,)))
    out += [(_said(line, {}, cap=False), (line,)) for line in unfinished]   # a test selector needs its exact path
    out += [(_said(line, names, cap=False), (line,)) for line in unreadable_sources]
    label, step = 'unverified agreements or checks', 'run their tests or check these items'
    if everything:
        out.extend((_not_compared_named([line], names, label, step), (line,)) for line in groups['needs_review'])
    elif listed := groups['needs_review']:
        out.append((_not_compared_named(listed, names, label, step), listed))
    unknown = groups['unknown']
    if everything:
        out.extend((_said(line, names, cap=False), (line,)) for line in unknown)
    elif unknown:
        out.append((_summary(unknown, names), unknown))
    return out if with_sources else [text for text, _ in out]


def _not_compared_named(lines, names, label, step):
    """Name every item and its location, with one reason for the group."""
    steps = {line.step if line.step and line.step != NOT_COMPARED_STEP else step for line in lines}
    if len(steps) == 1:
        step = _one_line(next(iter(steps)))
    subjects = [_shorten(_not_compared_subject(line), line.places, names) for line in lines]
    return f'not compared: {", ".join(subjects)} ({label}) -> {step}'


def _not_compared_subject(line):
    subject = _unarrowed(line.text)
    if line.places and not any(place and place in subject for place in line.places):
        subject += f' ({line.places[0]})'
    return subject


REASONS_KEPT = 40           # characters the reasons of the not compared line keep at least before its items are counted


def _summary(lines, names):
    """The one `not compared` line: what was not compared (one by name, a function by its own (`_function_named`); up
    to three named after their count, more counted as functions, or items when not every one is a function) and why,
    the most common reason first (each line's reasons are its detail). It keeps WIDTH characters besides its paths and
    places (`_width`), and an item is never cut: the reasons give way in their middle, down to REASONS_KEPT characters,
    and when the named items leave less room than that they are counted (`3 items`). A single item keeps its name and
    place: its reasons give way first, then its own text before its place, in its middle (`_fit`)."""
    details = [not_compared_details(line.detail)[2] for line in lines]
    ranked = _ranked_reasons(details)
    effects = [reason for reasons in details for reason in reasons if 'whose initialization writes' in reason]
    effects = list(dict.fromkeys(effects))
    if effects:
        said = effects[0] + (f' and {len(effects) - 1} more (show --last)' if len(effects) > 1 else '')
        return _summary_subjects(lines, names, said)
    noun = 'function' if all(line.function for line in lines) else 'item'
    python = all(line.places and _path_of(line.places[0]).endswith('.py') for line in lines)
    if noun == 'function' and python and 1 < len(lines) <= PLACES and len(ranked) > 1:
        items = [f'{line.function.rpartition(":")[2]}: {_reason(reasons[0])}'
                 for line, reasons in zip(lines, details) if reasons]
        named = f'not compared: {len(lines)} functions (' + '; '.join(items) + f') -> {NOT_COMPARED_STEP}'
        if len(named) <= WIDTH:
            return named
    return _summary_subjects(lines, names, _reason_summary(ranked))


def _ranked_reasons(details):
    reasons = Counter()
    for entry in details:
        reasons.update(dict.fromkeys(_reason(reason) for reason in entry or ('no reason recorded',)).keys())
    return [reason for reason, _ in reasons.most_common()]


def _reason_summary(ranked):
    if len(ranked) == 1:
        return ranked[0]
    if len(ranked) == 2:
        return f'{ranked[0]}, or {ranked[1]}'
    return f'{ranked[0]}, {ranked[1]}, or {len(ranked) - 2} other reason{"s" * (len(ranked) > 3)}'


def _summary_subjects(lines, names, said):
    noun = 'function' if all(line.function for line in lines) else 'item'
    subjects = [_shorten(_unarrowed(_function_named(line)), line.places, names) for line in lines]
    counted = f'{len(lines)} {noun}{"s" * (len(lines) != 1)}'
    named = [subjects[0]] if len(lines) == 1 else \
        [f'{counted}: ' + ', '.join(subjects[:-1]) + ' and ' + subjects[-1]] if len(lines) <= PLACES else []
    kept = [names.get(path, path) for line in lines for path in map(_path_of, line.places) if path]
    if len(lines) == 1:
        fixed = _width(f'not compared:  () -> {NOT_COMPARED_STEP}', kept)
        reason = _middle(said, max(WIDTH - fixed - _width(subjects[0], kept), min(len(said), REASONS_KEPT)))
        return f'not compared: {_fit(subjects[0], WIDTH - fixed - len(reason), kept)} ({reason}) -> {NOT_COMPARED_STEP}'
    for what in [*named, counted]:
        room = WIDTH - _width(f'not compared: {what} () -> {NOT_COMPARED_STEP}', kept)
        if room >= min(len(said), REASONS_KEPT) or what == counted:
            return f'not compared: {what} ({_middle(said, max(room, REASONS_KEPT))}) -> {NOT_COMPARED_STEP}'


def _function_named(line):
    """The subject of a not compared line as the block's summary names it: a function's line (`{name} ({place})`) by
    the function's own name, which an agreement's copies share no name of (`can_view (scope.py:2)`, not `PROJECT_SCOPE
    (scope.py:2)`); any other line by its text."""
    place = line.places[0] if line.function and line.places else ''
    if place and line.text.endswith(f' ({place})'):
        return f'{line.function.rpartition(":")[2] or line.function} ({place})'
    return line.text


def _reason(text):
    """A reason as the not compared line sums it up: its head, before a parenthesis or a semicolon, at most 80
    characters, its own next step after a colon (the whole reason is the line's detail in `show --last`)."""
    text = _unarrowed(text).removeprefix('not compared: ')
    stop = r'; ' if 'subclass' in text else r' \(|; '
    head = re.split(stop, text, maxsplit=1)[0].strip()
    return head if len(head) <= 80 else head[:77] + '...'


def _unarrowed(text):
    """Project text on one line whose `a -> b` reads `a: b`: in a line only its step follows ' -> '."""
    return re.sub(r'\s*->\s*', ': ', _one_line(text))


def _one_line(text):
    """Project text on one line: a line break would start a line of the block that is none of its kinds."""
    return re.sub(r'\s*[\r\n]+\s*', ' ', str(text))


def _path_of(place):
    """The path of a place `path:symbol`, `path:line` or `path` (repository-relative, POSIX)."""
    return str(place).partition(':')[0].strip()


def _ends(path):
    """The ends of a repository path, its file name first and the whole path last (a folder's keep their '/')."""
    folder = '/' if path.endswith('/') else ''
    parts = path.removesuffix('/').split('/')
    return ['/'.join(parts[-size:]) + folder for size in range(1, len(parts) + 1)]


def _short_paths(paths, files=(), *, rooted=False):
    """{path: what the block prints}: its file name (a folder's name with its '/'), or the shortest end of it that no
    other path has, of the block or of the repository (`files`, its file list): an end that is another file's whole
    path, or that another file's path ends with, would name that file too. Without `files` only the block's own
    paths count. A health location can mark a full path with `./` when every suffix is shared."""
    paths = sorted(set(paths))
    counts = dict.fromkeys((end for path in paths for end in _ends(path)), 0)
    for other in set(paths) | set(files):
        for end in _ends(other):
            if end in counts:
                counts[end] += 1
    shown = {}
    for path in paths:
        ends = _ends(path)
        shown[path] = next((end for end in ends if counts[end] == 1), f'./{ends[-1]}' if rooted else ends[-1])
    return shown


_WRITTEN = re.compile(r'(?:#|//) flowguard: |python -m flowguard known add ')


def _rule_site_forms(line, names, source):
    """Keep each quote or pointer intact. The saved finding always names every touched site."""
    quote = line.rule_site
    if source == 'command' and not quote.pointer:
        return
    places = tuple((names.get(path, path), place[len(path):]) for place in line.places[:PLACES]
                   if (path := _path_of(place)))
    counted = f' ({len(line.places)} of {quote.total} places)' if quote.total > 1 else ''
    single_line = source == 'attributed' and len(quote.exact.splitlines()) == 1
    receipt_source = f'quote: {MORE}' if quote.pointer else f'{quote.exact} ({MORE})'
    for number in range(len(places), -1, -1):
        named = places[:number]
        where = ' at ' + ', '.join(path + symbol for path, symbol in named) if named else ''
        paths = sum(len(path) for path, _ in named)
        if source == 'receipt':
            yield f'edited rule{where}{counted}: {receipt_source}', paths
            continue
        if source == 'command':
            location = where.removeprefix(' at ') + counted
            lead = f'{location.lstrip()}: ' if location else ''
            yield f'{lead}python -m flowguard show {line.name}', paths
            continue
        paths += len(quote.path)
        lead = f'{line.name}{where}{counted}: '
        if single_line:
            yield lead + quote.exact, paths
        if quote.pointer:
            yield lead + quote.pointer, paths
            # The exact rule name already occurs in the command. Show it once to leave more room for sites.
            yield quote.pointer + where + counted, paths
    if source == 'receipt' and counted:
        yield f'edited rule: {receipt_source}', 0


def _fit_rule_site(line, names, suffixes, *, source='attributed'):
    """Render one complete source form and the whole step, counting only displayed paths as free space."""
    prefix, step = 'impact: ', f' -> {line.step}'
    for evidence, paths in _rule_site_forms(line, names, source):
        text = prefix + evidence + step
        width = len(text) - paths
        for suffix in suffixes:
            if width + len(suffix) <= WIDTH:
                return text + suffix, width + len(suffix)


def _rule_site_report(line, names, suffixes=('',)):
    if fitted := _fit_rule_site(line, names, suffixes):
        return fitted
    if fitted := _fit_rule_site(line, names, suffixes, source='command'):
        return fitted
    # An unbounded ID can make even the qualified command exceed WIDTH. Keep it in the saved finding,
    # and keep the count of other findings on the ordinary line.
    fitted = _fit_rule_site(line, names, suffixes, source='receipt')
    assert fitted is not None
    return fitted


def _said(line, names, *, cap=True):
    """One line of the block: `{kind}: {text} -> {step}`, its places' paths shortened, at most three places (the text's
    first, then its step's; each one cut is counted, `(+2 places)`) and WIDTH characters besides its paths as far as
    `_cap` cuts it (`cap`). A comment the step tells the user to write (from its `# flowguard: ` or `// flowguard: `
    on) is printed as written: its positions (`except=pkg/fees.py:move(...)`) name their files by the whole path a
    comment needs."""
    if line.rule_site:
        return _rule_site_report(line, names)[0]
    text, step = _one_line(line.text), _one_line(line.step)
    named = [place for place in dict.fromkeys(line.places) if place and place in text]
    if cap and len(named) > PLACES:
        text = _cut(text, named[PLACES:]) + ' ' + _more_places(len(named) - PLACES)
    shown = named[:PLACES]
    stepped = sorted((place for place in dict.fromkeys(line.places) if place and place in step and place not in shown), key=step.find)
    if cap and len(stepped) > PLACES - len(shown):
        room = PLACES - len(shown)
        step = _cut(step, stepped[room:], _more_places(len(stepped) - room))
    # A copied comment or known command needs its canonical paths and finding names.
    written = step[found.start():] if (found := _WRITTEN.search(step)) else ''
    said = _shorten(f'{line.kind}: {text}' + (f' -> {step[:len(step) - len(written)]}' if step else ''),
                    line.places, names) + written
    # Keep both the evidence and the decision text for an obsolete entry or a removed same registration.
    if not cap or line.kind == 'known fixed?' or line.name.startswith(('loosened:same:', 'docs:reference:')):
        return said
    return _cap(said, [names.get(path, path) for path in map(_path_of, line.places) if path],
                [_shorten(place, (place,), names) for place in line.places if place])


def _more_places(number):
    return f'(+{number} place{"s" * (number != 1)})'


def _cut(text, places, counted=''):
    """`text` without the mentions of `places` (with the comma or `and` that joins each to the one before); `counted`
    takes the place of the first one cut."""
    for number, place in enumerate(places):
        for joined in (', ' + place, ' and ' + place, '  ' + place, ' ' + place, place):
            if joined in text:
                text = text.replace(joined, (' ' + counted) if counted and not number else '', 1)
                break
    return text


def _shorten(text, places, names):
    """`text` with the path of each of `places` as the block prints it (`_short_paths`)."""
    for path in sorted((path for path in map(_path_of, places) if path), key=len, reverse=True):
        text = re.sub(r'(?<![\w./-])' + re.escape(path) + r'(?![\w/-])', lambda _, path=path: names.get(path, path), text)
    return text


_CHANGED = re.compile(r'(\(.*?\))( was )(.*)(, now )(.*)(; \d+/\d+ inputs differ)', re.S)    # `changed_line`'s words
_KEYED = re.compile(r'(\(.*?\))( now )((?:adds|removes|changes) .*)(; \d+/\d+ inputs differ)', re.S)    # `_keys_said`'s
_GIVE = ((0, 36), (1, 4), (0, 4))      # (rank, characters kept at least) in the order the text gives way


def _cap(said, paths=(), places=(), *, limit=WIDTH, paths_only=False):
    """`said` within WIDTH characters besides the paths and places (`path:symbol`) it names. Its head up to the first
    ': ' (kind and subject), its places and the step after the last ' -> ' stay whole; the rest gives way in the middle
    of its longest stretches, cut to one length together: first the input the line is about (a changed line's inputs,
    a same-name line's `on ...:`), down to 36 characters, then the other stretches, then that input further. A
    changed line keeps the words between its values: `(inputs) was X, now Y; k/n inputs differ`, and between its
    inputs and the keys that changed: `(inputs) now adds K=V (3 other keys equal); k/n inputs differ`. An impact line of
    writes moved to a helper, or of a helper it calls that the path queries did not see write them every time, keeps
    what went where (`_cap_moved`). A line that would still be longer than WIDTH with every stretch cut as far as it goes keeps its
    words (a copies line, whose step names who decides and the route that records it): cutting would leave it neither
    within WIDTH nor readable. A line of copies that take different
    parameters whose signatures `_signatures` reads is never cut inside one (`_cap_parameters`); one it cannot read (a
    copy its places leave unknown, a return type that names another copy) gives way in its middle as other lines do.
    A file said to be no text (`R1: .flowguard/requests/R1.md is no UTF-8 or UTF-16 text: <the decoder's text>`, of a
    stored record or a document) keeps its path and those words whole, the path not counted toward WIDTH as no path of a
    line is; the decoder's text gives way."""
    unreadable = re.findall(r'(\S+) ' + re.escape(NO_TEXT), said)
    paths = (*paths, *unreadable)
    counted = paths if paths_only else (*places, *paths)

    def width(text):
        return _width(text, counted) + WIDTH - limit
    if width(said) <= WIDTH:
        return said
    if said.startswith('impact: '):
        body = said.partition(' -> ')[0].removeprefix('impact: ')
        clauses = _clauses(body)
        if any(kind in ('moved', 'via') for kind, _, _ in clauses):
            return _cap_moved(said, width)
        if any(kind in ('change', 'new-writers') for kind, _, _ in clauses):
            return _cap_writes(said, clauses, width)
    if (signatures := _signatures(said, places)) is not None:
        return _cap_parameters(signatures, width)
    head, _, body = said.partition(': ')
    subject, colon, body = body.partition(': ') if ': ' in body[:80] else ('', '', body)
    body, arrow, step = body.rpartition(' -> ') if ' -> ' in body else (body, '', '')
    head = head + ': ' + subject + colon
    missing = re.findall(r'names nothing in [^:;\s]+|\S+ is the one member of that name', said)
    kept = {piece for piece in (*places, *paths, *missing, *(f'{name} {NO_TEXT}' for name in unreadable)) if piece}
    pattern = '(' + '|'.join(re.escape(piece) for piece in sorted(kept, key=len, reverse=True)) + ')' if kept else None
    def stretches(text, rank):
        """[text, rank] of the stretches of `text` between its places (rank None: a place, never cut)."""
        return [[piece, None if piece in kept else rank] for piece in (re.split(pattern, text) if pattern else [text]) if piece]
    pieces = []
    if body.startswith('on '):
        # the input a same-name line is about ends at the last ': ' before the first copy the line names
        first = min((body.find(piece) for piece in kept if piece in body), default=-1)
        end = body.rfind(': ', 0, first) if first > 0 else body.find(': ')
        if end > 3:
            pieces, body = [['on ', None], *stretches(body[3:end], 0), [': ', None]], body[end + 2:]
    keyed = _KEYED.fullmatch(body) if head.startswith('changed: ') else None
    changed = (keyed or _CHANGED.fullmatch(body)) if head.startswith('changed: ') else None
    if changed:
        # its inputs, then its words (never cut) and its values or the keys that changed, in turn
        parts = changed.groups()
        pieces += stretches(parts[0], 0)
        for number, part in enumerate(parts[1:]):
            pieces += stretches(part, 1) if number % 2 else [[part, None]]
    else:
        pieces += stretches(body, 1)
    def total():
        return width(head + ''.join(piece for piece, _ in pieces) + arrow + step)
    shortest = min(least for _, least in _GIVE) + 3          # what a stretch that gives way keeps at last
    if width(head + ''.join(piece if own is None else piece[:shortest] for piece, own in pieces) + arrow + step) > WIDTH:
        return said
    for rank, least in ((0, 4), (1, 4)) if paths_only and keyed else _GIVE:
        _give(pieces, rank, least, total() - WIDTH)
    return head + ''.join(piece for piece, _ in pieces) + arrow + step


def _cap_writes(said, clauses, width):
    """Keep whole field names as the show link, counts and finally long field lists give way."""
    _, arrow, step = said.partition(' -> ')
    link = re.search(r' \(python -m flowguard show ([^()]+)\)$', step)
    if link:
        step = step[:link.start()]
    counts = re.compile(r'(?:\S+: )?\d+ (?:other )?writers?\b')
    words = [text for _, _, text in clauses]
    counted = [index for index, text in enumerate(words) if counts.match(text)]
    for index in counted:
        words[index] = re.sub(r' \((?:no writers agreement|untyped reads not counted)\)', '', words[index])

    def line():
        return 'impact: ' + '; '.join(word for word in words if word) + (arrow + step if step else '')

    if len(counted) > 1 and width(line()) > WIDTH:
        fields = [re.match(r'(\S+): (\d+) other writers?, (\d+) readers?\b', words[index]) for index in counted]
        if all(fields):
            names = [field[1].rpartition('.')[2] for field in fields]
            if len(set(names)) != len(names):
                names = [field[1] for field in fields]
            compact = 'other writers/readers: ' + ', '.join(f'{name} {field[2]}/{field[3]}'
                                                            for name, field in zip(names, fields))
            for index in counted:
                words[index] = ''
            words[counted[0]] = compact
            if width(line()) > WIDTH:
                step = ''

    for index in reversed(counted):
        if width(line()) <= WIDTH:
            break
        words[index] = ''
    for index, (kind, parts, text) in sorted(enumerate(clauses), key=lambda item: -len(item[1][2])):
        if width(line()) <= WIDTH:
            break
        if kind == 'change':
            head, model, fields, tail = parts
            names = fields.split(', ')
            shown = link[1] if link and link[1] in names else names[0]
            words[index] = min(text, head + _fields_counted(fields, shown, model) + tail, key=len)
    return line()


def _give(pieces, rank, least, excess):
    """The longest stretches of `rank` among `pieces` ([text, rank]) give way in their middle together, to one length,
    until `excess` characters are gone or each keeps `least`."""
    free = [index for index, (piece, own) in enumerate(pieces) if own == rank and len(piece) > least + 3]
    if excess <= 0 or not free:
        return
    level = max(len(pieces[index][0]) for index in free)
    while level > least + 3 and sum(max(0, len(pieces[index][0]) - level) for index in free) < excess:
        level -= 1
    for index in free:
        pieces[index][0] = _middle(pieces[index][0], level)


def _cap_moved(said, width):
    """An impact line of writes moved to a helper, or of writes a helper it calls makes where the path queries did not
    see them or the call run every time (`owners.field_impact`; its clauses, joined by '; ', read by `_clauses`),
    within WIDTH (PTWF-V125, PEMEL17-18, 5.1 review). Each `F's writes of FIELDS moved to G, which it calls (place)`,
    each `it calls G (place), which writes them where FlowGuard did not see the writes run every time` (`it` for one
    field; or `in a callback`, and `G (place), which it calls where FlowGuard did not see the call run every time,
    writes them`) and
    every other clause of what the function changed stay: `F now writes`, `no longer writes` and `writes M.? where it
    wrote`, each at least as a count, and `now deletes M (place)` whole. What gives way, in this order and only while
    the line is longer than WIDTH: each list of G's other callers becomes a count, the longest first (`other callers
    of G: 2`); then the writer and reader counts go, then the callers counts, and `...` at the end says that a
    callers or counts clause went (a count in place of names is none); then the field lists are counted, the longest
    first and those of the moved and helper clauses last, each where that is shorter (`no longer writes 1 field`,
    `writes of 2 fields moved to G`); a list that holds the field of the step's `show NAME` keeps that one (`writes of
    ProjectMember.projectId and 1 more moved to G`), so the step names a field the line names. Once the line fits,
    what went comes back in the reverse order where it fits, the counted field lists aside: the callers counts, then
    the writer and reader counts, then the callers' names in place of their counts. Where no form fits WIDTH (with
    Planning Tool's and PEMEL's names the kept clauses and the step alone pass it), counting names would buy nothing:
    the line keeps every field name and the callers counts and drops only the writer and reader counts, as `_cap`
    keeps a line's words. `show --last` keeps the whole line."""
    body, arrow, step = said.partition(' -> ')
    named = re.search(r'python -m flowguard show (\S+?)\)?\Z', step)
    shown = named[1] if named else None
    clauses = [[kind, parts, text] for kind, parts, text in _clauses(body[len('impact: '):])]

    def line(clauses):
        went = any(kind in ('callers', 'counts') and not text for kind, _, text in clauses)
        return 'impact: ' + '; '.join([text for _, _, text in clauses if text] + ['...'] * went) + arrow + step

    def longest(kinds):
        """The indexes of the clauses of `kinds`, the longest first, as long as the line is longer than WIDTH."""
        for index in sorted(range(len(clauses)), key=lambda index: -len(clauses[index][2])):
            if clauses[index][0] in kinds and width(line(clauses)) > WIDTH:
                yield index
    spelled = {}
    for index in longest(('callers',)):
        head, names, more = clauses[index][1]
        spelled[index], clauses[index][2] = clauses[index][2], f'{head}{len(names.split(", ")) + int(more or 0)}'
    gone = {}
    for index in longest(('counts',)):
        gone[index], clauses[index][2] = clauses[index][2], ''
    named_form = line(clauses)              # every field name and the callers counts kept
    for index in longest(('callers',)):
        gone[index], clauses[index][2] = clauses[index][2], ''
    for kinds in (('change', 'hidden'), ('moved', 'via')):
        for index in longest(kinds):
            kind, (head, model, fields, tail), text = clauses[index]
            if fields not in ('them', 'it'):
                counted = head + _fields_counted(fields, shown, model) + (' (fields not visible)' if kind == 'hidden' else tail)
                clauses[index][2] = min(text, counted, key=len)
    if width(line(clauses)) > WIDTH:
        return named_form
    for index in sorted(gone, key=lambda index: clauses[index][0] != 'callers'):
        clauses[index][2] = gone[index]
        if width(line(clauses)) > WIDTH:
            clauses[index][2] = ''
    for index in spelled:               # the callers' names, where their count is on the line and they fit
        if clauses[index][2]:
            counted, clauses[index][2] = clauses[index][2], spelled[index]
            if width(line(clauses)) > WIDTH:
                clauses[index][2] = counted
    return line(clauses)


# the clauses of `owners.field_impact`'s impact line that `_cap_moved` reads, by their words; of each that names
# fields a count may stand for, (head, model, fields, tail)
_CLAUSES = (('moved', re.compile(r"((?:\S+'s|its) writes of )()(.+?)( moved to \S+, which it calls \(.*\))\Z")),
            ('via', re.compile(r'(it calls \S+ \(.*?\), which writes )()(.+?)'
                               r'( where FlowGuard did not see the writes? run every time| in a callback)\Z')),
            ('via', re.compile(r'(\S+ \(.*?\), which it calls (?:where FlowGuard did not see the call run every time|in a '
                               r'callback), writes )()(.+)()\Z')),
            ('callers', re.compile(r'(other callers of \S+: )(.+?)(?: and (\d+) more)?\Z')),
            ('counts', re.compile(r'(?:\S+: )?\d+ other writers?\b.*\Z')),
            ('hidden', re.compile(r'((?:\S+ )?writes (\S+)\.\? where it wrote )([^()]+?)( \(fields not visible\b.*\))\Z')),
            ('new-writers', re.compile(r'\S+ is newly written by .+\Z')),
            ('change', re.compile(r'((?:\S+ )?(?:now|no longer) writes )()(.+)()\Z')))


def _clauses(body):
    """[(kind, groups, text)] of the clauses of an impact line's words, split at each '; ' outside parentheses: kind
    `moved`, `callers`, `counts`, `hidden` or `change` (`_CLAUSES`), `kept` for any other (`now deletes M (place)`)."""
    parts, depth, start = [], 0, 0
    for index, character in enumerate(body):
        depth += {'(': 1, ')': -1}.get(character, 0)
        if not depth and body.startswith('; ', index):
            parts.append(body[start:index])
            start = index + 2
    parts.append(body[start:])
    found = []
    for part in parts:
        kind, match = next(((kind, match) for kind, pattern in _CLAUSES if (match := pattern.match(part))), ('kept', None))
        found.append((kind, match.groups() if match else (), part))
    return found


def _fields_counted(fields, shown, model=''):
    """A field list (`M.a, M.b`, of `model` when its names are bare) as a count, `2 fields`; one that holds `shown`
    keeps it, `M.a and 1 more`."""
    names = fields.split(', ')
    keys = [f'{model}.{name}' if model else name for name in names]
    if shown in keys:
        return f'{names[keys.index(shown)]} and {len(names) - 1} more' if len(names) > 1 else fields
    return f'{len(names)} field{"s" * (len(names) != 1)}'


# the end of `copies_parameters`' words, after the last copy it names
_APART = re.compile(r'(?:(?:, | and )\d+ other cop(?:y|ies))? take different parameters\Z')
# a copy (`path:function(`) after the words that join two, inside what would read as a return type
_COPY = re.compile(r'(?:, | and )[^\s(),:]+:[^\s(),:]+\(')


def _signatures(said, places):
    """[head, [place, (parameters), ': return type' or '', joint]..., tail] of a line of copies that take different
    parameters (`copies_parameters`: `red: same NAME: a.ts:f(x): boolean and b.ts:g(xs): X[] take different parameters
    -> step`), each copy at a place of `places` followed by its parameter list (`joint`: the ', ' or ' and ' before the
    next copy), which ends at the parenthesis that closes it (`_closed`: one inside a quoted default is no
    parenthesis); the tail from the words after the last copy on, its step too. None for any other line, and where
    `places` leave a copy the words name unknown (it would read as part of a return type)."""
    body, arrow, step = said.rpartition(' -> ')
    if not arrow:
        body, step = said, ''
    end = _APART.search(body)
    if end is None:
        return None
    at = []
    for place in {place for place in places if place}:
        start = body.find(place + '(')
        while start >= 0:
            if start == 0 or body[start - 1] == ' ':
                at.append((start, place))
            start = body.find(place + '(', start + 1)
    at.sort()
    if len(at) < 2 or at[0][0] > end.start():        # the words name two copies at least
        return None
    parts = [body[:at[0][0]]]
    for number, (start, place) in enumerate(at):
        opened = start + len(place)
        close = _closed(body, opened, end.start())
        if close is None:
            return None         # no parameter list closes before the next copy
        stop = at[number + 1][0] if number + 1 < len(at) else end.start()
        rest = body[close:stop]
        joint = next((joint for joint in (' and ', ', ') if rest.endswith(joint)), '') if number + 1 < len(at) else ''
        returned = rest[:len(rest) - len(joint)]
        if (number + 1 < len(at) and not joint) or (returned and not returned.startswith(': ')) or _COPY.search(returned):
            return None
        parts.append([place, body[opened:close], returned, joint])
    return [*parts, body[end.start():] + arrow + step]


def _closed(text, opened, stop):
    """The end of the parameter list that opens at `text[opened]` (its `(`), before `stop`; None where none closes
    there. A parenthesis inside a quoted default (`label=')'`, as `ast.unparse` spells a Python one, or a JS/TS
    string or template) is no parenthesis: a quote opens a string that runs to its next quote of the same kind not
    escaped by a backslash, as the Python and JS/TS readers' tokens read one."""
    depth, quote, index = 0, '', opened
    while index < stop:
        char = text[index]
        if quote:
            if char == '\\':
                index += 1          # the escaped character is the string's
            elif char == quote:
                quote = ''
        elif char in '\'"`':
            quote = char
        elif char in '()':
            depth += 1 if char == '(' else -1
            if not depth:
                return index + 1
        index += 1
    return None


def _cap_parameters(signatures, width):
    """A line of copies that take different parameters (as `_signatures` reads it) within WIDTH, never cut inside a
    signature or a return type: the return types give way first, each whole, the longest first, then the parameter
    lists, all of them; each copy's `path:function` and the words around them stay. Where even that leaves the line
    longer than WIDTH it is longer. `show --last` keeps the whole line."""
    head, *copies, tail = signatures
    def line():
        return head + ''.join(place + parameters + returned + joint for place, parameters, returned, joint in copies) + tail
    for index in sorted(range(len(copies)), key=lambda index: (-len(copies[index][2]), -index)):
        if width(line()) <= WIDTH or not copies[index][2]:
            break
        copies[index][2] = ''
    if width(line()) > WIDTH:
        for copy in copies:
            copy[1] = ''
    return line()


def _width(text, pieces):
    """The characters of `text` that count toward WIDTH: those besides the paths and places (`pieces`) it names."""
    for piece in sorted({piece for piece in pieces if piece}, key=len, reverse=True):
        text = text.replace(piece, '')
    return len(text)


def _fit(text, size, pieces):
    """`text` in at most `size` characters besides the paths and places (`pieces`) it names (`_width`): what comes
    before the first of them gives way in its middle, so the places stay whole."""
    over = _width(text, pieces) - size
    if over <= 0:
        return text
    at = min((text.find(piece) for piece in pieces if piece and piece in text), default=len(text))
    return _middle(text[:at], max(at - over, len('...') + 2)) + text[at:]


def _middle(text, size):
    """`text` in at most `size` characters, its middle given way to '...'."""
    if len(text) <= size:
        return text
    keep = size - 3
    return text[:(keep + 1) // 2] + '...' + text[len(text) - keep // 2:]


def finding(family, name, subject, whats, step, *, function='', places=(), files=(), detail=(), fresh=True):
    """A finding of one member as `deliver` reads it (a `health.Issue`): its first `what`, and how many more it has,
    after the subject (`{subject}: {what}`, `places` the paths the line names), the others in its detail. `fresh`:
    this change added it (findings judged without a baseline, as an intent test's red, always are). A line has one
    ` -> `, before its step: without a `step`, the first `what`'s own next step after its last ` -> ` is the step;
    any other ` -> ` of the words reads `: ` (`days=4 -> rule False, code True` is `days=4: rule False, code True`)."""
    from .health import Issue, LINES_ONLY
    whats = list(dict.fromkeys(_one_line(what) for what in whats)) or ['']
    if not step:
        said, own = split_step(whats[0])
        if own and not own.startswith('rule '):         # `inputs -> rule X, code Y` is no step
            whats[0], step = said, own
    whats = list(dict.fromkeys(what.replace(' -> ', ': ') for what in whats))
    what = whats[0] + (f' (+{len(whats) - 1} more)' if len(whats) > 1 else '')
    return Issue(name, LINES_ONLY, subject, f'{subject}: {what}', step, files=frozenset(files), family=family,
                 subject=subject, parts=((function, tuple(places), what, step),), fresh=frozenset({function}) if fresh else frozenset(),
                 detail=tuple(whats[1:]) + tuple(detail))


def not_compared(subject, reasons, *, finding='', function='', places=(), needs_review=False, scope=False):
    """A coverage line with optional exact unjudged finding name, scope or review detail."""
    detail = list(dict.fromkeys(reasons)) or ['no reason recorded']
    if needs_review:
        detail.append(NOT_COMPARED_REVIEW)
    if scope:
        detail.append(NOT_COMPARED_SCOPE)
    return Line('not compared', finding or 'not compared:' + (function or subject), function, subject, NOT_COMPARED_STEP,
                tuple(places), tuple(detail))


def unfinished_copy_comparison(name, reasons, step, *, places=()):
    """Keep an unfinished same-group comparison visible within the existing advisory budget."""
    line = not_compared(name, reasons, places=places, needs_review=True)
    return replace(line, text=f'{name}: comparison unfinished', step=step,
                   detail=(*line.detail, NOT_COMPARED_UNFINISHED))


def delivery(issues=(), lines=(), *, touched_functions=(), touched_files=(), ran=()):
    """What one run (one pytest session, a vitest report, a check batch) gives the block: its own findings (Issues of
    the families that need no map: rule, flow, same, test, input, ledger, source), lines already of their kind
    (changed, not compared), what it knows the change touches and what its checks judged in full (`ran`, families or
    finding names, as `deliver` reads them). `collect` merges several."""
    return dict(issues=list(issues), lines=list(lines), touched_functions=frozenset(touched_functions),
                touched_files=frozenset(touched_files), ran=frozenset(ran))


def checked_declarations(model, ran, items):
    """A selected rule header or empty rows alone cannot discharge an edited declaration."""
    for name in ran:
        family, _, identifier = name.partition(':')
        if family == 'flow':
            yield name, ''
        elif family == 'rule' and identifier in model.rules:
            file = model.file_of[identifier]
            if all(f'{file}::{item}' in items for item in model.items_of(model.rules[identifier])):
                yield name, ''
    # The individual web homes have their own instructions. A second instruction to rerun
    # the same Python declaration would send the reader back to the wrong test runner.
    for identifier in {item.get('rule') for item in items.values() if item.get('grey') == [WEB_RULE]}:
        if identifier in model.rules and web_handoff_complete(model, model.rules[identifier], items):
            yield f'rule:{identifier}', ''


def web_handoff_complete(model, rule, items):
    """All Python items passed, including the source. Each outstanding item names its own web home."""
    file = model.file_of[rule.id]
    expected = [(None, 'rules'), *((home, part) for home in rule.homes for part in ('rows', 'cells'))]
    transferred = False
    for name, (home, part) in zip(model.items_of(rule), expected, strict=True):
        value = items.get(f'{file}::{name}', {})
        if (value.get('rule') != rule.id or value.get('kind') != part
                or value.get('target') != (home.target if home else None)):
            return False
        if home and getattr(home, 'vitest_home', False):
            if not web_rule_line(rule, value):
                return False
            transferred = True
        elif value.get('verdict') != 'ok':
            return False
    return transferred


def web_rule_line(rule, result):
    """A transfer requires the exact binding. Other grey results remain unverified."""
    if (rule is None or result.get('verdict') != 'grey' or result.get('grey') != [WEB_RULE]
            or result.get('kind') not in ('cells', 'rows') or result.get('red') or result.get('contract_failure')):
        return None
    for home in rule.homes:
        if home.target == result.get('target') and getattr(home, 'vitest_home', False):
            place = f'{home.anchor.file}:{home.anchor.qual}'
            return Line(NOT_CHECKED, f'rule:{rule.id}', home.target, f'rule {rule.id} ({place})',
                        VITEST_STEP, (place,))
    return None


def verified_rule_home(result):
    """A green item with no inputs can finish without entering or comparing its home."""
    return result.get('verdict') == 'red' or (
        result.get('verdict') == 'ok' and bool(result.get('entered')) and bool(result.get('n')))


def unreached(name, function, subject, place, rules=(), *, selected=False):
    """The one `not checked in this run` line of an agreement this change edits that no test of the run reached,
    `NAME (file:line) not reached by any test`, by the identity `anchors.unchecked_agreements` names it with (`same:NAME`,
    or `rule:ID` for a rule's home no flowguard comment names) and its function; its detail names every rule whose home
    it is."""
    reason = 'not reached by the selected tests' if selected else UNREACHED
    return Line(NOT_CHECKED, name, function, f'{subject} ({place}) {reason}', UNREACHED_STEP, (place,),
                tuple(f'the home of rule {identifier}' for identifier in rules))


def unchecked_agreements(candidates, lines, *, checked=()):
    """Keep affected contracts without an actual result or an existing named refusal. A function a `not checked in
    this run` line of the run already names (`unreached`) keeps that one line."""
    checked = set(checked)
    named = {line.function for line in lines if line.kind == NOT_CHECKED and line.function
             and not line.name.startswith('pair:')}
    for line in lines:
        if line.kind in ('red', 'before') and line.name.startswith(('rule:', 'same:', 'flow:')):
            checked.add(line.name)
        elif line.kind == 'not compared' and not _untouched(line):
            subject = line.text.partition(' (')[0].partition('[')[0]
            if subject.startswith('flow '):
                checked.add('flow:' + subject.removeprefix('flow '))
            elif subject.startswith('rule '):
                checked.add('rule:' + subject.removeprefix('rule '))
            elif not line.function and not subject.startswith('same '):
                # a declaration the run could not judge is named by its rule id alone (`Observations._unchecked_declaration`)
                checked.add('rule:' + subject)
                checked.add('flow:' + subject)
            if line.function:
                checked.add(('same:' + subject.removeprefix('same '), line.function))
            else:
                checked.add('same:' + subject.removeprefix('same '))
    return [line for line in candidates if line.name not in checked and (line.name, line.function) not in checked
            and line.function not in named]


def collect(deliveries, found=None, *, everything=False):
    """(lines, ignored) of the deliveries of a run and its static findings (`owners.static_findings`, or None when the
    map checks did not run): every finding, the lines of their kind, the known entries, the families that ran and
    what the change touches, through `deliver`; the families and names that ran are those of the deliveries and the
    static findings together."""
    issues, extra, functions, files, ran = [], [], set(), set(), set()
    for part in deliveries:
        issues += part['issues']
        extra += part['lines']
        functions |= part['touched_functions']
        files |= part['touched_files']
        ran |= part['ran']
    known, rules = (), ()
    if found is not None:
        issues += found.issues
        extra += found.lines
        functions |= found.touched_functions
        files |= found.touched_files
        known = found.known
        rules = found.rules
        ran |= found.ran
    lines, ignored = deliver(issues, touched_functions=functions, touched_files=files, known=known, rules=rules, ran=ran,
                             everything=everything, extra=extra,
                             copy_entry_coverage=found.copy_entry_coverage if found is not None else None)
    return lines, ignored


# What a run's change size (`run_timing`) counts since 7.0: the changed functions of agreements (a `same NAME`
# function, a rule's home) the run observed. A receipt without it was written before 7.0, which counted every changed
# function its comparison observed; `show --last` and the brief name each as its receipt counted it.
COUNTED = 'agreements'


def run_timing(phases, *, jobs, changed, files, observations, hooked=None, map_work=None):
    """The measured parts of one run, with its change size (`changed` agreement functions in `files` files, COUNTED)
    and at most three timed observation sites."""
    from heapq import nsmallest
    result = dict(phases=[dict(name=name, seconds=seconds, **({'jobs': jobs[name]} if name in jobs else {}))
                          for name, seconds in phases.items()],
                  changed=changed, files=files, counted=COUNTED,
                  observations=nsmallest(3, observations.items(), key=lambda item: (-item[1], item[0])))
    if hooked is not None:
        result['hooked'] = hooked
    if map_work is not None:
        for phase in result['phases']:
            if phase['name'] == 'map':
                phase.update(map_work)
    return result


def last_run(lines, ignored, *, scope, run, stamp, baseline, kind, title, seconds, compared=(), pytest=None,
             selection=None, timing=None, function_tests=None, include_families=False, tests=None, tests_line='',
             pytest_internal_errors=(), untested_edits=None):
    """What `cache.save_last` keeps of a run for `show --last` and the brief, in one shape for every run ('pytest',
    'check', 'check --static', 'vitest'): its slot (`cache.REPO`, or `cache.vitest_scope` of its package), the full
    version of the FlowGuard that ran it, its first line and seconds, every line, the ignored count, the unchanged
    points it compared and, for a pytest session, pytest's own outcome (`plugin.session_outcome`: exit, failed, errors,
    stopped) and its selection reasons (empty for full pytest runs). A run that measures its phases includes `timing`.
    `tests` carries the selected ordinary test IDs and their reported per-phase outcomes when captured. `tests_line`
    keeps the test facts shown in the block, including those of pytest batches started by check.
    `pytest_internal_errors` keeps the project-origin native diagnostics from those batches.
    `include_families` retains otherwise implicit families in the temporary static result Vitest will render."""
    from flowguard import __version__
    payload = dict(scope=scope, version=__version__, stamp=stamp, run=run, baseline=baseline, baseline_kind=kind,
                   title=title, seconds=seconds, lines=[line_data(line, include_family=include_families) for line in lines],
                   ignored=ignored, compared=list(compared), pytest=pytest)
    if selection is not None:
        payload['selection'] = list(selection)
    if timing is not None:
        payload['timing'] = timing
    if function_tests:
        payload['function_tests'] = function_tests
    if untested_edits:
        payload['untested_edits'] = untested_edits
    if tests is not None:
        payload['tests'] = tests
    if tests_line:
        payload['tests_line'] = tests_line
    if pytest_internal_errors:
        payload['pytest_internal_errors'] = list(pytest_internal_errors)
    if entries := getattr(ignored, 'entries', ()):
        payload['ignored_entries'] = sorted(entries)
    return payload


KEYS = 3                    # keys a changed line names of a dict result that changed; more are counted


def changed_line(name, target, file, line, changes, compared, *, cause=None, why='', ecma=False, decode=None):
    """The `changed` line of a function whose sealed run answers its recorded inputs differently than at the baseline
    (`changed: {function} ({file}:{line}): ...`, `name` the function's own name, also of a `same NAME` copy):
    `changes` [(inputs, old, new)], the first of the smallest inputs shown, `compared` the number of inputs compared.
    An input says what it was and is now (`(days=5) was False, now True`); a dict result, or a list of dicts as long as
    before, says which keys changed (`_keys_said`: `(text='{"version":4}') now adds demandPeriodConvention=
    'legacy-half-open' (3 other keys equal)`), as its whole JSON would lose the difference where the block cuts its
    middle. The detail holds every other input, a keyed one with its full values (`; in full: was {...}, now {...}`),
    and of the input shown only the full values a keyed one leaves out (`in full: was {...}, now {...}`): each input's
    values are printed once. `why` is given by the pytest plugin alone, for a rule's home that no flowguard comment
    names: why it was compared (`its code changed`, `a constant it reads changed: LIMIT`), the detail's last line
    `no flowguard comment: compared because its code changed`. The Vitest report gives none; it adds its own last
    line to the detail of a rule's home."""
    rows = [dict(inputs=inputs, before=old, after=new) for inputs, old, new in changes]
    first = rows[0]
    if all(row['inputs'] for row in rows):
        points = {key: _ordered(row['inputs'][key] for row in rows if key in row['inputs']) for key in first['inputs']}
        least = C.smallest([row['inputs'] for row in rows], points)
        first = next((row for row in rows if row['inputs'] == least), first)
    def said(row):
        inputs = ', '.join(f'{key}={input_text(decode(value) if decode is not None else value, ecma=ecma)}'
                           for key, value in row['inputs'].items())
        return f'({inputs}) {row["keys"] or row["whole"]}'
    for row in rows:
        before, after = row['before'], row['after']
        if decode is not None:
            before, after = decode(before), decode(after)
        row.update(keys=_keys_said(before, after, typed=decode is not None, ecma=ecma),
                   whole=f'was {value_text(before, ecma=ecma)}, now {value_text(after, ecma=ecma)}')
    place = f'{file}:{line}' if line else file
    detail = [f'in full: {first["whole"]}'] if first['keys'] else []
    detail += [said(row) + (f'; in full: {row["whole"]}' if row['keys'] else '') for row in rows if row is not first]
    if isinstance(cause, dict):
        detail.append(f'cause: {cause.get("name", "code")} {_shown(cause.get("before"))} -> {_shown(cause.get("after"))}'
                      f' ({cause["file"]}:{cause["line"]})')
    elif cause:
        detail.append(f'cause: {cause}')
    if why:
        detail.append(f'no flowguard comment: compared because {why}')
    def raised(value):
        return type(value) is dict and value.keys() == {'raises'}
    before = sum(raised(row['before']) and not raised(row['after']) for row in rows)
    after = sum(not raised(row['before']) and raised(row['after']) for row in rows)
    transitions = (f'; {before} of them raised before and return{"s" if before == 1 else ""} now' if before else '') + (
        f'; {after} of them returned before and raise{"s" if after == 1 else ""} now' if after else '')
    return Line('changed', f'changed:{target}', target,
                f'{name} ({place}): {said(first)}; {len(rows)}/{compared} inputs differ{transitions}',
                CHANGED_STEP, (place,), tuple(_one_line(text) for text in detail))


def value_text(value, *, ecma=False):
    """A recorded JSON value in the point's language, or a raised exception as `raises ...`. A ` -> ` inside it
    is written ` -\\u003e ` (the same value in Python and JSON), as ` -> ` is where a line puts its step."""
    if type(value) is dict and set(value) == {'raises'}:
        return f'raises {value["raises"]}'.replace(' -> ', ' -\\u003e ')
    return _spelled(value, ecma=ecma)


def input_text(value, *, ecma=False):
    """Give the exact order to reproduce a JS call. Keep the ordinary output comparison order."""
    return _spelled(value, ecma=True, preserve_order=True) if ecma else value_text(value)


def _spelled(value, *, ecma=False, preserve_order=False):
    """A JSON value as `value_text` spells it, a dict of the one key `raises` as data too (only a result is raised)."""
    import json
    from pathlib import PurePosixPath, PureWindowsPath
    def rendering(item, *, nested=False):
        if ecma and _encoded_date(item):
            return f'Date({item["$date"]})'
        if type(item) is dict:
            return '{' + ', '.join(f'{json.dumps(key, ensure_ascii=False)}: {rendering(item[key], nested=True)}'
                                   for key in (item if preserve_order else sorted(item))) + '}'
        if type(item) is list:
            return '[' + ', '.join(rendering(value, nested=True) for value in item) + ']'
        if type(item) is tuple:
            return '(' + ', '.join(rendering(value) for value in item) + (',' if len(item) == 1 else '') + ')'
        if type(item) is PurePosixPath or type(item) is PureWindowsPath:
            name = 'PosixPath' if type(item) is PurePosixPath else 'WindowsPath'
            return f'{name}({item.as_posix()!r})'
        as_json = nested or (ecma and (item is None or type(item) is bool))
        return json.dumps(item, ensure_ascii=False) if as_json else repr(item)
    return rendering(value).replace(' -> ', ' -\\u003e ')


def _encoded_date(value):
    return type(value) is dict and set(value) == {'$date'}


def _keyed(before, after, *, ecma=False):
    """Whether two values are read key by key (`_differences`): two dicts, or two lists of dicts of one length."""
    if type(before) is dict and type(after) is dict:
        return not (ecma and (_encoded_date(before) or _encoded_date(after)))
    return (type(before) is list and type(after) is list and len(before) == len(after) > 0
            and all(type(item) is dict and not (ecma and _encoded_date(item)) for item in (*before, *after)))


def _differences(before, after, path='', *, typed=False, ecma=False):
    """(added [(path, value)], removed [path], changed [(path, old, new)], equal) of two values `_keyed` reads, key by
    key in JSON's key order and item by item: a nested pair it reads too is read the same way (`summary.total`,
    `rows[1].b`, `[0].value` of a list), any other pair is compared whole by its JSON as `value_text` spells it (one
    key order, NaN equal to NaN, 1 apart from 1.0 and from True); `equal` counts the keys found equal."""
    import json
    def same(left, right):
        if typed:
            from .runtime import _checked, _encoded_equal
            trail = frozenset()
            return _encoded_equal(_checked(left, trail), _checked(right, trail))
        return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(right, sort_keys=True, ensure_ascii=False)
    added, removed, changed, equal = [], [], [], 0
    if type(before) is list:
        pairs = [(f'{path}[{index}]', True, old, True, new) for index, (old, new) in enumerate(zip(before, after))]
    else:
        def named(key):
            return (f'{path}.{key}' if path else key) if re.fullmatch(r'[\w$-]+', key) else \
                f'{path}[{json.dumps(key, ensure_ascii=False)}]'
        pairs = [(named(key), key in before, before.get(key), key in after, after.get(key))
                 for key in sorted(set(before) | set(after))]
    for where, was, old, now, new in pairs:
        if not now:
            removed.append(where)
        elif not was:
            added.append((where, new))
        elif same(old, new):
            equal += 1
        elif _keyed(old, new, ecma=ecma):
            more = _differences(old, new, where, typed=typed, ecma=ecma)
            added, removed, changed, equal = added + more[0], removed + more[1], changed + more[2], equal + more[3]
        else:
            changed.append((where, old, new))
    return added, removed, changed, equal


def _keys_said(before, after, *, ecma=False, typed=False):
    """What changed between a dict result and its baseline (or a list of dicts as long), key by key (`_differences`):
    `now adds demandPeriodConvention='legacy-half-open', removes legacy, changes reportVersion from 1 to 2 (3 other
    keys equal)`, at most KEYS keys named and the others counted (`(2 more keys differ, 3 other keys equal)`); '' for
    any other pair (a raised exception too), and for one whose values differ only where `value_text` spells them
    alike."""
    raised = any(type(value) is dict and set(value) == {'raises'} for value in (before, after))
    if raised or not _keyed(before, after, ecma=ecma):
        return ''
    added, removed, changed, equal = _differences(before, after, typed=typed, ecma=ecma)
    named = [*(('adds', f'{where}={_spelled(new, ecma=ecma)}') for where, new in added),
             *(('removes', where) for where in removed),
             *(('changes', f'{where} from {_spelled(old, ecma=ecma)} to {_spelled(new, ecma=ecma)}')
               for where, old, new in changed)]
    if not named:
        return ''
    verbs = {}
    for verb, said in named[:KEYS]:
        verbs.setdefault(verb, []).append(said)
    more = len(named) - KEYS
    counted = [*([f'{more} more key{"s" * (more != 1)} differ{"s" * (more == 1)}'] if more > 0 else []),
               *([f'{equal} other key{"s" * (equal != 1)} equal'] if equal else [])]
    said = 'now ' + ', '.join(f'{verb} {_listed(items)}' for verb, items in verbs.items())
    return (said + (f' ({", ".join(counted)})' if counted else '')).replace(' -> ', ' -\\u003e ')


def split_step(text):
    """(what, step) of a message that ends in its own next step after ` -> `, split at the last one (the words before it
    may quote project text); (text, '') without one."""
    what, arrow, step = text.rpartition(' -> ')
    return (what, step) if arrow else (text, '')


def load_step(message):
    """(what, step) of the red line of an intent file the loader refused (`load FILE:LINE`): a retired name says
    what to do instead (`api.removed`), any other refusal to correct the declaration; until then none of the file is
    checked. A removed name the file reaches only when it runs (`api.distinct(...)`, `flow(**options)`) comes as the
    loader's `IntentError: [line N: ]` text and reads as the static refusal's line."""
    from ..structure.readers.registry import RETIRED_SOURCE_REASON, RETIRED_SOURCE_STEP
    from .api import is_retired_message
    text = ascii_text(message)
    refusal = re.sub(r'\AIntentError: (?:line \d+: )?', '', text)
    what, step = split_step(refusal)
    if step == RETIRED_SOURCE_STEP and what.endswith(': ' + RETIRED_SOURCE_REASON):
        return what, step
    if step and is_retired_message(refusal):
        return what, step + '; until then none of its file is checked'
    return text, 'correct this declaration; until then none of its file is checked'


def load_finding_name(place, what):
    """Keep distinct migrations on one line of source, sharing the identity across runners."""
    from ..structure.readers.registry import RETIRED_SOURCE_REASON
    from .api import REMOVED

    subject = what.removesuffix(': ' + RETIRED_SOURCE_REASON)
    if subject != what:
        file = place.rpartition(':')[0] or place
        return f'load:{file}:{subject}'

    label, marker, rest = what.partition(' was removed in 8.0')
    if marker and not rest and label.startswith('rule(..., ') and label in REMOVED:
        return f'load:{place}:{label}'
    return f'load:{place}'


def ascii_text(text):
    """A FlowGuard text written before 4.3 with its full-width punctuation and arrows in ASCII."""
    from .owners import _ascii
    return _ascii(str(text))


# ---- same-name copies -----------------------------------------------------------------------------
# The words of one input of same-name copies: `copy_says` for the 4.3 lines, `copy_answers` for the reason a pytest
# session or `check` gives a pair it could not compare at the baseline (`plugin.compare_copies`).

def copy_answers(answers, same, show, owner=None, total=None, apart=()):
    """What same-name copies answered one input, and the next step, without choosing which copy is right.

    `answers` is [(place, value)] in plan order; equal values (`same`) form one group, listed by its size
    (the reference group first when `owner`, the reference location, is one of them): `3 copies: 2 return 52 (a, b), 1 returns 1 (c)`.
    `total` counts the copies, also those without an answer on this input. `apart` [(place, input)] are copies
    that answer this input as the owner does but differ from it on another input, named on that input's line:
    they are listed after the groups, never counted with the owner. Without an owner the step leaves the
    choice to the reader, also for one answer each; with one, the owner is the reference its copies follow."""
    aside = dict(apart)
    groups = []
    for place, value in answers:
        if place in aside:
            continue
        group = next((group for group in groups if same(group[0], value)), None)
        if group is None:
            groups.append((value, [place]))
        else:
            group[1].append(place)
    groups.sort(key=lambda group: (owner not in group[1], -len(group[1])))
    shown = lambda place: ('reference ' if place == owner else '') + place
    missing = (total or len(answers)) - len(answers)
    text = (f'{len(answers)} copies' + (f' (plus {missing} copies without a result for this input)' if missing else '') + ': '
            + ', '.join(f'{len(places)} copies return {show(value)} ({", ".join(map(shown, places))})' for value, places in groups)
            + (f', plus {len(aside)} copies differ from the reference on other inputs: ' + ', '.join(f'{place} ({where})' for place, where in aside.items())
               if aside else ''))
    if owner is not None:
        others = [place for value, places in groups if owner not in places for place in places]
        return text, f'make {", ".join(others)} agree with the reference'
    return text, 'first decide which copy is correct, then make ' + ('the other copy' if len(answers) == 2 else 'the remaining copies') + ' agree with it'


def copy_says(answers, same, show, owner=None, total=None, apart=(), limit=PLACES):
    """(what, step) of one input of same-name copies in the words of the 4.3 lines, without choosing which copy is
    right: `a.py:f returns 52, b.py:g returns 53`; copies with one answer are listed together (`a and b return 52`),
    the reference first when `owner` names it, whose step is then to make the others agree with it. `apart` and
    `total` as in `copy_answers`. At most `limit` copies are named (None: all), as a line names at most three
    places: the others are counted in the group of their answer (`c and 2 other copies return 53`), never cut out
    of it, and the step names only the copies the text names (`copies_issue` keeps every copy in the detail)."""
    aside = dict(apart)
    groups = []
    for place, value in answers:
        if place in aside:
            continue
        group = next((group for group in groups if same(group[0], value)), None)
        if group is None:
            groups.append((value, [place]))
        else:
            group[1].append(place)
    groups.sort(key=lambda group: (owner not in group[1], -len(group[1])))
    room = len(answers) + len(aside) if limit is None else limit
    named = set()
    def name(places):
        nonlocal room
        shown = places[:room]
        room -= len(shown)
        named.update(shown)
        return shown, len(places) - len(shown)
    def others(count):
        return f'{count} other cop{"y" if count == 1 else "ies"}'
    def who(places):
        shown, hidden = name(places)
        names = [('the reference ' if place == owner else '') + place for place in shown] + ([others(hidden)] if hidden else [])
        return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
    text = ', '.join(f'{who(places)} {"returns" if len(places) == 1 else "return"} {show(value)}' for value, places in groups)
    if aside:
        shown, hidden = name(list(aside))
        text += '; ' + ', '.join([*(f'{place} differs from the reference on {aside[place]}' for place in shown),
                                  *([f'{others(hidden)} differ{"s" * (hidden == 1)} from the reference on other inputs'] if hidden else [])])
    missing = (total or len(answers)) - len(answers)
    if missing:
        text += f'; {missing} other cop{"y has" if missing == 1 else "ies have"} no result for this input'
    if owner is not None:
        wrong = [place for value, places in groups if owner not in places for place in places]
        listed = [place for place in wrong if place in named]
        hidden = len(wrong) - len(listed)
        listed = ', '.join(listed) + (' and ' if listed and hidden else '') + (others(hidden) if hidden else '')
        return text, f'make {listed} agree with the reference'
    return text, 'decide which copy is right, then make the ' + ('other agree' if len(answers) == 2 else 'others agree')


def parameters_differ(was, now):
    """The not compared reason of a function whose recorded inputs its baseline version takes as other parameters
    (`plugin.baseline_call`, `vitest.shifted`): one head for every function, which the block's summary counts as one
    reason, both versions after it (`was f(record), now f(kind, record)`, in `show --last`)."""
    return f'parameters differ from the baseline (was {was}, now {now})'


PARAMETERS_STEP = 'check whether these are copies of one decision, then correct the code or the marks'
# What is true of JS/TS copies whose parameter names differ (`anchors._parameters_issue`, in the detail): a `//` comment
# maps no names, as a Python copy's `# flowguard: same NAME(days=overdue_days)` does.
FOREIGN_PARAMETERS = ('FlowGuard gives JS/TS copies each input by position and reads a parameter of another name as '
                      'another input; // flowguard: same names no parameters, so JS/TS copies are compared only where '
                      'their parameters have the same names')


def copies_parameters(signatures, limit=PLACES):
    """(what, step) of same-name copies that take different parameters, so that one input cannot be given to every one
    of them (`plugin.compare_copies`, the vitest report): `signatures` [(place, parameters)] in plan order, each
    `place(parameters)` (`scope.py:can_view(user, project) and scope.py:visible_projects(user, projects) take different
    parameters`). At most `limit` copies are named, the others counted. Copies of one decision take the same inputs;
    the step leaves open whether these are copies at all, as a boolean check and a list projection marked with one name
    are not."""
    shown = [f'{place}{parameters}' for place, parameters in signatures[:limit]]
    hidden = len(signatures) - len(shown)
    if hidden:
        shown.append(f'{hidden} other cop{"y" if hidden == 1 else "ies"}')
    named = shown[0] if len(shown) == 1 else ', '.join(shown[:-1]) + ' and ' + shown[-1]
    return f'{named} take different parameters', PARAMETERS_STEP


PARAMETERS = 'parameters'       # the member of a `same:NAME` finding whose copies take different parameters


def parameters_finding(name, what, step, places, *, old, detail=()):
    """The `same:NAME` finding of copies that take different parameters (`copies_parameters`) that the flowguard
    comments show (`anchors._index`, an issue of code 'parameters') or `check` finds where no comment does: one member
    (PARAMETERS) naming each copy (`places`, `path:function`), so check --static, pytest, check and vitest give it as
    one line. It is judged against the task start as every same-name finding is (`deliver`), by one route in every
    runner: `old` is whether the copies took these parameters at the task start (`anchors.parameters_then`, from the
    baseline's facts of the copies' files, `owners.Findings.old_parameters`). It is this change's, red, where the
    change adds or changes a copy's parameters or its comment, and without a baseline; else it is old, whatever else the
    change edits in a copy's file: `before` (or `known` where a known entry naming `same:NAME` speaks for it) in a run
    that touches a copy's file, no line in one that touches none of them, `before` with --all. The brief counts a red
    of it as before once new-task has moved the baseline past it (`cli._last_reds`). A comparison that runs the copies
    says nothing more of a group the comments name so."""
    files = frozenset(place.rpartition(':')[0] for place in places)
    return finding('same', f'same:{name}', f'same {name}', [what], step, function=PARAMETERS, places=places,
                   files=files, detail=detail, fresh=not old)


def copies_issue(name, fresh, old, *, places, files=()):
    """The `same:NAME` finding (`deliver`) of same-name copies from the `copy_partition` lines worded by `copy_says`:
    one member per line, the pairs of copies it shows to differ (`a|b`, sorted), new where this change broke them
    (`fresh`), else old. Its places are the copies the line names; it is touched where a copy's file is. Of more than
    three copies, which a line names three of (`copy_says`), every copy is named in the detail. A line of no input
    (`where` '': copies that take different parameters, `copies_parameters`) says its text alone."""
    from .health import Issue, LINES_ONLY
    parts, new = [], set()
    for lines, added in ((fresh, True), (old, False)):
        for where, text, step, pairs in lines:
            function = ';'.join(sorted('|'.join(sorted(pair)) for pair in pairs))
            named = tuple(sorted((place for place in set(places) if place in text), key=text.find))
            parts.append((function, named, f'on {_one_line(where)}: {_one_line(text)}' if where else _one_line(text), step))
            if added:
                new.add(function)
    every = list(dict.fromkeys(places))
    return Issue(f'same:{name}', LINES_ONLY, f'same {name}', f'same {name}: copies disagree', parts[0][3] if parts else '',
                 files=frozenset(files), family='same', subject=f'same {name}', parts=tuple(parts),
                 fresh=frozenset(new), detail=(f'copies: {", ".join(every)}',) if len(every) > PLACES else ())


@dataclass(frozen=True)
class CopyEvidence:
    """Sealed answers available to combine before rendering a full check's copy findings."""

    rows: tuple
    reference: str | None
    places: tuple[str, ...]
    parameters: tuple | None = None

    def uses_reference(self):
        return self.reference is not None and any(place == self.reference for _, answers, _, _ in self.rows
                                                  for place, _ in answers)

    def same_group(self, other):
        return (self.reference == other.reference and set(self.places) == set(other.places)
                and self.parameters == other.parameters and self.uses_reference() == other.uses_reference())

    def findings(self, name, *, additional=None):
        """An explicit full comparison separates old and new even when it has no test evidence to add."""
        from .runtime import _decoded, _encoded_equal

        rows = [*self.rows, *(row for evidence in additional for row in evidence.rows)] if additional else self.rows
        show = lambda value: value_text(_decoded(value))
        fresh, old, _ = copy_partition(rows, _encoded_equal, show, self.reference, len(self.places),
                                       words=copy_says, distinct_pairs=additional is not None)
        if self.parameters is not None:
            line, took = self.parameters
            (old if took else fresh).insert(0, line)
        files = {place.rpartition(':')[0] for place in self.places}
        # The same pair can differ historically on one input and be newly broken on another.
        groups = ((fresh, ()), ((), old)) if additional is not None else ((fresh, old),)
        return tuple(copies_issue(name, new, prior, places=self.places, files=files)
                     for new, prior in groups if new or prior)


def copy_lines(inputs, same, show, owner=None, total=None, *, only=None, words=None, distinct_pairs=False):
    """The lines of one same-name red, in the same words in pytest and `check`: [(input, text, step, pairs)].

    `inputs` [(input, [(place, value)])] is what the copies answered each input, in the order to report. A line
    is kept on an input where it first shows a copy that differs from the owner (`owner`, its place), so each
    such copy is named, with its step, on its own first input that differs; without an owner that answers, where
    it first shows two copies that differ. `pairs` holds the pairs of places the line shows to differ. On another
    line a copy that answers as the owner but differs from it elsewhere is set apart (`copy_answers`). `only`, one
    set of pairs per input, keeps each input to those of its pairs. `words` words each line (`copy_answers` when
    None, the reason of a pair whose baseline could not run; `copy_says` for the 4.3 block).
    Where a full check merges sources of evidence, `distinct_pairs` shows each pair on its first witness only."""
    owned = owner is not None and any(place == owner for _, answers in inputs for place, _ in answers)
    kept, seen = [], set()
    for number, (where, answers) in enumerate(inputs):
        pairs = _differing(answers, same, owner if owned else None)
        if only is not None:
            pairs &= only[number]
        if pairs - seen:
            kept.append((where, answers, pairs - seen if distinct_pairs else pairs))
        seen |= pairs
    lines = []
    for where, answers, pairs in kept:
        count = total
        if distinct_pairs:
            members = set().union(*pairs)
            relevant = [(place, value) for place, value in answers if place in members]
            if total is not None:
                count = total - (len(answers) - len(relevant))
            answers = relevant
        values = dict(answers)
        apart = [(place, next(other for other, _, theirs in kept if frozenset((owner, place)) in theirs))
                 for place, value in answers
                 if owned and place != owner and same(values[owner], value)
                 and any(frozenset((owner, place)) in theirs for _, _, theirs in kept)]
        text, step = (words or copy_answers)(answers, same, show, owner=owner if owned else None, total=count, apart=apart)
        lines.append((where, text, step, pairs))
    return lines


def _differing(answers, same, owner=None):
    """The pairs of places one input shows to differ: each copy that differs from the owner, or without one
    every two copies that differ. An input the owner does not answer shows none."""
    if owner is not None:
        values = dict(answers)
        return {frozenset((owner, place)) for place, value in answers
                if owner in values and not same(values[owner], value)}
    return {frozenset((place, other)) for number, (place, value) in enumerate(answers)
            for other, theirs in answers[number + 1:] if not same(value, theirs)}


def copy_partition(rows, same, show, owner=None, total=None, *, words=None, distinct_pairs=False):
    """Each input judged on its own against the copies' versions at the baseline (design 4.5): neither an old
    disagreement nor an input whose baseline could not run hides a pair of copies newly broken on another input.

    `rows` [(input, now, old, unknown)]: what the copies answer the input now ([(place, value)]), what they answered
    it at the baseline ({place: (value, raised)}) and the places whose baseline could not run on it; a place in
    neither did not exist at the baseline. A pair that differs now is red where it agreed at the baseline (or one
    of its copies is new), before where it already differed on this input, and not compared where a baseline of
    it could not run or both raised the same exception there. Returns the `copy_lines` of each, in that order,
    worded by `words` (`copy_lines`)."""
    inputs = [(where, now) for where, now, _, _ in rows]
    owned = owner if owner is not None and any(place == owner for _, now in inputs for place, _ in now) else None
    split = ([], [], [])
    for where, now, old, unknown in rows:
        kinds = (set(), set(), set())
        for pair in _differing(now, same, owned):
            first, second = pair
            if pair & unknown:
                kind = 2
            elif first in old and second in old:
                (value, raised), (theirs, raised_too) = old[first], old[second]
                kind = 2 if raised and raised_too and same(value, theirs) else 0 if same(value, theirs) else 1
            else:
                kind = 0
            kinds[kind].add(pair)
        for lines, pairs in zip(split, kinds):
            lines.append(pairs)
    return tuple(copy_lines(inputs, same, show, owner, total, only=pairs, words=words, distinct_pairs=distinct_pairs)
                 for pairs in split)


def copy_inputs(recorded, numbers, limit=64, *, preserve_order=False):
    """The inputs same-name copies are compared on (design 4.5), at most `limit`, and what that cut left out.

    In this order: the recorded inputs; the first recorded input that has a number, with each numeric field set to
    zero and each number the copies use; each recorded input with each of those numbers in each numeric field;
    the neighbours (+1 and -1) of the numeric fields of all of these. Up to half of the inputs are kept for the
    numbers before the recorded inputs are cut, so neither many recorded calls nor a long table pushes the other
    out. Equal JSON is kept once (preserving object key order when JS can observe it); a non-finite
    number never enters; an int and a float stay apart (1 is not 1.0),
    and a bool or None is no number. Rows are made one at a time until `limit` are kept. `recorded` and the inputs
    are {field: value}. The cut counts recorded inputs and numbers from the copies that no input tries."""
    import itertools
    import json
    import math
    finite = lambda row: not any(type(value) is float and not math.isfinite(value) for value in row.values())
    encode = lambda row: json.dumps(row, sort_keys=not preserve_order, allow_nan=False)
    numeric = lambda row: [key for key, value in row.items() if type(value) in (int, float)]
    numbers = list({(type(number), number): number for number in numbers
                    if type(number) in (int, float) and math.isfinite(number)}.values())
    spread_numbers = [0, *(number for number in numbers if type(number) is not int or number != 0)]
    recorded = list({encode(row): row for row in recorded if finite(row)}.values())
    def spread(rows):
        return ({**row, key: number} for row in rows for key in numeric(row) for number in spread_numbers)
    def neighbours(rows):
        return ({**row, key: row[key] + step} for row in rows for key in numeric(row) for step in (-1, 1))
    first = next(([row] for row in recorded if numeric(row)), [])
    reserved = {}
    for row in spread(first):
        if len(reserved) == limit // 2:
            break
        reserved.setdefault(encode(row), row)
    room = limit - len(reserved)
    inputs, seen = [], set()
    for row in itertools.chain(recorded[:room], reserved.values(), recorded[room:], spread(recorded),
                               neighbours(recorded), neighbours(spread(recorded))):
        if len(inputs) == limit:
            break
        encoded = encode(row) if finite(row) else None
        if encoded is not None and encoded not in seen:
            seen.add(encoded)
            inputs.append(row)
    tried = {(type(value), value) for row in inputs for value in row.values() if type(value) in (int, float)}
    # a number no input has a field for (no recorded number) is not tried, but the cut did not leave it out
    return inputs, dict(recorded=sum(encode(row) not in seen for row in recorded),
                        numbers=sum((type(number), number) not in tried for number in numbers) if first else 0)


def copy_cut(name, limit, left):
    """The grey line that names what the `limit` of a same-name comparison left out (`copy_inputs`), or None."""
    recorded, numbers = left['recorded'], left['numbers']
    parts = ([f'{recorded} recorded input{"s" if recorded != 1 else ""}'] if recorded else []) + (
        [f'{numbers} number{"s" if numbers != 1 else ""} the copies use'] if numbers else [])
    return f'{name}: compared on {limit} inputs; {" and ".join(parts)} left out' if parts else None


def copy_recording_summary(name, compared_count, rejected_count):
    inputs = f'{compared_count} input{"s" if compared_count != 1 else ""}'
    calls = f'{rejected_count} call{"s" if rejected_count != 1 else ""}'
    return f'{name}: compared on {inputs}: agree; {calls} not recorded (non-JSON arguments)'


# The two routes of rule 7 of the FlowGuard rules block by which the owner's decision is stored before a rule changes.
STORE_ROUTES = ('typed words with python -m flowguard req add - --id R<n>, or their pick among options you offered with '
                'python -m flowguard req add REPLY --id R<n> --offer FILE --picked "TEXT"')


def rule_call_detail(test, inputs, other):
    """The call of `test` with `inputs` at which a rule disagrees; `other`: the anchor names a calibrated_by test and
    `test` is not it, by the plugin's one match of that name (`Observations._named_test`)."""
    return f'at the call of {test} ({C.show_cell(inputs)})' + ('; not the calibrated_by test' if other else '')


def rule_steps(rule_id, homes, where, messages=(), *, changed_files=()):
    """The next step of a violated rule by what its red `messages` say, in the same words in pytest, `check` and
    the vitest report (no messages: the code disagrees). The code disagrees with the rule (`-> rule X, code Y`):
    correct the code at `homes`, the places where it disagrees (`change the code so a.py:f follows rule R`, `so
    a.py:f and b.py:g follow rule R`). The rule disagrees with its own regression rows (`self:`): correct the rows
    or the rule at `where`. Two rules decide a cell
    differently (`conflict A vs B`): one of them stays, which only the owner can choose; their decision is stored first,
    by either route of the FlowGuard rules block (their typed words, or their pick among options the agent offered), then
    the rule changes. Any other red without a step of its own: correct the rule's source, binding or rows. When the
    need changed, the owner's new decision is stored first, by either route (STORE_ROUTES), then the rule changes."""
    kinds, conflicts, shadowed = set(), [], []
    # A row the rule itself contradicts also fails against code that agrees with the rule. Keep the row direction.
    said = '\n'.join(map(str, messages))
    wrong_rows = set(re.findall(r'^self: .*? on its own row (L\d+) ', said, re.M))
    for message in messages or ('-> rule',):
        text = str(message)
        pair = re.match(r'conflict (\S+) vs (\S+) at ', text)
        row = re.search(r'\(row (L\d+)\)', text)
        if '-> rule ' in text and row and row[1] in wrong_rows:
            continue
        if pair:
            conflicts.append(f'rules {pair[1]} and {pair[2]} conflict; only the owner can choose which holds; ')
        elif match := re.search(r'; ([\w.]+) was imported from [^\n]+, outside the project; the map names ', text):
            shadowed.append(f'{match[1]} is shadowed on the import path; ')
        elif 'predicate raised ' in text:
            kinds.add('predicate')
        elif text.startswith('self: '):
            kinds.add('rows')
        elif '-> rule ' in text:
            kinds.add('code')
        elif ' -> ' not in text:
            kinds.add('other')
    steps = list(dict.fromkeys([*conflicts, *shadowed]))
    home_files = {home.partition(':')[0] for home in homes if ':' in home}
    code = f'change the code so {_listed(homes)} {"follows" if len(set(homes)) == 1 else "follow"} rule {rule_id}; '
    if changed_files and home_files and all(':' in home for home in homes) and not home_files.intersection(changed_files):
        code = (f'{_listed(homes)} {"is" if len(set(homes)) == 1 else "are"} unchanged since the task start; '
                f'this change edits {_listed(sorted(changed_files))}; ')
    steps += [step for kind, step in (
        ('predicate', "the rule's author decides its value there; "),
        ('code', code),
        ('rows', f'correct regression rows or rule {where} so the rule and its regression rows agree; '),
        ('other', f'inspect rule {where} and correct its source, binding or regression rows; ')) if kind in kinds]
    if conflicts:
        steps.append(f'when the owner decides, first store their {STORE_ROUTES}, then update rule {where}')
    elif steps:
        steps.append(f"if requirements changed, first store the owner's new {STORE_ROUTES}, then update rule {where}")
    return steps


def _listed(places):
    """`a`, `a and b`, `a, b and c`: the places, each once, in their order."""
    places = list(dict.fromkeys(places))
    return places[0] if len(places) == 1 else ', '.join(places[:-1]) + ' and ' + places[-1]


def _grey(text):
    """(subject, reason) of a grey line written as `NAME: reason` (a FlowGuard text in ASCII, `ascii_text`)."""
    head, found, rest = text.partition(': ')
    if found and head and len(head) <= 80 and '=' not in head and ' ' not in head.strip('[]:.'):
        return head, rest
    return '', text


def missing_start(commit):
    """The one line of a run whose recorded task start this repository lacks (a shallow clone, collected history,
    another clone's cache): it compares nothing, and new-task records HEAD."""
    return f'FlowGuard(recorded task baseline {commit[:7]} is not in this repository: old/new comparison is off; first run python -m flowguard new-task)'


def class_label(atoms, truth, kinds, witness):
    """Intersect readable comparison bounds; preserve relations between axes."""
    import ast
    from math import ceil, floor
    bounds, relations, other = defaultdict(list), defaultdict(set), []
    signs = {ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>=', ast.Eq: '=', ast.NotEq: '!='}
    opposite = {'<': '>=', '<=': '>', '>': '<=', '>=': '<', '=': '!=', '!=': '='}
    reverse = {'<': '>', '<=': '>=', '>': '<', '>=': '<=', '=': '=', '!=': '!='}
    for (text, _, env), yes in zip(atoms, truth):
        if yes is None:
            continue
        expression = ast.parse(text, mode='eval').body
        if isinstance(expression, ast.Name) and expression.id in kinds:
            if kinds[expression.id].name not in ('bool', 'enum', 'str'):
                bounds[(expression.id, kinds[expression.id].name == 'int')].append(('!=' if yes else '=', 0))
            continue
        if (isinstance(expression, ast.Compare) and len(expression.ops) == 1
                and isinstance(expression.ops[0], (ast.Is, ast.IsNot))
                and any(isinstance(node, ast.Constant) and node.value is None
                        for node in (expression.left, *expression.comparators))):
            continue  # Optional absence is already an explicit input class.
        if not isinstance(expression, ast.Compare) or len(expression.ops) != 1 or type(expression.ops[0]) not in signs:
            other.append(text if yes else f'not ({text})')
            continue
        left, right = expression.left, expression.comparators[0]
        operator = signs[type(expression.ops[0])]
        operator = operator if yes else opposite[operator]
        if isinstance(left, ast.Name) and isinstance(right, ast.Name) and left.id in kinds and right.id in kinds:
            pair = tuple(sorted((left.id, right.id)))
            relations[pair].add(operator if pair[0] == left.id else reverse[operator])
            continue
        value = C.const_value(right, dict(env), set(kinds))
        if value is None:
            value = C.const_value(left, dict(env), set(kinds))
            left, operator = right, reverse[operator]
        names = {node.id for node in ast.walk(left) if isinstance(node, ast.Name)}
        if value is not None and type(value[1]) in (int, float, Decimal) and names and names <= kinds.keys():
            integer = all(kinds[name].name == 'int' for name in names) and not any(isinstance(node, ast.Div) or isinstance(node, ast.Constant) and type(node.value) is not int for node in ast.walk(left))
            bounds[(ast.unparse(left), integer)].append((operator, value[1]))
        elif not names <= {name for name, kind in kinds.items() if kind.name in ('bool', 'enum', 'str')}:
            other.append(text if yes else f'not ({text})')
    parts = []
    for (expression, integer), conditions in bounds.items():
        lower = [(floor(value) + 1 if integer and op == '>' else ceil(value) if integer else value, integer or op == '>=') for op, value in conditions if op in ('>', '>=')]
        upper = [(ceil(value) - 1 if integer and op == '<' else floor(value) if integer else value, integer or op == '<=') for op, value in conditions if op in ('<', '<=')]
        equal = [value for op, value in conditions if op == '=']
        low = max(lower, key=lambda pair: (pair[0], not pair[1])) if lower else None
        high = min(upper, key=lambda pair: (pair[0], pair[1])) if upper else None
        if equal or low and high and low[0] == high[0] and low[1] and high[1]:
            parts.append(f'{expression}={_shown(equal[0] if equal else low[0])}')
        elif low and high:
            parts.append(f'{expression}={_shown(low[0])}..{_shown(high[0])}' if integer else
                         f'{_shown(low[0])} {"<=" if low[1] else "<"} {expression} {"<=" if high[1] else "<"} {_shown(high[0])}')
        elif low:
            parts.append(f'{expression}{">=" if low[1] else ">"}{_shown(low[0])}')
        elif high:
            parts.append(f'{expression}{"<=" if high[1] else "<"}{_shown(high[0])}')
        for op, value in conditions:
            if op == '!=' and not (low and value < low[0] or high and value > high[0]):
                parts.append(f'{expression}!={_shown(value)}')
    for (left, right), operators in relations.items():
        if '=' in operators or {'<=', '>='} <= operators:
            parts.append(f'{left}={right}')
        else:
            parts.extend(f'{left}{op}{right}' for op in sorted(operators))
    parts.extend(f'{name}={_shown(witness[name])}' for name, kind in kinds.items()
                 if kind.name in ('bool', 'enum', 'str') or witness[name] is None)
    return ', '.join(dict.fromkeys(parts + other)) or C.show_cell(witness)
