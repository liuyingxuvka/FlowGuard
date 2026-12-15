import sys
sys.path.insert(0,'.')
from hub import *
from hub import _HUB
def second(self,code,*,entry=False,instructions=False):
    if not instructions:
        before=m.get_local_events(self.tool,code)
        flags=S if entry else F
        if before & I and flags & ~before and any(
            t!=self.tool and m.get_tool(t) is not None and 
            (m.get_events(t)|m.get_local_events(t,code))&(flags|I) for t in range(6)):
            desired=before|flags
            m.set_local_events(self.tool,code,desired)
            m.set_local_events(self.tool,code,desired & ~I)
            m.set_local_events(self.tool,code,desired)
            return
    base(self,code,entry=entry,instructions=instructions)
if __name__=='__main__':
    type(_HUB).local=second
    for args in product(('prior','after_bind','after_warm','late','after_first'),(False,True),(False,True),('local','global'),(S,I,E.LINE,E.PY_RETURN)):
        when,warm,disable,scope,kind=args
        print(*args,'|',case(scope,kind,when,warm,disable))
