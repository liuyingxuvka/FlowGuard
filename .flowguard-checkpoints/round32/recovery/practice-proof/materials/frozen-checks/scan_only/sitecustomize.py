"""Observer for two cold source scans only. Fail stop on an unexpected execution."""
import os

try:
    import sys
    from pathlib import Path
    if not __debug__ or not sys.flags.safe_path:
        os._exit(120)
    project = Path.cwd().resolve()
    receipt = Path(os.environ['SCAN_RECEIPT'])
    if receipt.parent.resolve() != project.parent:
        os._exit(120)
    def refuse():
        try:
            with receipt.open("a",encoding="utf-8") as out:
                out.write("blocked\n")
        finally:
            os._exit(121)

    def watch(event,args):
        if event=='subprocess.Popen':
            if os.fsdecode(args[0]) not in ('git','/usr/bin/git'):
                refuse()
        if event in {'os.system','os.fork','os.posix_spawn','os.exec','socket.connect','socket.bind'}:
            refuse()
        if event=='exec':
            path=args[0].co_filename
            if not path.startswith('<') and Path(path).resolve().is_relative_to(project):
                refuse()

    def deny_tests(frame,event,arg):
        if event=='call' and frame.f_code.co_name in ('main','console_main','pytest_cmdline_main','wrap_session'):
            if str(frame.f_globals.get('__name__','')).split('.')[0] in ('pytest','_pytest'):
                refuse()

    sys.setprofile(deny_tests)

    sys.addaudithook(watch)
    with receipt.open("x",encoding="utf-8") as out:
        out.write("active\n")
except BaseException:
    os._exit(120)

