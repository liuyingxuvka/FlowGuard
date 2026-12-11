import pytest

from app import dispatch


@pytest.mark.parametrize(('approved', 'rush', 'expected'), [
    (False, False, False),
    (False, True, False),
    (True, False, True),
    (True, True, True),
], ids=['unapproved-routine', 'unapproved-rush', 'approved-routine', 'approved-rush'])
def test_every_dispatch_input_has_the_required_result(approved, rush, expected):
    assert dispatch(approved, rush) is expected
