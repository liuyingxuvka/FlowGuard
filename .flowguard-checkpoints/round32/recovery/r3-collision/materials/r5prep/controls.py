"""Exercise the scanner on in-memory, invented modules only."""
import review

review.public_files = lambda rev: iter({
    'flowguard/intent/cache.py': 'def read_last(cfg): return cfg\n',
    'flowguard/intent/runtime.py': 'def _resolve(x): return _resolve(x)\ndef _chain(x): return x\n',
    'flowguard/intent/plugin.py': 'from .runtime import _chain as cb\ncallbacks = [cb]\n',
    'flowguard/map/discover.py': 'def _resolve(x): return x\nx = _resolve(3)\n',
    'flowguard/intent/cli.py': 'def display(obj): return getattr(obj,"_binding")\n',
    'flowguard/map/requests.py': 'def request_state(root, rid): return rid\n',
    'flowguard/intent/sources.py': 'from flowguard.map.requests import request_state as lookup\nlookup(None, 0)\n',
    'tests/test_fake.py': 'from flowguard.intent.cache import read_last\nread_last(1)\n'
}.items())
# Add a definition for the string-only negative control.
fixture = dict(review.public_files(''))
fixture['flowguard/intent/runtime.py'] += 'def _binding(x): return x\n'
review.public_files = lambda rev: iter(fixture.items())
rows = review.scan(review.BASE)['symbols']
assert rows['_resolve']['inside'] and not rows['_resolve']['production']
assert rows['_chain']['production'] == {'flowguard/intent/plugin.py':[2]}
assert rows['_binding']['product_literal_tokens'] == {'flowguard/intent/cli.py':[1]}
assert rows['read_last']['test_uses']==1 and not rows['read_last']['production']
assert rows['request_state']['production'] == {'flowguard/intent/sources.py':[2]}
print('Synthetic scan OK: recursion, same-name peer, alias, callback table, literal lookup, test and production split.')
