"""The intent API used in tests/intent/*.py (design 2.3).

A rule is a partial predicate over typed fields: it returns a value, Refused(type, contains=...)
or None (no opinion). Rows hold literals only (checked from the file's AST at load time), and
every row says why it matters. Source anchors and Flow relations bind real code readings.
Declarations are checked by the loader and executed only as ordinary pytest items.
"""
from __future__ import annotations

import re
import sys
from itertools import islice
from datetime import date, datetime, timedelta
from decimal import Decimal as D

__all__ = ["rule", "row", "flow", "Node", "Read", "Relation", "Refused", "IntentError", "D", "date",
           "datetime", "timedelta"]

ID = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")
WHERE = re.compile(r"[^:\s][^:]*\.py:[1-9][0-9]*\Z")
_MISSING = object()


def _declare(namespace, item):
    # Pytest may have imported a test module before its intent is read. Keep
    # declarations with the namespace that made them so a load can reuse it.
    namespace.setdefault('_flowguard_declarations', []).append(item)
    return item

# Retired intent APIs and their replacements. The loader refuses an intent
# file that names one before running it (`loader.literal_problems`); in Python, reading the name raises the same text.
_FLOW_ORDER = 'declare the order as flow(ID, source=..., nodes=[Node(...), ...], edges=[...])'
_NO_STATE_CHANGES = "delete it; use an ordinary test to check the state change"
# In their 7.x positional order, including options that used to be legal by keyword.
_RETIRED_RULE_OPTIONS = {
    'overrides': 'write the agreed exception in the predicates so overlapping rules agree',
    'supersedes': 'keep the rule ID and its homes, update its source, and use row(retired=...) for a retired case',
    'total': 'exercise the required cases in an ordinary test',
    'uses': 'declare the lower reading with a Flow Node and Relation, or cover it with an ordinary test',
    'confirmed': 'cite the recorded owner words, choice or authorized document directly',
}


def _rule_form(name):
    return f'rule(..., {name}=...)'


def retired_rule_arguments(positional_count, keyword_names):
    """The retired options present in a call, in the old signature's order."""
    return tuple(_rule_form(name) for index, name in enumerate(_RETIRED_RULE_OPTIONS, 4)
                 if positional_count > index or name in keyword_names)


_STATIC_PATHS = dict.fromkeys(
    ('flowguard.intent.flow_paths', 'flowguard.intent.flow.static_check', 'check_flow(static=...)'),
    'exercise the intended routes in tests and check the observed Flow'
)
REMOVED = {
    **_STATIC_PATHS,
    'precedes': _FLOW_ORDER,
    'guarded_by': _FLOW_ORDER,
    'transitions': _NO_STATE_CHANGES,
    'Transition': _NO_STATE_CHANGES,
    'flow(transitions=)': "delete transitions= from this flow; 5.0 checks no state changes",
    'checks': 'bind the rule to its scenario test with flow(ID, ..., relations=[Relation(RULE, {...}, Read(...))])',
    'distinct': ('delete it; make rules sharing a decides= key agree where they overlap, and '
                 'python -m flowguard known add copies:NAME --act ignore --why TEXT records copies that are meant to differ '
                 'once python -m flowguard check --all lists them'),
    'structure_rule': 'delete it; use the ledger for a fallback or an ordinary test for the source fact',
    'allow': 'delete it with its structure_rule',
    'states': 'write an ordinary test, or a rule with rows',
    **{_rule_form(name): step for name, step in _RETIRED_RULE_OPTIONS.items()},
    'pytest.mark.rule': 'delete the marker; a rule is checked at its anchors, not through marked tests',
}


def removed(name):
    """The diagnostic shared by the SDK and the loader for a retired name."""
    label = 'states()' if name == 'states' else name
    version = '8.0' if name == 'states' or name in _STATIC_PATHS or name.startswith('rule(..., ') else '5.0'
    return f'{label} was removed in {version} -> {REMOVED[name]}'


def is_retired_message(text):
    name = text.partition(' was removed in ')[0].removesuffix('()')
    return name in REMOVED and text == removed(name)


def __getattr__(name):
    """Importing or reading a retired name raises IntentError with its replacement."""
    if name in REMOVED:
        raise IntentError(removed(name))
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


class IntentError(Exception):
    """A load-time refusal of intent the tool cannot check; the message names the line."""


class Refused:
    """An expected refusal: the code must raise an exception of this type (or a subclass) whose
    message contains every `contains` text. 1.x could not say "must raise X naming both requirements"."""
    __slots__ = ("type", "contains")

    def __init__(self, type, contains=()):
        self.type = type if isinstance(type, str) else type.__name__
        self.contains = (contains,) if isinstance(contains, str) else tuple(contains)

    def matches(self, error: BaseException) -> bool:
        names = {k.__name__ for k in builtins_type(error).__mro__}
        return self.type in names and all(text in str(error) for text in self.contains)

    def __eq__(self, other):
        return isinstance(other, Refused) and (self.type, self.contains) == (other.type, other.contains)

    def __hash__(self):
        return hash((self.type, self.contains))

    def __repr__(self):
        tail = "" if not self.contains else f", contains={self.contains[0]!r}" if len(self.contains) == 1 \
            else f", contains={self.contains!r}"
        return f"Refused({self.type}{tail})"


builtins_type = type


class Row:
    """One literal case: inputs, the expected answer and why it matters (a lesson never shrinks silently)."""

    def __init__(self, inputs: dict, expect, why: str, retired, line: int, origin=None):
        self.inputs, self.expect, self.why, self.retired, self.line = inputs, expect, why, retired, line
        self.origin = origin
        self.rule = None

    def __repr__(self):
        return "row(" + ", ".join(f"{k}={v!r}" for k, v in self.inputs.items()) + f" -> {self.expect!r})"


def row(*args, expect=_MISSING, why=None, retired=None, **inputs) -> Row:
    caller = sys._getframe(1)
    position = next(islice(caller.f_code.co_positions(), caller.f_lasti // 2, None))
    line = position[0] or caller.f_lineno
    if args:
        raise IntentError(f"line {line}: row() takes named fields only")
    if expect is _MISSING:
        raise IntentError(f"line {line}: a row needs expect=")
    if not isinstance(why, str) or not why.strip():
        raise IntentError(f"line {line}: a row needs why= (the reason this case matters)")
    if retired is not None and (not isinstance(retired, str) or not retired.strip()):
        raise IntentError(f"line {line}: retired= takes the reason the row no longer applies")
    return Row(inputs, expect, why, retired, line, (caller.f_code.co_filename, *position))


def equivalents(value, line: int) -> tuple:
    """Validate and retain existing equivalent= pairs for saved rules and row signatures."""
    if not value:
        return ()
    items = [value] if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str) else list(value)
    out = []
    for it in items:
        if not (isinstance(it, (tuple, list)) and len(it) == 2 and isinstance(it[0], str) and WHERE.match(it[0])
                and isinstance(it[1], str) and it[1].strip()):
            raise IntentError(f"line {line}: equivalent= takes (\"file.py:line\", \"reason\") pairs, got {it!r}")
        out.append((it[0], it[1].strip()))
    return tuple(out)


class _AnchorBinding:
    """A resolved code comment, without a project-owned call adapter."""
    def __init__(self, rule, anchor, name='', equivalent=()):
        self.rule, self.anchor = rule, anchor
        self.name = name or anchor.name
        self.target = anchor.target if anchor else 'anchor:' + self.name
        self.line = anchor.line if anchor else rule.line
        self.equivalent = equivalent

    @property
    def vitest_home(self):
        """A direct web binding can only observe calls in the project's own test process."""
        from ..structure.readers.registry import ECMA, language_for
        return (self.anchor is not None and not hasattr(self, 'scenario')
                and language_for(self.anchor.file) in ECMA)

    @property
    def short(self):
        return self.target.replace(':', '.')


class Rule:
    def __init__(self, id, decides, source, fields, pred, *, equivalent=(), quote=None, anchor=()):
        line = pred.__code__.co_firstlineno
        if not isinstance(id, str) or not ID.match(id):
            raise IntentError(f"line {line}: rule id must be a word such as STANDING, got {id!r}")
        if not isinstance(decides, str) or not decides.strip():
            raise IntentError(f"line {line}: rule {id} needs decides= (the decision key it shares with other rules)")
        if not isinstance(source, str) or not source.strip():
            raise IntentError(f"line {line}: rule {id} needs source= ('owner R<n>: ...', 'doc PATH:LINE', "
                              "'assumed: ...' or 'lesson: ...')")
        if not isinstance(fields, dict) or not fields:
            raise IntentError(f"line {line}: rule {id} needs fields={{name: type}}")
        params = list(pred.__code__.co_varnames[:pred.__code__.co_argcount])
        if sorted(params) != sorted(fields):
            raise IntentError(f"line {line}: rule {id}: the predicate's parameters {params} must be the fields "
                              f"{sorted(fields)}")
        self.id, self.decides, self.source, self.fields, self.pred = id, decides, source, dict(fields), pred
        self.line = line
        self.quote = quote
        self.equivalent = equivalents(equivalent, line)
        self.file = pred.__code__.co_filename
        self.doc = (pred.__doc__ or "").strip()
        self._rows: list[Row] = []
        self.homes: list[_AnchorBinding] = []
        self.anchors = (anchor,) if isinstance(anchor, str) else tuple(anchor)
        if any(not isinstance(name, str) or not name.strip() for name in self.anchors):
            raise IntentError(f'line {line}: anchor= names code observation points')

    def rows(self, *rows) -> "Rule":
        for r in rows:
            if not isinstance(r, Row):
                raise IntentError(f"line {self.line}: {self.id}.rows() takes row(...) values, got {r!r}")
            r.rule = self
            self._rows.append(r)
        return self

    @property
    def all_rows(self) -> list[Row]:
        return list(self._rows)

    @property
    def live_rows(self) -> list[Row]:
        return [r for r in self._rows if r.retired is None]

    def eval(self, cell: dict):
        return self.pred(**{name: cell[name] for name in self.fields})

    def __call__(self, **fields):
        return self.pred(**fields)

    def __repr__(self):
        return f"<rule {self.id} decides {self.decides}>"


def rule(id, decides, source, fields, *legacy, equivalent=(), quote=None, anchor=(), **options):
    """Declare a rule on a partial predicate; the predicate's parameters are the fields."""
    if retired := retired_rule_arguments(4 + len(legacy), options):
        raise IntentError(removed(retired[0]))
    if options:
        raise TypeError(f'rule() got an unexpected keyword argument {next(iter(options))!r}')

    def wrap(pred):
        item = Rule(id, decides, source, fields, pred, equivalent=equivalent, quote=quote, anchor=anchor)
        return _declare(sys._getframe(1).f_globals, item)

    return wrap


def flow(identifier, *, source, nodes, edges, relations=(), transitions=_MISSING):
    """A small observation model: anchors, paths and relations of existing rules."""
    from .flow import Flow
    caller = sys._getframe(1)
    if transitions is not _MISSING:
        raise IntentError(f'line {caller.f_lineno}: ' + removed('flow(transitions=)'))
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        raise IntentError(f'line {caller.f_lineno}: flow id must be a word, got {identifier!r}')
    item = Flow(identifier, source, nodes, edges, relations)
    item.file, item.line = caller.f_code.co_filename, caller.f_lineno
    return _declare(caller.f_globals, item)


from .flow import Node, Read, Relation
