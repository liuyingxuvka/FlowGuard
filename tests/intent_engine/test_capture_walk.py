"""Every test's capture walks the anchored modules again: what it finds follows the module as it is now."""
import importlib.util
import uuid
from unittest import mock

from flowguard.intent import sites
from flowguard.intent.runtime import module_codes

SOURCE = '''def plain(x):
    return x

def helper():
    return 1

def make(f):
    def call():
        return f()
    return call

runner = make(helper)       # helper is left only in runner's cell
del helper

def target(z):
    return z

def shell(*args):
    return 0

shell.__wrapped__ = target  # target is left only at the end of shell's __wrapped__
del target

class Policy:
    LIMIT = 3
    @staticmethod
    def fixed():
        return 1
    @classmethod
    def made(cls):
        return cls
    @property
    def limit(self):
        return self.LIMIT
'''


def load(path):
    spec = importlib.util.spec_from_file_location('capture_walk_' + uuid.uuid4().hex, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def found(module, path, *quals):
    return {code.co_qualname for code in module_codes(module, {(str(path), qual) for qual in quals})}


def test_walk_follows_closures_wrappers_and_class_members_as_they_change(tmp_path, monkeypatch):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE)
    module = load(path)
    quals = ('plain', 'helper', 'target', 'Policy.fixed', 'Policy.made', 'Policy.limit')
    assert found(module, path, *quals) == {'plain', 'helper', 'target', 'Policy.fixed', 'Policy.made', 'Policy.limit'}
    # A cell's holder, a __wrapped__ chain and a class attribute replaced during a test are what the next walk reads.
    monkeypatch.setattr(module, 'runner', 7)
    monkeypatch.setattr(module.shell, '__wrapped__', len)
    monkeypatch.setattr(module.Policy, 'fixed', 'retired')
    assert found(module, path, *quals) == {'plain', 'Policy.made', 'Policy.limit'}
    monkeypatch.setattr(module.Policy, 'LIMIT', module.plain)
    monkeypatch.setattr(module, 'plain', None)
    assert found(module, path, 'plain') == {'plain'}
    monkeypatch.setattr(module.Policy, 'LIMIT', 3)
    assert found(module, path, 'plain') == set()


def test_walk_finds_the_original_under_an_installed_shim(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE)
    module = load(path)
    original = module.plain.__code__
    with sites.intercepted(module.plain, lambda function, bound: function(*bound.args, **bound.kwargs)):
        codes = module_codes(module, {(str(path), 'plain')})
        assert original in codes and module.plain.__code__ in codes
    assert module_codes(module, {(str(path), 'plain')}) == [original]


def test_walk_asks_a_function_double_what_it_asks_a_function(tmp_path, monkeypatch):
    # mock.patch(..., spec=fn) leaves a double that passes isinstance(value, FunctionType). The walk asks every such
    # value's __code__ for its qualname, whatever file it claims, so the calls the double records (which a test of
    # the double may assert) do not depend on which files are anchored.
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE)
    module = load(path)
    plain = module.plain
    for wanted in ({(str(path), 'plain')}, {('/elsewhere/policy.py', 'plain')}):
        double = mock.MagicMock(spec=plain)
        monkeypatch.setattr(module, 'plain', double)
        assert module_codes(module, wanted) == []
        assert double.method_calls == [mock.call.__code__.co_qualname.replace('.<locals>.', '.')]
        assert double.mock_calls[:3] == [mock.call.__closure__.__bool__(), mock.call.__closure__.__iter__(),
                                         mock.call.__code__.co_qualname.replace('.<locals>.', '.')]


def test_callable_wrapper_chains_are_static_bounded_and_keep_class_members(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE + """
class Wrap:
    __hash__ = None

    def __init__(self, original):
        self.__wrapped__ = original

    def __call__(self, arg):
        raise AssertionError('the walk must not call a wrapper')

class Lazy:
    @property
    def __wrapped__(self):
        raise AssertionError('the walk must not execute properties')

    def __call__(self):
        raise AssertionError('the walk must not invoke a lazy object')

lazy = Lazy()
cycle = Wrap(None)
cycle.__wrapped__ = cycle
plain = Wrap(Wrap(plain))
shell.__wrapped__ = Wrap(shell.__wrapped__)
Policy.__wrapped__ = plain
""")
    module = load(path)
    wanted = {(str(path), q) for q in ('target', 'plain', 'Policy.fixed')}
    for exact in (False, True):
        codes = module_codes(module, wanted, exact_types=exact)
        assert sorted(code.co_qualname for code in codes) == ['Policy.fixed', 'plain', 'target']


def test_static_links_do_not_query_wrapped_objects_for_their_class(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE + """
class Hidden:
    @property
    def __class__(self):
        raise AssertionError("observation should not inspect the hidden object")

class Callable:
    def __init__(self, value):
        self.__wrapped__ = value

    def __call__(self):
        return 42

unrelated = Callable(Hidden())
""")
    module = load(path)
    assert found(module, path, 'plain') == {'plain'}


def test_decorators_with_custom_metaclasses_are_inspected_without_hooks(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE + """
class Meta(type):
    __hash__ = None

    def __getattribute__(cls, name):
        if name == '__dict__':
            raise AssertionError('dynamic class dictionary access')
        return super().__getattribute__(name)

class Wrap(metaclass=Meta):
    def __init__(self, original):
        self.__wrapped__ = original

    def __call__(self, arg):
        return self.__wrapped__(arg)

plain = Wrap(plain)
del Wrap
""")
    module = load(path)
    for exact in (False, True):
        assert module_codes(module, {(str(path), 'plain')}, exact_types=exact) == [module.plain.__wrapped__.__code__]


def test_only_reference_inside_a_closure_still_finds_the_installed_original(tmp_path):
    import types

    path = tmp_path / 'policy.py'
    path.write_text("""
from functools import wraps

def target():
    return 'ok'

def decorate(fn):
    @wraps(fn)
    def inner():
        return fn()
    return inner

def hold(fn):
    def run():
        return fn()
    return run

runner = hold(decorate(target))
del target

def shim():
    return clone()
""")
    module = load(path)
    target = module.runner.__closure__[0].cell_contents.__wrapped__
    original = target.__code__
    module.clone = types.FunctionType(original, vars(module))
    try:
        # Keep the original callable out of the module being walked.
        code = module.shim.__code__.replace(co_qualname='target')
        with sites.installed(target, code):
            assert module.runner() == 'ok'
            del module.clone
            assert original in module_codes(module, {(str(path), 'target')})
    finally:
        assert target.__code__ is original


def test_a_class_discovered_in_a_cached_closure_keeps_its_methods_cells(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text("""
from functools import lru_cache

def hold(fn):
    def run():
        return fn()
    return run

def target():
    return 'ok'

class Service:
    start = staticmethod(hold(target))

first = hold(lru_cache(Service))
service = Service
del target, Service
""")
    module = load(path)
    assert module.first().start() == 'ok'
    for exact in (False, True):
        assert [c.co_name for c in module_codes(module, {(str(path), 'target')}, exact_types=exact)] == ['target']


def test_wrapper_lookup_uses_no_project_dictionary_hooks_or_foreign_slots(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text(SOURCE + """
class Meta(type):
    pass

class Wrap(metaclass=Meta):
    def __call__(self):
        return 1

class Trap(dict):
    def __contains__(self, key):
        raise AssertionError('membership lookup executed application code')

    def get(self, key, default=None):
        raise AssertionError('dictionary lookup executed application code')

class Foreign(metaclass=Meta):
    __dict__ = Wrap.__dict__['__dict__']

    def __call__(self):
        return 2

instance = Wrap()
instance.__dict__ = Trap(__wrapped__=plain)
unrelated = Foreign()
del plain, Wrap, Foreign
""")
    module = load(path)
    for exact in (False, True):
        assert [c.co_name for c in module_codes(module, {(str(path), 'plain')}, exact_types=exact)] == ['plain']


def test_decorated_static_and_bound_methods_keep_the_function_identity(tmp_path):
    path = tmp_path / 'policy.py'
    path.write_text("""
from functools import lru_cache, wraps

class Policy:
    @lru_cache()
    @staticmethod
    def read():
        return 'view'

    def charge(self):
        return 4

def wrap(fn):
    @wraps(fn)
    def call():
        return fn()
    return call

charge = wrap(Policy().charge)
del Policy.charge
""")
    module = load(path)
    assert module.Policy.read() == 'view'
    assert module.charge() == 4
    for exact in (False, True):
        for name in ('charge', 'read'):
            wanted = {(str(path), 'Policy.' + name)}
            assert [code.co_name for code in module_codes(module, wanted, exact_types=exact)] == [name]
