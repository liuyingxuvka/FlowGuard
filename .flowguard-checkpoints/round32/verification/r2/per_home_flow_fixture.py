"""Write a synthetic explicit-Flow reachability fixture without executing it."""
import argparse
from pathlib import Path


PROJECT = '''[tool.flowguard]
authority_docs = ["SPEC.txt"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
'''
SPEC = '''The lower gate approves the cases it decides.
Checkout requires approval and stock.
'''
APP = '''# flowguard: same LOWER_HOME(flag: bool, detail: bool) -> approved: bool
def permit(flag: bool, detail: bool) -> bool:
    return True


# flowguard: same UPPER_HOME(flag: bool, detail: bool, stock: bool) -> accepted: bool
def checkout(flag: bool, detail: bool, stock: bool) -> bool:
    return permit(flag, detail) and stock


# flowguard: same DIRECT_HOME(approved: bool, stock: bool) -> accepted: bool
def direct_checkout(approved: bool, stock: bool) -> bool:
    return approved and stock
'''
NATIVE = '''import pytest

from fixture_app import checkout, direct_checkout, permit


@pytest.fixture
def flag():
    return True


@pytest.fixture
def detail():
    return False


@pytest.fixture
def stock():
    return True


# flowguard: event CASE(flag: bool, detail: bool, stock: bool) calibrated_by=tests/test_native.py::test_native
def test_native(flag: bool, detail: bool, stock: bool):
    assert type(permit(flag, detail)) is bool
    assert type(checkout(flag, detail, stock)) is bool


def test_direct():
    assert direct_checkout(False, True) is False
'''
POLICY = '''from flowguard.intent import Node, Read, Relation, flow, row, rule


@rule('LOWER', decides='lower gate', fields={'flag': bool, 'detail': bool},
      anchor='LOWER_HOME', source='doc SPEC.txt "The lower gate approves the cases it decides."')
def LOWER(flag, detail):
    return LOWER_PREDICATE


LOWER.rows(row(flag=True, detail=False, expect=True, why='approved first case'))


@rule('UPPER', decides='checkout', fields={'approved': bool, 'stock': bool},
      anchor='DIRECT_HOME', source='doc SPEC.txt "Checkout requires approval and stock."')
def UPPER(approved, stock):
    return approved and stock


UPPER.rows(UPPER_ROW)

flow('CHECKOUT_PATH', source='doc SPEC.txt "Checkout requires approval and stock."',
     nodes=[Node('case', 'CASE'),
            Node('lower', 'LOWER_HOME', phase='return', model='LOWER', caller='case'),
            Node('checkout', 'UPPER_HOME', phase='return', caller='case', end=True)],
     edges=[('case', 'lower'), ('lower', 'checkout')],
     relations=[Relation('LOWER', {'flag': Read('case', 'arg.flag'), 'detail': Read('case', 'arg.detail')},
                         Read('lower'), on='lower'),
                Relation('UPPER', {'approved': Read('lower'), 'stock': Read('case', 'arg.stock')},
                         Read('checkout'), on='checkout')])
'''
SENTINEL = '''def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel
    sentinel(request.config)
'''


def prepare(root: Path, variant: str):
    root.mkdir()
    (root / 'tests/intent').mkdir(parents=True)
    predicate = 'True if flag else None' if variant == 'partial' else 'True'
    row_input = 'False' if variant == 'literal' else 'True'
    row = f"row(approved={row_input}, stock=True, expect={row_input}, why='explicit checkout regression')"
    policy = POLICY.replace('LOWER_PREDICATE', predicate).replace('UPPER_ROW', row)
    for name, text in (('pyproject.toml', PROJECT), ('SPEC.txt', SPEC), ('fixture_app.py', APP),
                       ('tests/test_native.py', NATIVE), ('tests/intent/policy.py', policy),
                       ('tests/test_flowguard_intent.py', SENTINEL)):
        (root / name).write_text(text, encoding='utf-8')


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('root', type=Path)
    args.add_argument('variant', choices=('complete', 'partial', 'literal'))
    selected = args.parse_args()
    prepare(selected.root, selected.variant)


if __name__ == '__main__':
    main()
