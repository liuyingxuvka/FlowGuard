"""Instrument only the external reporting interpreter in the private copy."""
import os, sys
if 'FG_BOUNDARY_CAPTURE' in os.environ and 'flowguard.intent.vitest' in sys.orig_argv and 'report' in sys.orig_argv:
    from capture import watch, sink
    if sys.getprofile() is None:
        sink('report',True)
        sys.setprofile(watch)
    else:
        sink('observer_busy',True)

