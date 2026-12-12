from types import ModuleType
from pathlib import Path
from flowguard.intent.runtime import module_codes
import sys
src="""from functools import lru_cache

def plain(s):
    return int(s)

entries=[]
@lru_cache(maxsize=8)
def convert(s):
    entries.append(s)
    try:
        return int(s)
    except ValueError:
        return None
"""
target=ModuleType('synthetic')
filename=str(Path(__file__).with_name('synthetic.py'))
obj=compile(src,filename,'exec')
exec(obj,vars(target))
assert target.convert('x') is target.convert('x') is None
assert target.entries==['x']
assert target.convert.cache_info().hits==target.convert.cache_info().misses==1
wanted={(filename,'convert'),(filename,'plain')}
for label, value, exact in [('ordinary',target,False),('handler',target,True),('on-import',obj,True)]:
    got=module_codes(value,wanted,exact_types=exact)
    assert target.plain.__code__ in got
    print(sys.version.split()[0],label, 'plain', int(target.plain.__code__ in got),
          'memoized', int(target.convert.__wrapped__.__code__ in got),'executions',len(target.entries))
