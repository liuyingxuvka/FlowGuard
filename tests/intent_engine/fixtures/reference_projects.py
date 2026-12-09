"""The small projects FlowGuard 7.0.0 was measured on once (U6b), so that later versions run the same commands on the
same bytes (U6a's count rows, U10a's 7.0 receipt). Test data, not product code.

`build(name, root)` writes project `name` at `root` as bytes (no newline translation on any platform), commits it
once with a fixed author, committer, date and message, so that its commit id is the same on every machine (the id is
in `reference_7_0.json`), and then writes its change into the working tree, uncommitted: the edit a task makes.
`add(name, root)` writes the project's `added` files, uncommitted: a file a task creates (`count_runs.STEPS` does it
before its last step). Every project holds `app/fees.py` and its test, opts into the pytest plugin by the file `init`
writes for that (`.flowguard/pytest-enabled`) and holds nothing else of `init`, whose text differs between versions.

- `plain`: no FlowGuard record at all. The change edits `late_fee`; `app/discount.py` is added.
- `rules`: two rules in `.flowguard/rules.toml`, one quoting a stored request (`R1`, its sidecar written as 7.0's
  `req add` writes one, with a fixed time), one quoting `policy.txt`; no intent rule, no document, no rule site.
  The change edits `late_fee`, which no rule names.
- `docs`: an `about` marker on `app/fees.py:late_fee` (`docs/fees.md`) and a reference document with no FlowGuard
  comment (`docs/orders.md`: a value list and a range). The change edits `late_fee`, so 7.0 names the marker's text
  as `impact`; nothing in the change concerns `docs/orders.md`.
- `known`: a `known.toml` entry whose site is a method (`app/orders.py:Order.accept`) of a class that writes its
  attributes, beside two other classes that write theirs (`app/models.py`): 7.0 resolves that site with every write
  of the map (`sources.site_resolver`; S6 asks for that class's writes only). The change edits `late_fee`, not
  `known.toml` or a class.
- `intent`: a rule quoting `policy.txt`, an intent rule bound to the `same ACCEPT` copies, the `about` marker, three
  ordinary tests and the sentinel test. The change edits the bodies of `preview_accept` and `late_fee` without
  changing what they return.
- `ts`: TypeScript files beside the Python ones; `web/src/notice.ts` imports `./helper`, which does not exist. The
  change edits `web/src/orders.ts`; the added `web/src/helper.ts` makes that import resolve (the files a map build
  links again when a file is added, S2)."""
import hashlib
import json
import os
import subprocess
from pathlib import Path

AUTHOR = {'GIT_AUTHOR_NAME': 'FlowGuard fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
          'GIT_AUTHOR_DATE': '2026-12-09T00:00:00+00:00', 'GIT_COMMITTER_NAME': 'FlowGuard fixture',
          'GIT_COMMITTER_EMAIL': 'fixture@example.invalid', 'GIT_COMMITTER_DATE': '2026-12-09T00:00:00+00:00'}
MESSAGE = 'Reference project'

PYPROJECT = '''[project]
name = "shop"
version = "0.1.0"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
'''
AUTHORITY = PYPROJECT.replace('\n[tool.pytest', '\n[tool.flowguard]\nauthority_docs = ["policy.txt"]\n\n[tool.pytest')
ENABLED = 'Created by FlowGuard init to enable optional pytest checks.\n'
IGNORED = '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n'
POLICY = 'At most three days.\nEach late day after the third costs 2.\n'
REQUEST = 'Orders are accepted for at most three days; a fourth day is refused.\n'
REQUEST_SIDECAR = json.dumps(dict(bytes=len(REQUEST.encode('utf-8')), id='R1', kind='request',
                                  received='2026-12-09T00:00:00+00:00',
                                  sha256=hashlib.sha256(REQUEST.encode('utf-8')).hexdigest()),
                             ensure_ascii=False, sort_keys=True) + '\n'
REQUEST_GUARD = '*.md -text\n*.json -text\n'
RULES = '''[rule.window]
text = "Orders are accepted for at most three days."
source = 'R1 "Orders are accepted for at most three days"'

[rule.late-fee]
text = "Each late day after the third costs 2."
source = 'doc policy.txt "Each late day after the third costs 2."'
'''
INTENT_RULES = '''[rule.window]
text = "Orders are accepted for at most three days."
source = 'doc policy.txt "At most three days."'
'''
KNOWN = '''[known.weekend]
sites = ["app/orders.py:Order.accept"]
why = "Orders older than three days are refused; nobody has said whether a weekend day counts."
act = "ask"
ask = "Does a weekend day count toward the three days?"
'''
FEES = '''def late_fee(days: int) -> int:
    return max(days - 3, 0) * 2
'''
FEES_CHANGED = '''def late_fee(days: int) -> int:
    late = max(days - 3, 0)
    return late * 2
'''
DISCOUNT = '''def discount(total: int) -> int:
    return total // 10
'''
PLAIN_ORDERS = '''def accept(days: int) -> bool:
    return days <= 3
'''
SAME_ORDERS = '''# flowguard: same ACCEPT ref(days: day) -> allowed: bool
def accept(days: int) -> bool:
    return days <= 3


# flowguard: same ACCEPT(days: day) -> allowed: bool
def preview_accept(days: int) -> bool:
    return days <= 3
'''
CLASS_ORDERS = '''class Order:
    def __init__(self, days: int) -> None:
        self.days = days
        self.status = "open"

    def accept(self) -> bool:
        self.status = "accepted" if self.days <= 3 else "refused"
        return self.status == "accepted"

    def cancel(self) -> None:
        self.status = "cancelled"
'''
MODELS = '''class Customer:
    def __init__(self, name: str) -> None:
        self.name = name
        self.active = True

    def close(self) -> None:
        self.active = False


class Invoice:
    def __init__(self, total: int) -> None:
        self.total = total
        self.paid = False

    def pay(self) -> None:
        self.paid = True
'''
FEES_DOC = '''# Fees

<!-- flowguard: about app/fees.py:late_fee -->
Each late day after the third costs 2.
'''
ORDERS_DOC = '''# Orders

An order's status is one of `open`, `accepted`, `refused` or `cancelled`.

An order may be accepted from day 0 to day 3.
'''
WINDOW = '''from flowguard.intent import rule, row


@rule("WINDOW", decides="acceptance window", fields={"days": int},
      source="rule.window", anchor="ACCEPT")
def WINDOW(days):
    return days <= 3


WINDOW.rows(row(days=4, expect=False, why="the fourth day was accepted by mistake"))
'''
TEST_FEES = '''from app.fees import late_fee


def test_late_fee():
    assert late_fee(2) == 0 and late_fee(5) == 4
'''
TEST_PLAIN_ORDERS = '''from app.orders import accept


def test_accept():
    assert accept(3) and not accept(4)
'''
TEST_SAME_ORDERS = '''from app.orders import accept, preview_accept


def test_accept():
    assert accept(3) and not accept(4)


def test_preview_accept():
    assert preview_accept(3) and not preview_accept(4)
'''
TEST_CLASS_ORDERS = '''from app.orders import Order


def test_accept():
    assert Order(3).accept() and not Order(4).accept()
'''
SENTINEL = '''"""Fail when declared FlowGuard intent was not collected."""


def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel

    sentinel(request.config)
'''
TS_FEES = '''export function lateFee(days: number): number {
  return Math.max(days - 3, 0) * 2;
}
'''
TS_ORDERS = '''import { lateFee } from './fees';

export function charge(days: number): number {
  return lateFee(days) + 1;
}
'''
TS_ORDERS_CHANGED = '''import { lateFee } from './fees';

export function charge(days: number): number {
  const fee = lateFee(days);
  return fee + 1;
}
'''
TS_REPORT = '''import { charge } from './orders';

export function report(days: number): string {
  return `charge ${charge(days)}`;
}
'''
TS_LABELS = '''export const LABELS = ['open', 'accepted', 'refused', 'cancelled'];

export function label(index: number): string {
  return LABELS[index] ?? 'unknown';
}
'''
TS_NOTICE = '''import { helper } from './helper';

export function notice(days: number): string {
  return helper(days);
}
'''
TS_HELPER = '''export function helper(days: number): string {
  return days > 3 ? 'late' : 'on time';
}
'''

_COMMON = {'pyproject.toml': PYPROJECT, '.gitignore': IGNORED, '.flowguard/pytest-enabled': ENABLED,
           'app/__init__.py': '', 'app/fees.py': FEES, 'tests/test_fees.py': TEST_FEES}
_PLAIN = {**_COMMON, 'app/orders.py': PLAIN_ORDERS, 'tests/test_orders.py': TEST_PLAIN_ORDERS}
_FEES_EDIT = {'app/fees.py': FEES_CHANGED}
_ADD_PYTHON = {'app/discount.py': DISCOUNT}
PROJECTS = {
    'plain': dict(files=_PLAIN, change=_FEES_EDIT, added=_ADD_PYTHON),
    'rules': dict(files={**_PLAIN, 'pyproject.toml': AUTHORITY, 'policy.txt': POLICY, '.flowguard/rules.toml': RULES,
                         '.flowguard/requests/.gitattributes': REQUEST_GUARD, '.flowguard/requests/R1.md': REQUEST,
                         '.flowguard/requests/R1.json': REQUEST_SIDECAR},
                  change=_FEES_EDIT, added=_ADD_PYTHON),
    'docs': dict(files={**_PLAIN, 'docs/fees.md': FEES_DOC, 'docs/orders.md': ORDERS_DOC},
                 change=_FEES_EDIT, added=_ADD_PYTHON),
    'known': dict(files={**_COMMON, 'app/orders.py': CLASS_ORDERS, 'app/models.py': MODELS,
                         'tests/test_orders.py': TEST_CLASS_ORDERS, '.flowguard/known.toml': KNOWN},
                  change=_FEES_EDIT, added=_ADD_PYTHON),
    'intent': dict(files={**_COMMON, 'pyproject.toml': AUTHORITY, 'policy.txt': POLICY,
                          '.flowguard/rules.toml': INTENT_RULES, 'app/orders.py': SAME_ORDERS,
                          'docs/fees.md': FEES_DOC, 'tests/intent/window.py': WINDOW,
                          'tests/test_flowguard_intent.py': SENTINEL, 'tests/test_orders.py': TEST_SAME_ORDERS},
                   change={'app/orders.py': SAME_ORDERS.replace(
                               'def preview_accept(days: int) -> bool:\n    return days <= 3',
                               'def preview_accept(days: int) -> bool:\n    return not days > 3'),
                           **_FEES_EDIT},
                   added=_ADD_PYTHON),
    'ts': dict(files={**_PLAIN, 'web/src/fees.ts': TS_FEES, 'web/src/orders.ts': TS_ORDERS,
                      'web/src/report.ts': TS_REPORT, 'web/src/labels.ts': TS_LABELS, 'web/src/notice.ts': TS_NOTICE},
               change={'web/src/orders.ts': TS_ORDERS_CHANGED}, added={'web/src/helper.ts': TS_HELPER}),
}


def git(root, *arguments, env=None):
    """Git's output in `root`; a failure raises `CalledProcessError` with Git's own text."""
    return subprocess.run(['git', '-c', 'core.autocrlf=false', '-c', 'commit.gpgsign=false',
                           '-c', 'init.defaultBranch=main', '-c', 'maintenance.auto=false', '-c', 'gc.auto=0',
                           '-C', str(root), *arguments], check=True, capture_output=True, env=env).stdout


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))


def build(name, root):
    """Write project `name` at `root` (a folder that does not exist yet), commit it, write its change; its commit id."""
    root = Path(root)
    root.mkdir(parents=True)
    project = PROJECTS[name]
    _write(root, project['files'])
    git(root, 'init', '-q')
    git(root, 'add', '-A')
    git(root, 'commit', '-q', '-m', MESSAGE, env={**os.environ, **AUTHOR})
    _write(root, project['change'])
    return git(root, 'rev-parse', 'HEAD').decode('ascii').strip()


def add(name, root):
    """Write the `added` files of project `name` into its working tree at `root`, uncommitted."""
    _write(Path(root), PROJECTS[name]['added'])
