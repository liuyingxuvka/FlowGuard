import sys
import pytest
from capture import watch, sink

@pytest.hookimpl(wrapper=True,tryfirst=True)
def pytest_sessionfinish(session,exitstatus):
    assert sys.getprofile() is None
    sink('started', True)
    sys.setprofile(watch)
    try:
        return (yield)
    finally:
        assert sys.getprofile() is watch
        sys.setprofile(None)
        sink('finished', True)

