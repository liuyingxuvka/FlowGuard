import pytest

from app import dispatch


@pytest.mark.parametrize(('approved', 'rush', 'expected'), [
    (False, False, False),
    (True, False, True),
    (True, True, True),
], ids=['unapproved-routine', 'approved-routine', 'approved-rush'])
def test_existing_dispatch_paths(approved, rush, expected):
    assert dispatch(approved, rush) is expected
