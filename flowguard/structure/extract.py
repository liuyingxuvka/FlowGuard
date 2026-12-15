"""What one Python file says on its own (C-1): nodes, fingerprints, shapes, raw decision sites, keys.

Reading goes through the 1.x readers: `read_source` (BOM, PEP 263 cookie, CRLF), `parse_python`
(imports, symbols, lazy exports) and `discover.file_facts` (calls, effects, routes, constructor
bindings). fgmap's per-function analysis (comparisons, flags, deciders) is kept as raw data so the
store can fold constants again when an imported module changes, without reparsing this file.
"""
from __future__ import annotations

import ast
import hashlib
import re
from contextlib import contextmanager
from pathlib import Path

from flowguard.map.common import read_source
from flowguard.map.discovery_syntax import _FileVisitor, _name as _call_spelling
from flowguard.map.inventory import parse_python, syntax_tree
from . import analysis as fgs
from .readers.registry import OptionalReaderUnavailable, extract_source as extract
from .roots import syspath_entries
from .query import exit_may_suppress, handler_outcome, numeric_atoms

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
SHAPE_K = 64                                   # bottom-k sketch of fgmap's AST 3-gram shape
CONFIG_RE = re.compile(r"(conf|config|cfg|setting|option|opts|ini|toml|yaml|policy|params|prefs)", re.I)
VERSION_RE = re.compile(r"^v?\d+\.\d+(\.\d+){0,2}((a|b|rc|\.dev|\.post)\d*)?$")
ENV_CALLS = {"os.getenv", "getenv", "os.environ.get", "environ.get", "os.environ.setdefault", "os.environ.pop"}
FACT_KEYS = ("class", "calls", "local_imports", "effects", "raises", "line", "end_line", "params", "annotations", "ctor_calls")


def strip_doc(body: list) -> list:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def own_nodes(stmts: list) -> list:
    """Every AST node of these statements in depth-first order, without the bodies of nested defs."""
    out, stack = [], list(reversed(stmts))
    AST = ast.AST
    while stack:
        node = stack.pop()
        out.append(node)
        if isinstance(node, DEFS):
            continue
        for name in reversed(node._fields):
            value = getattr(node, name, None)
            if isinstance(value, list):
                stack.extend(x for x in reversed(value) if isinstance(x, AST))
            elif isinstance(value, AST):
                stack.append(value)
    return out


def _raiser_shadows(body):
    """Bindings that can hide or replace a module helper; include pattern names and exception aliases."""
    out = module_bindings(ast.Module(body=body, type_ignores=[]), 'global :=')
    for node in own_nodes(body):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            out.add(node.id)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            out.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            out.add(node.rest)
    return out


def fingerprint(node, name: str, *, dumped_body=None) -> str:
    """AST hash without the node's own name, its docstring and positions (a recursive call to its
    own name reads as `<self>`, so a rename keeps the fingerprint)."""
    if isinstance(node, ast.ClassDef):
        body = strip_doc(node.body)
        parts = [ast.dump(x) for x in (*node.bases, *node.keywords, *node.decorator_list)]
        parts += [ast.dump(s) for s in body if not isinstance(s, DEFS)]
        parts += sorted(f"def {s.name}" for s in body if isinstance(s, DEFS))
    else:
        parts = [type(node).__name__, ast.dump(node.args), ast.dump(node.returns) if node.returns else ""]
        parts += [ast.dump(x) for x in node.decorator_list]
        parts.extend(dumped_body if dumped_body is not None else (ast.dump(s) for s in strip_doc(node.body)))
    return _fingerprint(parts, name)


def _fingerprint(parts, name):
    text = "\n".join(parts).replace(f"Name(id={name!r}", "Name(id='<self>'")
    return hashlib.sha256(text.encode()).hexdigest()[:20]


NAME_READERS = frozenset({"locals", "vars", "eval", "exec", "dir"})     # they see a function's locals by spelling


def local_names_print(source: str, qual: str, path: str) -> str | None:
    """The `fingerprint` of the module function or method `qual` of `source` (the text of `path`) with each of its
    own local names numbered by its first use instead of spelled: two versions with the same print differ only in what
    they call their locals. A local is a name that a function scope inside it binds (a variable, a nested function's
    or lambda's parameter, a comprehension variable). Its own parameters (a caller may pass them by name), the names a
    nested def, class or import binds, a class body's names (attributes) and every name some scope inside reads from
    outside keep their spelling, as do its decorators, defaults and annotations, which run outside it. None when
    `source` has no such function or the function reads names it cannot see by spelling (`locals()`, `eval`)."""
    import symtable

    def functions(body, prefix=""):
        for item in body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield prefix + item.name, item
            elif isinstance(item, ast.ClassDef):
                yield from functions(item.body, prefix + item.name + ".")

    node = dict(functions(ast.parse(source).body)).get(qual)
    if node is None:
        return None
    stack, table = [symtable.symtable(source, path, "exec")], None
    while stack and table is None:
        scope = stack.pop()
        if scope.get_type() == "function" and (scope.get_name(), scope.get_lineno()) == (node.name, node.lineno):
            table = scope
        stack.extend(scope.get_children())
    kept, local, stack = set(table.get_parameters()), set(), [table]
    while stack:
        scope = stack.pop()
        stack.extend(scope.get_children())
        for symbol in scope.get_symbols():
            name = symbol.get_name()
            if (scope.get_type() != "function" or symbol.is_global() or symbol.is_namespace() or symbol.is_imported()
                    or (scope is table and (symbol.is_free() or symbol.is_nonlocal()))):
                kept.add(name)
            elif symbol.is_local():
                local.add(name)
    if kept & NAME_READERS:
        return None
    numbers = {}

    def number(name):
        return numbers.setdefault(name, f"\0{len(numbers)}") if name in local and name not in kept else name

    for statement in node.body:
        for item in ast.walk(statement):
            if isinstance(item, ast.Name):
                item.id = number(item.id)
            elif isinstance(item, ast.arg):
                item.arg = number(item.arg)
            elif isinstance(item, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and item.name:
                item.name = number(item.name)
            elif isinstance(item, ast.MatchMapping) and item.rest:
                item.rest = number(item.rest)
            elif isinstance(item, ast.Nonlocal):
                item.names = [number(name) for name in item.names]
    return fingerprint(node, node.name)


def shape(nodes: list) -> list[int]:
    return fgs.shape_of(nodes)[:SHAPE_K]       # fgmap's sorted 3-gram hashes, cut to the smallest 64


BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
MUTATORS = {"append", "add", "extend", "update", "setdefault", "insert", "appendleft"}


def _leads(stmts: list, returned: frozenset = frozenset()) -> str:
    """`raise` or `return` when a branch leaves the function, also from a nested block; `return` when it
    sets a name whose value is returned later (`status = "blocked"`, `reasons.append(...)`)."""
    sets = ""
    if (kind := fgs.exit_kind(stmts)):
        return kind
    for s in stmts:
        if isinstance(s, BLOCKS):
            inner = [*getattr(s, "body", []), *getattr(s, "orelse", []), *getattr(s, "finalbody", []),
                     *[x for h in getattr(s, "handlers", []) for x in h.body]]
            if (found := _leads(inner, returned)):
                return found
        elif returned and _target_names(s) & returned:
            sets = "return"
    return sets


def _target_names(s) -> set:
    """Names a statement stores into: `x = ...`, `x += ...`, `x[k] = ...`, `x.append(...)`."""
    if isinstance(s, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = s.targets if isinstance(s, ast.Assign) else [s.target]
        out = set()
        for t in targets:
            while isinstance(t, (ast.Subscript, ast.Attribute)):
                t = t.value
            out |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
        return out
    if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and isinstance(s.value.func, ast.Attribute) \
            and s.value.func.attr in MUTATORS and isinstance(s.value.func.value, ast.Name):
        return {s.value.func.value.id}
    return set()


def returned_names(nodes: list) -> frozenset:
    """Names whose value reaches a return: named in a return, or stored into such a name (two steps)."""
    out = {x.id for n in nodes if isinstance(n, ast.Return) and n.value is not None
           for x in ast.walk(n.value) if isinstance(x, ast.Name)}
    stores = [n for n in nodes if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr))]
    for _ in range(2):
        more = set()
        for n in stores:
            if _target_names(n) & out:
                value = n.value if not isinstance(n, ast.Expr) else n.value
                more |= {x.id for x in ast.walk(value) if isinstance(x, ast.Name)} if value is not None else set()
        if more <= out:
            break
        out |= more
    return frozenset(out)


SITE_CHARS, CONST_CHARS = 1000, 2000   # longer sides or constant values are left out, never cut


def _src(node, cap: int = 200) -> str:
    text = ast.unparse(node)
    return text if len(text) <= cap else ""


def _atoms(test, lead: str, line: int, neg: bool = False) -> list[dict]:
    if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id in ("any", "all") \
            and len(test.args) == 1 and isinstance(test.args[0], (ast.GeneratorExp, ast.ListComp, ast.SetComp)) \
            and isinstance(test.args[0].elt, (ast.Compare, ast.BoolOp, ast.UnaryOp)):
        return _atoms(test.args[0].elt, lead, line, neg)        # any(size > LIMIT for size in sizes)
    if isinstance(test, ast.BoolOp):
        return [a for v in test.values for a in _atoms(v, lead, line, neg)]
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _atoms(test.operand, lead, line, not neg)
    if isinstance(test, ast.Compare):
        out, left = [], test.left
        for op, right in zip(test.ops, test.comparators):
            if (ls := _src(left, SITE_CHARS)) and (rs := _src(right, SITE_CHARS)):
                out.append({"line": line, "left": ls, "op": type(op).__name__, "right": rs, "neg": neg, "lead": lead})
            left = right
        return out
    if (text := _src(test)) and not isinstance(test, ast.Constant):
        return [{"line": line, "left": text, "op": "truth", "right": "", "neg": neg, "lead": lead}]
    return []


def decision_sites(nodes: list) -> list[dict]:
    """Comparisons, truth tests, membership tests and match arms that lead to a return or raise, also
    through a nested block or a name the function returns later (`if size > LIMIT: status = "ask"`,
    `too_big = size > LIMIT`)."""
    out = []
    returned = returned_names(nodes)
    for n in nodes:
        if isinstance(n, (ast.If, ast.While)) and (lead := _leads(n.body, returned) or _leads(n.orelse, returned)):
            out += _atoms(n.test, lead, n.lineno)
        elif isinstance(n, ast.Assign) and returned and _target_names(n) & returned:
            v = n.value
            out += _returned_atoms(v)
        elif isinstance(n, ast.Assert):
            out += _atoms(n.test, "raise", n.lineno)
        elif isinstance(n, ast.Return) and n.value is not None:
            v = n.value
            out += _returned_atoms(v)
        elif isinstance(n, ast.Match) and (subject := _src(n.subject)):
            for case in n.cases:
                if not (lead := _leads(case.body)):
                    continue
                pat = case.pattern
                values = pat.patterns if isinstance(pat, ast.MatchOr) else [pat]
                lits = [_src(p.value) if isinstance(p, ast.MatchValue) else repr(p.value) if isinstance(p, ast.MatchSingleton)
                        else None for p in values]
                if lits and all(lits):
                    right = lits[0] if len(lits) == 1 else "(" + ", ".join(lits) + ")"
                    out.append({"line": case.pattern.lineno, "left": subject, "op": "Eq" if len(lits) == 1 else "In",
                                "right": right, "neg": False, "lead": lead, "match": True})
                elif isinstance(pat, ast.MatchClass):
                    out.append({"line": pat.lineno, "left": subject, "op": "isinstance", "right": _src(pat.cls),
                                "neg": False, "lead": lead, "match": True})
                if case.guard is not None:
                    out += _atoms(case.guard, lead, case.guard.lineno)
    return out + _fed_tests(nodes, out, returned)


def _returned_atoms(value):
    """A comparison returned inside a dict, list or call is still a decision."""
    if isinstance(value, (ast.Compare, ast.BoolOp)) or isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not):
        return _atoms(value, 'return', value.lineno)
    if isinstance(value, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return []
    return [site for child in ast.iter_child_nodes(value) for site in _returned_atoms(child)]


def _fed_tests(nodes: list, sites: list, returned: frozenset) -> list[dict]:
    """A comparison assigned to a local that a decision site then tests is a decision site with that site's
    lead: `needs_confirmation = size > LIMIT` before `if needs_confirmation and not ok: raise ...`."""
    lead_of: dict[str, str] = {}
    for s in sites:
        for name in re.findall(r"[A-Za-z_]\w*", s["left"] + " " + s["right"]):
            lead_of.setdefault(name, s["lead"])
    out = []
    for n in nodes:
        if not isinstance(n, ast.Assign) or (returned and _target_names(n) & returned):
            continue                               # an assignment to a returned name is a site already
        hit = [lead_of[t] for t in sorted(_target_names(n)) if t in lead_of]
        v = n.value
        if hit and (isinstance(v, (ast.Compare, ast.BoolOp)) or isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.Not)):
            out += _atoms(v, hit[0], n.lineno)
    return out


def keys_of(nodes: list) -> list[tuple[str, str, int]]:
    """Environment variables, config keys and version literals read in these nodes: [(kind, value, line)]."""
    out, compared = [], set()
    for n in nodes:
        if isinstance(n, ast.Compare):
            for side in (n.left, *n.comparators):
                compared.add(id(side))
                if isinstance(side, (ast.Tuple, ast.List, ast.Set)):
                    compared.update(id(x) for x in side.elts)
        elif isinstance(n, ast.Call):
            name = fgs.dotted(n.func) or ""
            first = n.args[0] if n.args else None
            literal = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None
            if name in ENV_CALLS and literal:
                out.append(("env", literal, n.lineno))
            elif isinstance(n.func, ast.Attribute) and n.func.attr in ("get", "getint", "getfloat", "getboolean") \
                    and literal and CONFIG_RE.search(fgs.dotted(n.func.value) or ""):
                second = n.args[1] if len(n.args) > 1 else None
                if n.func.attr != "get" and isinstance(second, ast.Constant) and isinstance(second.value, str):
                    literal = f"{literal}.{second.value}"
                out.append(("config", literal, n.lineno))
            for kw in n.keywords:
                if kw.arg and "version" in kw.arg.lower() and isinstance(kw.value, ast.Constant) \
                        and isinstance(kw.value.value, str) and VERSION_RE.match(kw.value.value):
                    out.append(("version", kw.value.value, n.lineno))
        elif isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            owner = fgs.dotted(n.value) or ""
            if owner in ("os.environ", "environ"):
                out.append(("env", n.slice.value, n.lineno))
            elif CONFIG_RE.search(owner):
                out.append(("config", n.slice.value, n.lineno))
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str) \
                and VERSION_RE.match(n.value.value) \
                and any("version" in (fgs.dotted(t) or "").lower() for t in n.targets):
            out.append(("version", n.value.value, n.lineno))
    for n in nodes:
        if id(n) in compared and isinstance(n, ast.Constant) and isinstance(n.value, str) and VERSION_RE.match(n.value):
            out.append(("version", n.value, n.lineno))
    return out


ENV_RECV = re.compile(r"(^|[._])(environ|environment|env)$", re.I)
ENV_FUNCS = {"os.getenv", "getenv", "os.environ.get", "environ.get"}
ENV_VERBS = {"getenv", "setenv", "putenv", "unsetenv", "delenv"}
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")


def env_reads(nodes: list, params: tuple = ()) -> tuple[list[str], list[str], list[str], set]:
    """(key expressions of environment reads, variable-name literals, parameters the key comes from) in one
    function's own nodes. A read is getenv, or get/pop/setdefault/[] on os.environ or on a mapping named
    like an environment (`self._environment`). A key that is a local or a loop variable also brings the
    expressions it was assigned from, so a key taken from a table of names reaches that table. A key that
    comes from a parameter makes the function a getenv wrapper: its callers' literal arguments are the
    variable names (the store links them). The fourth item is the set of locals that hold a variable's name
    or value (for env_linked)."""
    keys, sources, via = [], {}, set()
    if not any(isinstance(n, ast.Attribute) and (ENV_RECV.search(n.attr) or n.attr in ENV_VERBS)
               or isinstance(n, ast.Name) and (ENV_RECV.search(n.id) or n.id in ENV_VERBS)
               or isinstance(n, ast.keyword) and n.arg and ENV_RECV.search(n.arg) for n in nodes):
        return [], [], [], set()
    for n in nodes:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                for x in ast.walk(t):
                    if isinstance(x, ast.Name):
                        sources.setdefault(x.id, []).append(n.value)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            for x in ast.walk(n.target):
                if isinstance(x, ast.Name):
                    sources.setdefault(x.id, []).append(n.iter)
    found, reads = [], []
    for n in nodes:
        if isinstance(n, ast.Call):
            name = fgs.dotted(n.func) or ""
            recv = fgs.dotted(n.func.value) if isinstance(n.func, ast.Attribute) else ""
            if n.args and (name in ENV_FUNCS or isinstance(n.func, ast.Attribute) and n.func.attr in
                           ("get", "pop", "setdefault") and ENV_RECV.search(recv or "")):
                found.append(n.args[0])
                reads.append(n)
        elif isinstance(n, ast.Subscript) and ENV_RECV.search(fgs.dotted(n.value) or ""):
            found.append(n.slice)
            reads.append(n)
        elif isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], (ast.In, ast.NotIn)) \
                and ENV_RECV.search(fgs.dotted(n.comparators[0]) or ""):     # "KWP_KEY" in os.environ
            found.append(n.left)
            reads.append(n)
    held = {x.id for k in found for x in ast.walk(k) if isinstance(x, ast.Name)}   # names and values of variables
    read_ids = {id(x) for r in reads for x in ast.walk(r)}
    for _ in range(3):
        for name, values in sources.items():
            if any(id(x) in read_ids or isinstance(x, ast.Name) and x.id in held
                   for v in values for x in ast.walk(v)):
                held.add(name)
    for key in found:
        stack, seen = [key], 0
        while stack and seen < 8:
            node, seen = stack.pop(), seen + 1
            if (text := _src(node)):
                keys.append(text)
            names_here = [x.id for x in ast.walk(node) if isinstance(x, ast.Name)]
            via |= {n for n in names_here if n in params and n not in sources}
            stack += [v for n in names_here for v in sources.get(n, [])]
    if found:
        names = sorted({n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)
                        and ENV_NAME.match(n.value)})
    else:                                    # no read: the names an environment is built with
        names = sorted(_placed_env_names(nodes))
    return sorted(set(keys))[:20], names[:20], sorted(via), held


def _envish(node) -> bool:
    return bool(ENV_RECV.search(fgs.dotted(node) or "")) if node is not None else False


def _placed_env_names(nodes: list) -> set[str]:
    """Variable-name literals where an environment is written or built: `env["KWP_KEY"] = ...`,
    `child_env = {"KWP_KEY": ...}`, `run(..., env={"KWP_KEY": ...})`, `env.update({...})`, `setenv("KWP_KEY")`,
    `{**os.environ, "KWP_KEY": ...}`."""
    def keys(d):
        return {k.value for k in d.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
                and ENV_NAME.match(k.value)} if isinstance(d, ast.Dict) else set()
    out = set()
    for n in nodes:
        if isinstance(n, ast.Subscript) and _envish(n.value) and isinstance(n.slice, ast.Constant) \
                and isinstance(n.slice.value, str) and ENV_NAME.match(n.slice.value):
            out.add(n.slice.value)
        elif isinstance(n, ast.Assign) and any(_envish(t) for t in n.targets):
            out |= keys(n.value)
        elif isinstance(n, ast.Dict) and any(k is None and _envish(v) for k, v in zip(n.keys, n.values)):
            out |= keys(n)
        elif isinstance(n, ast.Call):
            out |= {x for k in n.keywords if k.arg and ENV_RECV.search(k.arg) for x in keys(k.value)}
            attr = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if attr == "update" and isinstance(n.func, ast.Attribute) and _envish(n.func.value) and n.args:
                out |= keys(n.args[0])
            if attr in ("setenv", "putenv", "unsetenv", "delenv") and n.args and isinstance(n.args[0], ast.Constant) \
                    and isinstance(n.args[0].value, str) and ENV_NAME.match(n.args[0].value):
                out.add(n.args[0].value)
    return out


def env_linked(sites: list, held: set) -> None:
    """Mark the decision sites whose sides name an environment read or a local that holds a variable's
    name or value (`if environment_variable is None`, `return value.strip() or None`): their decision is
    about those variables, so the variable names join the site's signature."""
    if not held:
        return
    for s in sites:
        names = set(re.findall(r"[A-Za-z_]\w*", s["left"] + " " + s["right"]))
        if names & held or "environ" in names or "getenv" in names:
            s["env"] = 1


def call_args(nodes: list) -> list[list]:
    """Calls that pass a variable-name literal or a named constant: [dotted callee, position or keyword, text].
    The store reads them for calls into a getenv wrapper (`_secret("KWP_OPENAI_API_KEY")`)."""
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call) or not (name := fgs.dotted(n.func)):
            continue
        given = [(i, a) for i, a in enumerate(n.args)] + [(k.arg, k.value) for k in n.keywords if k.arg]
        for where, a in given:
            if isinstance(a, ast.Constant) and isinstance(a.value, str) and ENV_NAME.match(a.value) \
                    or named_constant_node(a):
                out.append([name, where, ast.unparse(a)[:120]])
        if len(out) >= 40:
            break
    return out


def named_constant_node(node) -> bool:
    if isinstance(node, ast.Name):
        return len(node.id.strip("_")) > 1 and node.id.strip("_").isupper()
    if isinstance(node, ast.Attribute):
        return len(node.attr.strip("_")) > 1 and node.attr.strip("_").isupper()
    return False


VERSION_SUBJECT = {"sys.version_info", "sys.version", "sys.hexversion", "platform.python_version",
                   "platform.python_version_tuple", "sys.implementation.version"}


def subjects(nodes: list) -> list[str]:
    """Well-known subjects a function reads: the interpreter version (`sys.version_info`,
    `platform.python_version()`), whatever local names carry it to the comparison."""
    for n in nodes:
        if isinstance(n, (ast.Attribute, ast.Call)) and \
                (fgs.dotted(n.func if isinstance(n, ast.Call) else n) or "") in VERSION_SUBJECT:
            return ["python-version"]
    return []


def _const_reads(nodes: list) -> list[str]:
    """Constant-looking names this code reads: GRACE_DAYS, limits.LIMIT, Limits.GRACE, self.GRACE, POLICY."""
    out = set()
    attrs = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    for n in nodes:
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in attrs \
                and len(n.id.strip("_")) > 1 and n.id.strip("_").isupper():
            out.add(n.id)
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and n.attr.strip("_").isupper() \
                and len(n.attr.strip("_")) > 1 and (d := fgs.dotted(n)):
            out.add(d)
    return sorted(out)


def _optional_import_lines(tree) -> set[int]:
    """Lines of module-level imports inside `try:` blocks that catch an error (optional dependencies)."""
    lines, stack = set(), list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Try) and any(h.type is None or "Error" in ast.unparse(h.type)
                                             or "Exception" in ast.unparse(h.type) for h in node.handlers):
            lines |= {s.lineno for s in node.body if isinstance(s, (ast.Import, ast.ImportFrom))}
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            stack += node.body + getattr(node, "orelse", []) + getattr(node, "finalbody", []) \
                + [s for h in getattr(node, "handlers", []) for s in h.body]
    return lines


def code_facts(tree, module: str, package: str) -> dict:
    """Calls, effects, raises, routes and constructor bindings on the already parsed tree."""
    visitor = _FileVisitor(module, package)
    visitor.visit(tree)
    functions = {s: {"line": f["line"], "class": f["class"], "calls": sorted(f["calls"]), "effects": f["effects"],
                     "raises": sorted(x for x in f["raises"] if x), "end_line": f["end_line"],
                     "local_imports": dict(sorted(f["local_imports"].items())),
                     **{key:f[key] for key in ("params", "annotations", "ctor_calls") if key in f}} for s, f in visitor.functions.items()}
    return {"module": module, "imports": visitor.imports, "instances": visitor.instances, "classes": visitor.classes,
            "entrypoints": visitor.entrypoints, "functions": functions, "injected": visitor.injected}


def module_bindings(tree, text: str = "") -> set[str]:
    """Every name a module binds at module level, also inside if/try/with/for blocks: assignment targets
    with tuple unpacking and starred names, augmented and annotated assignments, loop and with targets,
    walrus names, imports, defs, and names a function declares `global` and assigns."""
    out, stack = set(), list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(node.name)
            if not isinstance(node, ast.ClassDef) and "global" in text:
                declared = {n for g in statements(node.body) if isinstance(g, ast.Global) for n in g.names}
                if declared:
                    out |= {x.id for x in ast.walk(node) if isinstance(x, ast.Name)
                            and isinstance(x.ctx, ast.Store) and x.id in declared}
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            out |= {a.asname or a.name.split(".")[0] for a in node.names if a.name != "*"}
            continue
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.For, ast.AsyncFor)):
            targets = [node.target]
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            targets = [i.optional_vars for i in node.items if i.optional_vars is not None]
        for t in targets:
            out |= {x.id for x in ast.walk(t) if isinstance(x, ast.Name)}
        if ":=" in text and not isinstance(node, BLOCKS):
            out |= {x.target.id for x in ast.walk(node) if isinstance(x, ast.NamedExpr) and isinstance(x.target, ast.Name)}
        if isinstance(node, BLOCKS):
            stack += [*getattr(node, "body", []), *getattr(node, "orelse", []), *getattr(node, "finalbody", []),
                      *[x for h in getattr(node, "handlers", []) for x in h.body]]
    return out


def statements(body: list):
    """Every statement in these bodies, nested ones too (if/for/while/with/try/match and def bodies), in
    source order, without walking into expressions: imports and module bindings are statements."""
    stack = list(reversed(body))
    while stack:
        node = stack.pop()
        yield node
        inner = [*getattr(node, "body", ()), *getattr(node, "orelse", ()), *getattr(node, "finalbody", ())]
        inner += [s for h in getattr(node, "handlers", ()) for s in h.body]
        inner += [s for c in getattr(node, "cases", ()) for s in c.body]
        stack.extend(reversed([s for s in inner if isinstance(s, ast.stmt)]))


# Annotations that type a name with no class of fields: a write or read through such a name is untyped, matched by its
# field name alone (PEMELPM-333: `project: Any` filed `project.dirty = True` under a class named Any).
UNTYPED = frozenset({'typing:Any', 'typing_extensions:Any', 'builtins:object'})


def _type_checking(node) -> bool:
    return isinstance(node, ast.If) and (getattr(node.test, "id", "") == "TYPE_CHECKING"
                                         or getattr(node.test, "attr", "") == "TYPE_CHECKING")


def import_lines_all(tree, package: str) -> dict[str, list[int]]:
    """Every line of every import statement, keyed like 1.x `parse_python` keys `import_lines` (which keeps
    one line per import): `a.b` for `import a.b`, `pkg.mod:name` for `from pkg.mod import name`. Imports
    under `if TYPE_CHECKING:` are not runtime imports (as in 1.x)."""
    out: dict[str, list[int]] = {}
    skip = {id(s) for n in statements(tree.body) if _type_checking(n) for s in statements(n.body)}
    for node in statements(tree.body):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Import):
            for a in node.names:
                out.setdefault(a.name, []).append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".") if package else []
                parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                base = ".".join(parts)
                target = f"{base}.{node.module}" if node.module and base else (node.module or base)
            else:
                target = node.module or ""
            for a in node.names if target else ():
                out.setdefault(f"{target}:{a.name}", []).append(node.lineno)
    return {k: sorted(set(v)) for k, v in out.items()}


def _from_target(node, package: str) -> str:
    """The module a `from ... import` names, as 1.x parse_python computes it ("" when nothing anchors it)."""
    if not node.level:
        return node.module or ""
    parts = package.split(".") if package else []
    parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
    base = ".".join(parts)
    return f"{base}.{node.module}" if node.module and base else (node.module or base)


def typing_imports(tree, package: str) -> dict[str, list[int]]:
    """Imports under `if TYPE_CHECKING:` (not run, but they name a module the code depends on for its types),
    keyed like `import_lines_all`."""
    out: dict[str, list[int]] = {}
    for guard in statements(tree.body):
        if not _type_checking(guard):
            continue
        for node in statements(guard.body):
            if isinstance(node, ast.Import):
                for a in node.names:
                    out.setdefault(a.name, []).append(node.lineno)
            elif isinstance(node, ast.ImportFrom) and (target := _from_target(node, package)):
                for a in node.names:
                    out.setdefault(f"{target}:{a.name}", []).append(node.lineno)
    return {k: sorted(set(v)) for k, v in out.items()}


def dir_relative_imports(tree, package: str) -> list[list]:
    """Relative imports that no package name anchors (`from . import X` in a module whose name has no
    package, or more dots than the package has): [level, module, name, line]. Python resolves them only when
    the file is imported as part of its directory's package, so the store resolves them against the
    importer's directory."""
    depth = len(package.split(".")) if package else 0
    out = []
    for node in statements(tree.body):
        if isinstance(node, ast.ImportFrom) and node.level and node.level - 1 >= depth:
            out += [[node.level, node.module or "", a.name, node.lineno] for a in node.names if a.name != "*"]
    return out


def unpacked(target, value):
    """(element, its value) of each name, attribute or subscript one assignment target writes (PEMEL17-4): a tuple or
    list target gives its elements, nested ones too, and a starred element is its value (`*self.rest`). An element's
    value is the right side's element at its place when that side is a tuple or list of the same length with no
    starred item (a starred target then takes one item, so the others keep their places); otherwise, and for a
    starred element, it is None: no value is read. A `for` or `with` target passes value None."""
    if isinstance(target, ast.Starred):
        yield from unpacked(target.value, None)
    elif isinstance(target, (ast.Tuple, ast.List)):
        items = value.elts if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts) \
            and not any(isinstance(item, ast.Starred) for item in value.elts) else [None] * len(target.elts)
        for element, item in zip(target.elts, items):
            yield from unpacked(element, item)
    else:
        yield target, value


def _statement_arms(node, parents):
    """Enclosing if statements within this scope, outer to inner. Negative means else."""
    arms = []
    while (parent := parents.get(node)) is not None and not isinstance(parent, (*DEFS, ast.Lambda)):
        if isinstance(parent, ast.If) and node is not parent.test:
            arms.append(-parent.lineno if node in parent.orelse else parent.lineno)
        node = parent
    return {'branches': arms[::-1]} if arms else {}


def syntax_records(tree, module, rel, parents):
    """Fixed structural facts, retained once with the file parse (never a second scanner)."""
    found = {"handlers": [], "literal_sets": [], "assignments": [], "syntax_calls": [], "symbol_reads": [], "field_types": [],
             "literals": [], "field_reads": []}
    package = module if rel.endswith('__init__.py') else module.rpartition('.')[0]

    def value_position(node):
        """A literal member or an explicit value, except in a Python call's argument expression."""
        source = node
        parent = parents.get(source)
        literal = False
        while isinstance(parent, (ast.Dict, ast.List, ast.Tuple, ast.Set, ast.Starred)):
            if isinstance(parent, ast.Dict) and source not in parent.values:
                return False
            if not isinstance(parent, ast.Starred):
                literal = True
            source, parent = parent, parents.get(parent)
        value = literal or (
            isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.Return, ast.Yield, ast.YieldFrom))
            and parent.value is source)
        if not value:
            return False
        while parent is not None and not isinstance(parent, (ast.stmt, ast.Lambda)):
            if isinstance(parent, ast.Call):
                return False
            source, parent = parent, parents.get(parent)
        return True

    def shadowing(body):
        """Variable bindings hide function names in the entire lexical scope, including before assignment."""
        names, stack = set(), list(body)
        while stack:
            node = stack.pop()
            if isinstance(node, (*DEFS, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                continue
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                names.add(node.id)
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)):
                name = node.rest if isinstance(node, ast.MatchMapping) else node.name
                if name:
                    names.add(name)
            stack.extend(ast.iter_child_nodes(node))
        return names

    aliases = {}
    classes = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
    functions = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    definite = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not node.decorator_list and handler_outcome(node.body) == (False, False)
                and not any(isinstance(item, (ast.With, ast.AsyncWith, ast.Yield, ast.YieldFrom))
                            for item in own_nodes(node.body))]
    conflicting = _raiser_shadows([node for node in tree.body if node not in definite]) if definite else set()
    helpers = {node.name: isinstance(node, ast.AsyncFunctionDef) for node in definite
               if node.name not in conflicting and sum(other.name == node.name for other in definite) == 1}
    # The imports that type an annotation: the module's own, and those of a top-level `if TYPE_CHECKING:` block, which
    # bind a name only for the annotations (PEMELPM-317: `project: "LaterProject"` typed no write and no read), in
    # their order, a later import of a name replacing an earlier one.
    for statement in [item for top in tree.body
                      for item in ([top] if not _type_checking(top) else [s for s in top.body if isinstance(s, (ast.Import, ast.ImportFrom))])]:
        if isinstance(statement, ast.ImportFrom):
            origin = _from_target(statement, package)
            aliases.update((name.asname or name.name, origin + ':' + name.name) for name in statement.names if name.name != '*')
        elif isinstance(statement, ast.Import):
            aliases.update((name.asname or name.name.split('.')[0], name.name if name.asname else name.name.split('.')[0]) for name in statement.names)

    def typed_class(annotation):
        """The class `module:Class` an annotation types its name with; None for one it does not, and for `Any` and
        `object` (PEMELPM-333), which name no class whose fields a write or read through it could mean."""
        found = annotation_class(annotation)
        return None if found in UNTYPED else found

    def annotation_expression(annotation):
        """Read the expression a quoted type annotation contains, when it spells Python syntax."""
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                return ast.parse(annotation.value, mode='eval').body
            except SyntaxError:
                return None
        return annotation

    def annotation_class(annotation):
        """The class an annotation spells, `Any` and `object` too (`typed_class` leaves them out)."""
        annotation = annotation_expression(annotation)
        if isinstance(annotation, ast.Subscript) and ast.unparse(annotation.value).split('.')[-1] == 'Optional':
            return typed_class(annotation.slice)
        if isinstance(annotation, ast.Name):
            return aliases.get(annotation.id) if ':' in aliases.get(annotation.id, '') else module + ':' + annotation.id if annotation.id in classes else None
        if isinstance(annotation, ast.Attribute):
            parts = ast.unparse(annotation).split('.')
            origin = aliases.get(parts[0])
            if origin and ':' not in origin:
                return '.'.join([origin, *parts[1:-1]]) + ':' + parts[-1]
        if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
            if isinstance(annotation.left, ast.Constant) and annotation.left.value is None:
                return typed_class(annotation.right)
            if isinstance(annotation.right, ast.Constant) and annotation.right.value is None:
                return typed_class(annotation.left)
        return None

    containers = {
        'list': 'list', 'dict': 'dict', 'set': 'set', 'collections.deque': 'deque',
        'collections.OrderedDict': 'dict', 'collections.defaultdict': 'dict', 'collections.Counter': 'dict',
        'typing.List': 'list', 'typing.Dict': 'dict', 'typing.Set': 'set', 'typing.Deque': 'deque',
        'typing.OrderedDict': 'dict', 'typing.DefaultDict': 'dict', 'typing.Counter': 'dict',
    }

    class Reader(ast.NodeVisitor):
        qual = ""
        cls = ""
        typed = {}
        literal_depth = 0
        bindings = dict(aliases)
        or_nonfinal = set()
        quiet = 0                 # inside raise or a logging/print/exception call: strings are messages
        declaring = ""            # Kind = Literal['a', 'b'] at module level: the union's declaration name
        consumed = set()
        # {name: (class 'module:Class', attribute path) or None} of the names of this scope whose value a read through
        # them is typed by (`receiver`): an annotated parameter or variable, a local alias of a typed expression; None
        # for a name bound to anything else, which hides an outer scope's typed name. A class body binds none of them.
        reading = {}
        standalone = None         # an expression statement's outer call, whose result is unused
        mutation_receivers = {}    # receiver nodes of standalone calls; resolved with their field type on the map
        called = set()            # the ids of the Name and Attribute nodes used as callees
        raiser_shadows = frozenset()
        reference_shadows = shadowing(tree.body)
        method_receiver = None

        def container(self, expression, *, annotation=False):
            if annotation:
                expression = annotation_expression(expression)
                if expression is None:
                    return None
                if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.BitOr):
                    if isinstance(expression.left, ast.Constant) and expression.left.value is None:
                        return self.container(expression.right, annotation=True)
                    if isinstance(expression.right, ast.Constant) and expression.right.value is None:
                        return self.container(expression.left, annotation=True)
                if isinstance(expression, ast.Subscript):
                    if self.resolve(expression.value) == 'typing.Optional':
                        return self.container(expression.slice, annotation=True)
                    expression = expression.value
            elif isinstance(expression, (ast.List, ast.ListComp)):
                return 'list'
            elif isinstance(expression, (ast.Dict, ast.DictComp)):
                return 'dict'
            elif isinstance(expression, (ast.Set, ast.SetComp)):
                return 'set'
            elif isinstance(expression, ast.Call):
                expression = expression.func
            else:
                return None
            name = self.resolve(expression)
            if name in classes or name in functions or (name in self.reading and name not in self.bindings):
                return None
            return containers.get(name.removeprefix('builtins.'))

        def mutation(self, node, expression, method):
            """The field a mutation works on, even if a local alias spells its receiver."""
            hint = self.receiver(expression)
            if hint is not None and hint[1] and not hint[1][-1].endswith('()'):
                kind, path = hint
                field = path[-1]
                receiver = kind, path[:-1]
                spelling = ast.unparse(expression.value) if isinstance(expression, ast.Attribute) else kind.partition(':')[2]
            elif isinstance(expression, ast.Attribute):
                field, receiver, spelling = expression.attr, None, ast.unparse(expression.value)
            else:
                return
            self.add('assignments', node, field=module + ':' + spelling + '.' + field, value=None, literal=False,
                     operation='inplace', method=method, unresolved=receiver is None,
                     **({'receiver_type': receiver} if receiver else {}))

        def item_mutation(self, node, target, method):
            if not isinstance(target, ast.Subscript) or not (
                    isinstance(target.value, ast.Attribute) or isinstance(target.value, ast.Name)
                    and (hint := self.receiver(target.value)) and hint[1] and not hint[1][-1].endswith('()')):
                return False
            self.mutation(node, target.value, method)
            self.mutation_receivers[id(target.value)] = method
            return True

        def source_reference(self, expression):
            """The module or class an import or a local name binds to, where the source spells one."""
            if isinstance(expression, ast.Name) and self.reading.get(expression.id) is None:
                if expression.id in self.reading and expression.id not in self.bindings:
                    return None
            if not isinstance(expression, (ast.Name, ast.Attribute)):
                return None
            name = self.resolve(expression)
            prefix, dot, symbol = name.rpartition('.')
            if dot:
                return prefix + ':' + symbol
            return module + ':' + name if name in functions or name in classes else None

        def receiver(self, expression):
            """The receiver's declared class and attribute path, with an annotated call marked by ()."""
            if isinstance(expression, ast.Name):
                if expression.id in self.reading:
                    return self.reading[expression.id]
                return (module + ':' + self.cls, ()) if expression.id in ('self', 'cls') and self.cls else None
            if isinstance(expression, ast.Attribute) and (base := self.receiver(expression.value)) is not None:
                return base[0], (*base[1], expression.attr)
            if isinstance(expression, ast.Call):
                function = expression.func
                if self.resolve(function) in ('copy.copy', 'copy.deepcopy') and expression.args:
                    return self.receiver(expression.args[0])
                if isinstance(function, ast.Attribute) and (base := self.receiver(function.value)) is not None:
                    return base[0], (*base[1], function.attr + '()')
                if reference := self.source_reference(function):
                    return reference + '()', ()
            return None

        def narrowed(self, condition):
            """An actual isinstance guard about one name proves its class only along the positive path."""
            if not isinstance(condition, ast.Call) or not isinstance(condition.func, ast.Name):
                return
            if (condition.func.id != 'isinstance' or self.resolve(condition.func) != 'isinstance'
                    or 'isinstance' in self.reading or 'isinstance' in functions or len(condition.args) != 2):
                return
            value, hint = condition.args
            if isinstance(value, ast.Name) and (kind := typed_class(hint)):
                self.reading[value.id] = (kind, ())

        def visit_If(self, node):
            # A conjunction evaluates left to right and only enters the body when each guard holds.
            previous = self.reading.copy()
            bindings = self.bindings.copy()
            condition = node.test
            tests = condition.values if isinstance(condition, ast.BoolOp) and isinstance(condition.op, ast.And) else [condition]
            for test in tests:
                self.visit(test)
                self.narrowed(test)
            for child in node.body:
                self.visit(child)
            positive, positive_bindings = self.reading, self.bindings
            self.reading, self.bindings = previous.copy(), bindings.copy()
            for child in node.orelse:
                self.visit(child)
            self.reading = {name: kind if positive.get(name) == kind else None
                            for name, kind in {**positive, **self.reading}.items()}
            self.bindings = {name: value for name, value in self.bindings.items()
                             if value == positive_bindings.get(name)}

        def read_field(self, node, typed, field, **facts):
            """One `field_reads` row: `field` of the value `typed` (`receiver`) gives, read at `node`."""
            self.add('field_reads', node, type=typed[0], path=[*typed[1], field], **facts)

        def in_class_body(self):
            return bool(self.cls) and self.qual == self.cls

        def bind_reading(self, pairs):
            """The names a statement binds (`unpacked` pairs; value None: not read) take the type of their value, every
            right side typed before any name is bound again; a class body binds no reading name."""
            if self.in_class_body():
                return
            typed = {id(target): self.receiver(value) for target, value in pairs
                     if isinstance(target, ast.Name) and value is not None}
            for target, _ in pairs:
                if isinstance(target, ast.Name):
                    self.reading[target.id] = typed.get(id(target))

        @contextmanager
        def scoped(self, reading_names, reference_names):
            """Apply the reading and reference scopes and yield the enclosing reference scope."""
            old, shadows, receiver = self.reading, self.reference_shadows, self.method_receiver
            self.reading = {**old, **{name: None for name in reading_names}}
            self.reference_shadows = shadows | reference_names
            if receiver in reference_names:
                self.method_receiver = None
            try:
                yield shadows, receiver
            finally:
                self.reading, self.reference_shadows, self.method_receiver = old, shadows, receiver

        def visit_enclosing_references(self, node, enclosing):
            """Resolve value references in the enclosing scope while keeping legacy call and field readings."""
            local = self.reference_shadows, self.method_receiver
            self.reference_shadows, self.method_receiver = enclosing
            try:
                self.visit(node)
            finally:
                self.reference_shadows, self.method_receiver = local

        # String literals that decide or name a value, in the TS/JS reader's terms: comparisons (compare),
        # the containers of `in` tests (member), match cases (case), returned values through ?: and
        # and/or (return), set literals and set()/frozenset() arguments (set) and Literal[...] members
        # (union). Dict keys, `'key' in mapping`, messages and raise statements are never recorded.
        def label(self, node, context):
            if self.quiet or not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or id(node) in self.consumed:
                return
            self.consumed.add(id(node))
            self.add('literals', node, column=node.col_offset + 1, value=node.value, context=context,
                     function=self.qual or '<module>',
                     **({'declaration': self.declaring} if context == 'union' and self.declaring else {}))

        def labels(self, node, context):
            if isinstance(node, ast.IfExp) and context == 'return':
                self.labels(node.body, context)
                self.labels(node.orelse, context)
            elif isinstance(node, ast.BoolOp) and context == 'return':
                for value in node.values:
                    self.labels(value, context)
            elif isinstance(node, (ast.Tuple, ast.List, ast.Set)) and context in ('member', 'set', 'union'):
                for item in node.elts:
                    self.label(item, context)
            else:
                self.label(node, context)

        def visit_Compare(self, node):
            sides = [node.left, *node.comparators]
            for left, operator, right in zip(sides, node.ops, sides[1:]):
                if isinstance(operator, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
                    self.label(left, 'compare')
                    self.label(right, 'compare')
                elif isinstance(operator, (ast.In, ast.NotIn)) and isinstance(right, (ast.Tuple, ast.List, ast.Set)):
                    self.labels(right, 'member')
            self.generic_visit(node)

        def visit_Return(self, node):
            if node.value is not None:
                self.labels(node.value, 'return')
            self.generic_visit(node)

        def visit_Lambda(self, node):
            self.labels(node.body, 'return')
            arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs,
                         *([node.args.vararg] if node.args.vararg else []), *([node.args.kwarg] if node.args.kwarg else [])]
            names = [arg.arg for arg in arguments]
            with self.scoped(names, set(names)) as enclosing:
                self.visit_enclosing_references(node.args, enclosing)
                self.visit(node.body)

        def comprehension(self, node):
            targets = [name for generator in node.generators for name in ast.walk(generator.target)
                       if isinstance(name, ast.Name)]
            reading_names = [name.id for name in targets]
            # An attribute or subscript target reads its base without binding it in the comprehension.
            reference_names = {name.id for name in targets if isinstance(name.ctx, ast.Store)}
            first = node.generators[0]
            # Keep the generic AST visit order. Only the first iterable uses enclosing reference bindings.
            with self.scoped(reading_names, reference_names) as enclosing:
                for child in ast.iter_child_nodes(node):
                    if child is first:
                        self.visit(first.target)
                        self.visit_enclosing_references(first.iter, enclosing)
                        for condition in first.ifs:
                            self.visit(condition)
                    else:
                        self.visit(child)

        visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = comprehension

        def visit_NamedExpr(self, node):
            typed = self.receiver(node.value)
            self.generic_visit(node)
            if not self.in_class_body():
                self.reading[node.target.id] = typed

        def visit_MatchValue(self, node):
            self.label(node.value, 'case')
            self.generic_visit(node)

        def visit_Raise(self, node):
            self.quiet += 1
            self.generic_visit(node)
            self.quiet -= 1

        def visit_Subscript(self, node):
            base = node.value
            if isinstance(base, ast.Name) and base.id == 'Literal' or isinstance(base, ast.Attribute) and base.attr == 'Literal':
                self.labels(node.slice, 'union')
            self.generic_visit(node)

        def add(self, category, node, **facts):
            if category == 'assignments' and '.' in facts['field'].partition(':')[2]:
                facts.update(_statement_arms(node, parents))
            found[category].append(dict(node=module + (":" + self.qual if self.qual else ""),
                                   file=rel, line=node.lineno, **facts))

        def visit_FunctionDef(self, node):
            # These expressions belong to the enclosing definition scope, not
            # to a future call of the function. The facts remain syntactic.
            expressions = [*node.decorator_list, *node.args.defaults,
                           *(value for value in node.args.kw_defaults if value is not None)]
            arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs,
                         *([node.args.vararg] if node.args.vararg else []),
                         *([node.args.kwarg] if node.args.kwarg else [])]
            expressions += [arg.annotation for arg in arguments if arg.annotation is not None]
            if node.returns is not None:
                expressions.append(node.returns)
            for expression in expressions:
                self.visit(expression)
            old = self.qual, self.typed, self.bindings, self.reading, self.raiser_shadows
            method = self.in_class_body()
            self.qual = old[0] + ('.' if old[0] else '') + node.name
            if kind := typed_class(node.returns):
                self.add('field_types', node, field=module + ':' + self.qual + '()', type=kind)
            args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
            self.typed = {arg.arg: kind for arg in args if (kind := typed_class(arg.annotation))}
            self.bindings = {name:value for name,value in self.bindings.items() if name not in {arg.arg for arg in args}}
            # The enclosing function's or module's reading names, those the parameters hide aside (a class body binds
            # none), and each parameter its annotation types.
            hidden = {arg.arg for arg in arguments}
            if helpers:
                self.raiser_shadows = self.raiser_shadows | hidden | _raiser_shadows(node.body)
            self.reading = {**self.reading, **dict.fromkeys(hidden)}
            self.reading.update((name, (kind, ())) for name, kind in self.typed.items())
            shadows, receiver = self.reference_shadows, self.method_receiver
            rebound = shadowing(node.body)
            self.reference_shadows = shadows | hidden | rebound
            self.method_receiver = receiver if receiver not in hidden else None
            if method and arguments and arguments[0].arg in ('self', 'cls'):
                self.method_receiver = arguments[0].arg
                if self.method_receiver in rebound:
                    self.method_receiver = None
                self.reading[arguments[0].arg] = (module + ':' + self.cls, ())
            if node.name in ('__exit__','__aexit__') and exit_may_suppress(node):
                self.add('handlers',node,kind='exit_method',type='may return true',name=None,end_line=node.end_lineno,
                         raises=False,reraise=False,non_raising=True,body=ast.unparse(node))
            for child in node.body:
                self.visit(child)
            self.qual, self.typed, self.bindings, self.reading, self.raiser_shadows = old
            self.reference_shadows, self.method_receiver = shadows, receiver

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node):
            for expression in [*node.decorator_list, *node.bases, *(key.value for key in node.keywords)]:
                self.visit(expression)
            old = self.qual, self.cls
            self.qual = self.qual + ("." if self.qual else "") + node.name
            self.cls = self.qual
            for child in node.body:
                self.visit(child)
            self.qual, self.cls = old

        def visit_ExceptHandler(self, node):
            body = own_nodes(node.body)
            raises = any(isinstance(n, ast.Raise) for n in body)
            through = set()

            def raises_call(value):
                awaited = isinstance(value, ast.Await)
                call = value.value if awaited else value
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
                    name = call.func.id
                    if name in helpers and name not in self.raiser_shadows and name != node.name \
                            and (awaited or not helpers[name]):
                        through.add(name)
                        return True
                return False

            proof = raises_call if helpers and not self.in_class_body() else None
            non_raising = handler_outcome(node.body, raises_call=proof) != (False, False)
            # Instruction positions use zero-based UTF-8 byte offsets and an exclusive end.
            first, last = node.body[0], node.body[-1]
            self.add("handlers", node, kind='except', type=ast.unparse(node.type) if node.type else "", name=node.name,
                     body_at=(first.lineno, first.col_offset, last.end_lineno, last.end_col_offset),
                     end_line=node.end_lineno, raises=raises,
                     reraise=any(isinstance(n, ast.Raise) and n.exc is None for n in body),
                     non_raising=non_raising, ends=_ending(node.body, body, raises or bool(through)),
                     **({'raises_through': sorted(through)} if through and not non_raising else {}),
                     body="\n".join(ast.unparse(n) for n in node.body))
            self.generic_visit(node)

        def read_symbol(self, node, text):
            callee = id(node) in self.called
            reference = {}
            spelling = fgs.dotted(node)
            if not callee and spelling and value_position(node):
                name, dot, member = spelling.partition('.')
                binding = self.bindings.get(name)
                if dot and name == self.method_receiver and member.isidentifier():
                    reference['value_reference'] = 'self.' + member
                elif name not in self.reference_shadows and (not dot or binding):
                    reference['value_reference'] = spelling
                    if binding:
                        reference['binding'] = binding
                if reference and not self.qual and self.declaring:
                    reference['holder'] = self.declaring
            self.add('symbol_reads', node, text=text, resolved=self.resolve(node), read=True, call=callee, **reference)

        def visit_Name(self, node):
            if isinstance(node.ctx, ast.Load):
                self.read_symbol(node, node.id)

        def visit_Attribute(self, node):
            if isinstance(node.ctx, ast.Load):
                self.read_attribute(node)
            self.generic_visit(node)

        def read_attribute(self, node):
            self.read_symbol(node, ast.unparse(node))
            if (typed := self.receiver(node.value)) is not None:
                facts = {'call': True} if id(node) in self.called else {}
                if method := self.mutation_receivers.get(id(node)):
                    facts['mutation'] = method
                self.read_field(node, typed, node.attr, **facts)

        def visit_Expr(self, node):
            previous, self.standalone = self.standalone, node.value
            self.generic_visit(node)
            self.standalone = previous

        def visit_Call(self, node):
            from .receivers import PYTHON_MUTATORS
            if isinstance(node.func, ast.Attribute) and node.func.attr in PYTHON_MUTATORS:
                expression, method = node.func.value, node.func.attr
                self.mutation(node, expression, method)
                if self.standalone is node:
                    self.mutation_receivers[id(expression)] = method
            resolved = self.resolve(node.func)
            dotted = fgs.dotted(node.func)
            self.called.add(id(node.func))
            whole = WHOLE_READS.get(resolved) if node.args else None
            if whole and (typed := self.receiver(node.args[0])) is not None:
                # asdict(x), astuple(x), vars(x) read every field of x's class; replace(x, f=...) every field but those
                # it sets, and writes none of x (it builds a new value).
                self.read_field(node, typed, '*', method=whole, **(
                    {'except': sorted(key.arg for key in node.keywords if key.arg)} if whole == 'replace' else {}))
            elif resolved == 'getattr' and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) \
                    and isinstance(node.args[1].value, str) and (typed := self.receiver(node.args[0])) is not None:
                self.read_field(node, typed, node.args[1].value, method='getattr')
            receiver = self.receiver(node.func.value) if isinstance(node.func, ast.Attribute) else None
            if isinstance(node.func, ast.Attribute) and receiver is None:
                reference = self.source_reference(node.func.value)
                if reference and reference != self.resolve(node.func.value):
                    receiver = (reference, ())
            target = {'receiver': receiver, 'member': node.func.attr} if receiver else {}
            self.add("syntax_calls", node, text=dotted or ast.unparse(node.func), resolved=resolved, **target,
                     call_spelling=_call_spelling(node.func), positional_arg_count=len(node.args), keyword_count=len(node.keywords),
                     boolop_or_nonfinal=id(node) in self.or_nonfinal)
            if resolved == 'contextlib.suppress':
                self.add('handlers',node,kind='suppress',type='suppress('+', '.join(ast.unparse(arg) for arg in node.args)+')',
                         name=None,end_line=node.end_lineno,raises=False,reraise=False,non_raising=True,body=ast.unparse(node))
            if dotted in ('set', 'frozenset') and len(node.args) == 1:
                self.labels(node.args[0], 'set')
            quiet = _message_call(dotted or '')
            depth, self.literal_depth = self.literal_depth, 0
            self.quiet += quiet
            self.generic_visit(node)
            self.quiet -= quiet
            self.literal_depth = depth

        def visit_BoolOp(self, node):
            if isinstance(node.op, ast.Or):
                self.or_nonfinal.update(id(value) for value in node.values[:-1] if isinstance(value, ast.Call))
            self.generic_visit(node)

        def resolve(self, expression):
            if isinstance(expression,ast.Name):
                return self.bindings.get(expression.id,expression.id).replace(':','.')
            if isinstance(expression,ast.Attribute):
                return self.resolve(expression.value)+'.'+expression.attr
            if isinstance(expression,ast.Call) and isinstance(expression.func,ast.Name) and expression.func.id=='getattr' and len(expression.args)>1 and isinstance(expression.args[1],ast.Constant) and isinstance(expression.args[1].value,str):
                return self.resolve(expression.args[0])+'.'+expression.args[1].value
            if isinstance(expression,ast.Subscript) and isinstance(expression.slice,ast.Constant) and isinstance(expression.slice.value,str):
                return self.resolve(expression.value).removesuffix('.__dict__')+'.'+expression.slice.value
            return ast.unparse(expression)

        def visit_Import(self, node):
            self.bindings.update((name.asname or name.name.split('.')[0],name.name if name.asname else name.name.split('.')[0]) for name in node.names)
            if not self.in_class_body():
                self.reading.update((name.asname or name.name.split('.')[0], None) for name in node.names)

        def visit_ImportFrom(self, node):
            origin = _from_target(node,package)
            self.bindings.update((name.asname or name.name,origin+':'+name.name) for name in node.names if name.name!='*')
            if not self.in_class_body():
                self.reading.update((name.asname or name.name, None) for name in node.names if name.name != '*')

        def visit_Try(self, node):
            if handler_outcome(node.finalbody)[1]:
                self.add('handlers',node,kind='finally',type='finally exits',name=None,end_line=node.end_lineno,
                         raises=False,reraise=False,non_raising=True,body='\n'.join(ast.unparse(n) for n in node.finalbody))
            self.generic_visit(node)

        visit_TryStar = visit_Try

        def assignment(self, node, targets, value):
            if value is None:           # `x: int` declares a name and writes nothing
                return
            self.written(node, [pair for target in targets for pair in unpacked(target, value)])

        def written(self, node, pairs, *, operation='assign'):
            """Record the (target, value) pairs one statement writes (`unpacked`; value None: not read), as a
            single assignment records its target: a name's binding, an `__exit__` lambda and an `assignments` row
            each. Every right side is resolved before any name is bound again (`a, b = b, a`)."""
            resolved = {id(target): self.resolve(value) for target, value in pairs if isinstance(target, ast.Name) and (
                isinstance(value, (ast.Name, ast.Attribute, ast.Subscript)) or isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name) and value.func.id == 'getattr')}
            self.bind_reading(pairs)
            for target, value in pairs:
                if isinstance(target,ast.Name):
                    if id(target) in resolved:
                        self.bindings[target.id] = resolved[id(target)]
                    else:
                        self.bindings.pop(target.id,None)
                if isinstance(target,ast.Name) and target.id in ('__exit__','__aexit__') and isinstance(value,ast.Lambda) and exit_may_suppress(value):
                    self.add('handlers',node,kind='exit_method',type=target.id+' may return true',name=None,end_line=node.end_lineno,
                             raises=False,reraise=False,non_raising=True,body=ast.unparse(value))
            for target, value in pairs:
                if self.item_mutation(node, target, 'item delete' if operation == 'delattr' else 'item assign'):
                    continue
                literal = isinstance(value, ast.Constant) and isinstance(value.value, (str, int, float, bool, type(None)))
                # A computed right side keeps its text; the map folds enum members and named constants at query time.
                computed = {'expr': ast.unparse(value)[:300]} if not literal and isinstance(
                    value, (ast.Name, ast.Attribute, ast.IfExp, ast.Subscript, ast.UnaryOp, ast.BinOp)) else {}
                field = ast.unparse(target)
                owner, unresolved, form = module, False, {}
                key = target.slice.value if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) \
                    and isinstance(target.slice.value, str) else None
                if key is not None:                        # row['status'] = ...: the key is the field name
                    receiver, attr, form = target.value, key, {'form': 'key'}
                elif isinstance(target, ast.Attribute):
                    receiver, attr = target.value, target.attr
                else:
                    receiver, attr = None, ''
                receiver_hint = self.receiver(receiver) if receiver is not None and key is None else None
                if receiver_hint is not None and not receiver_hint[1]:
                    owner, _, cls = receiver_hint[0].partition(':')
                    field = cls + '.' + attr
                    unresolved = receiver_hint[0].endswith('()')
                elif receiver is not None:
                    field, unresolved = ast.unparse(receiver) + '.' + attr, True
                elif isinstance(target, ast.Name) and self.cls and self.qual == self.cls:
                    field = self.cls + '.' + target.id     # a class-body default belongs to its class
                if (receiver_hint == (module + ':' + self.cls, ()) and isinstance(receiver, ast.Name)
                        and receiver.id in ('self', 'cls') and operation == 'assign'):
                    assigned = self.receiver(value) if value is not None else None
                    self.add('field_types', node, field=module + ':' + self.cls + '.' + attr,
                             type=assigned[0] if assigned and not assigned[1] else None, inferred=True,
                             **({'constructs': True} if self.qual == self.cls + '.__init__' else {}),
                             **({'container': container} if self.qual == self.cls + '.__init__'
                                and (container := self.container(value)) else {}))
                if isinstance(target, ast.Name) and self.in_class_body():
                    container = self.container(value)
                    self.add('field_types', node, field=module + ':' + field, type=None, class_default=True, constructs=True,
                             **({'container': container} if container else {}))
                self.add("assignments", node, field=owner + ":" + field,
                         value=value.value if literal else None, literal=literal, unresolved=unresolved, **computed, **form,
                         **({'receiver_type': receiver_hint} if receiver_hint else {}),
                         **({'operation': operation} if operation != 'assign' else {}))

        def literal(self, node):
            if isinstance(node, ast.Set):
                self.labels(node, 'set')
            if self.literal_depth or isinstance(getattr(node, 'ctx', None), ast.Store):
                self.generic_visit(node)
                return
            try:
                parsed = ast.literal_eval(node)
            except (ValueError, TypeError, SyntaxError):
                parsed = None
            def serializable(value):
                if isinstance(value, dict):
                    return {key if isinstance(key, (str, int, float, bool, type(None))) else repr(key): serializable(item) for key, item in value.items()}
                if isinstance(value, (set, tuple, list)):
                    return [serializable(item) for item in (sorted(value, key=repr) if isinstance(value, set) else value)]
                if isinstance(value, bytes):
                    return {'literal_type': 'bytes', 'hex': value.hex()}
                if isinstance(value, complex):
                    return {'literal_type': 'complex', 'real': value.real, 'imag': value.imag}
                if value is Ellipsis:
                    return {'literal_type': 'ellipsis'}
                return value
            parsed = serializable(parsed)
            self.add('literal_sets', node, value=parsed, text=ast.unparse(node),
                     numeric_values=numeric_atoms(node), partial=parsed is None)
            self.literal_depth += 1
            self.generic_visit(node)
            self.literal_depth -= 1

        visit_List = literal
        visit_Tuple = literal
        visit_Set = literal
        visit_Dict = literal

        def visit_For(self, node):
            # The loop target is written with each item, after its iterable is read: no value is read.
            self.visit(node.target)
            self.visit(node.iter)
            self.written(node, list(unpacked(node.target, None)))
            for child in [*node.body, *node.orelse]:
                self.visit(child)

        visit_AsyncFor = visit_For

        def visit_With(self, node):
            # Each `as` target is written with what its context manager's __enter__ returns: no value is read.
            for item in node.items:
                self.visit(item.context_expr)
                if item.optional_vars is not None:
                    self.visit(item.optional_vars)
                    self.written(node, list(unpacked(item.optional_vars, None)))
            for child in node.body:
                self.visit(child)

        visit_AsyncWith = visit_With

        def constant_members(self, declaration, name, value):
            """String keys and members of a module constant, tied to the declaration's location."""
            if not name or not name.strip('_').isupper():
                return
            if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == 'frozenset'
                    and self.resolve(value.func) == 'frozenset' and len(value.args) == 1 and not value.keywords):
                value = value.args[0]
                members = value.elts if isinstance(value, (ast.List, ast.Tuple, ast.Set)) else ()
                context = 'constant_member'
            elif isinstance(value, ast.Dict):
                members, context = value.keys, 'constant_key'
            elif isinstance(value, (ast.Tuple, ast.Set)):
                members, context = value.elts, 'constant_member'
            else:
                return
            for item in members:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    self.add('literals', declaration, column=item.col_offset + 1, value=item.value,
                             context=context, declaration=name, function='<module>')

        def visit_Assign(self, node):
            self.assignment(node, node.targets, node.value)
            named = not self.qual and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            declaring, self.declaring = self.declaring, node.targets[0].id if named else self.declaring
            if named:
                self.constant_members(node, self.declaring, node.value)
            self.generic_visit(node)
            self.declaring = declaring

        def visit_AugAssign(self, node):
            target = node.target
            if isinstance(target, ast.Attribute):
                self.read_attribute(target)
            if isinstance(target, (ast.Attribute, ast.Subscript)):
                self.written(node, [(target, None)], operation='augassign')
            self.generic_visit(node)

        def visit_Delete(self, node):
            self.written(node, [pair for target in node.targets for pair in unpacked(target, None)
                                if isinstance(pair[0], (ast.Attribute, ast.Subscript))], operation='delattr')
            self.generic_visit(node)

        def visit_AnnAssign(self, node):
            target = node.target
            if isinstance(target, ast.Name) and self.in_class_body():
                field = self.cls + '.' + target.id
            elif (isinstance(target, ast.Attribute) and self.cls and isinstance(target.value, ast.Name)
                  and target.value.id in ('self', 'cls')):
                field = self.cls + '.' + target.attr
            else:
                field = None
            if field:
                kind = typed_class(node.annotation)
                container = self.container(node.annotation, annotation=True)
                hint = ast.unparse(node.annotation)
                self.add('field_types', node, field=module + ':' + field, type=kind, declared=True,
                         **({'container': container} if container else {}),
                         **({'optional': True} if 'None' in hint or 'Optional' in hint else {}))
            if isinstance(node.target, ast.Name) and (kind := typed_class(node.annotation)):
                self.typed[node.target.id] = kind
            self.assignment(node, [node.target], node.value)
            if isinstance(node.target, ast.Name) and kind and not self.in_class_body():    # `x: Settings = ...` types x
                self.reading[node.target.id] = (kind, ())
            declaring, self.declaring = self.declaring, node.target.id if not self.qual and isinstance(node.target, ast.Name) else self.declaring
            if not self.qual and isinstance(node.target, ast.Name):
                self.constant_members(node, self.declaring, node.value)
            self.generic_visit(node)
            self.declaring = declaring

    Reader().visit(tree)
    return found


def sql_writes(nodes: list, module: str, rel: str, qual: str, parents) -> list[dict]:
    """INSERT, UPDATE and DELETE statements spelled in this scope's string literals, read by the one SQL
    statement reader and recorded for the function that holds them (`<module>` outside functions). A value
    the statement spells as a literal is kept per column; a placeholder or expression has none."""
    from .readers.sql import statements, line_of
    rows = []
    for node in nodes:
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 20000
                and fgs.SQL_RE.match(node.value)):
            continue
        for row in statements(node.value):
            if row['verb'] not in ('insert', 'update', 'delete'):
                continue
            fact = dict(node=module + (':' + qual if qual else ''), file=rel,
                        line=node.lineno + line_of(node.value, row['offset']) - 1, via='sql', statement=row['verb'],
                        function=qual or '<module>', table=row['table'], schema=row['schema'],
                        columns=[column['name'] for column in row['columns']] or ['*'], **_statement_arms(node, parents))
            values = {column['name']: column['value'] for column in row['columns'] if 'value' in column}
            if values:
                fact['values'] = values
            rows.append(fact)
    return rows


MESSAGE_CALLS = {'debug', 'info', 'warning', 'warn', 'error', 'exception', 'critical', 'log', 'fatal'}
# Calls that read every field of their first argument (`replace` every field but those its keywords set), by the name
# `Reader.resolve` gives them: a `field_reads` row of field '*'.
WHOLE_READS = {'dataclasses.asdict': 'asdict', 'dataclasses.astuple': 'astuple', 'vars': 'vars',
               'dataclasses.replace': 'replace', 'copy.replace': 'replace'}


def _ending(statements, nodes, raises) -> str:
    """How an except body ends (readers.common.ENDINGS): it raises somewhere, returns or assigns a substitute,
    only logs, is empty (`pass`, `...`, a docstring, a bare `return`, `continue` or `break`) or does other work."""
    if raises:
        return 'handed'
    work = [node for node in statements if not isinstance(node, (ast.Pass, ast.Continue, ast.Break))
            and not (isinstance(node, ast.Return) and node.value is None)
            and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    if not work:
        return 'empty'
    if all(isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and _message_call(ast.unparse(node.value.func))
           and not ast.unparse(node.value.func).endswith(('Error', 'Exception', 'Warning')) for node in work):
        return 'log'
    if any(isinstance(node, ast.Return) and node.value is not None or isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign))
           for node in nodes):
        return 'substitute'
    return 'other'


def _message_call(name: str) -> bool:
    """A logging, print, warning or exception-construction call (by its dotted name): its strings are
    messages, not values."""
    head, _, last = name.rpartition('.')
    receiver = head.rpartition('.')[2]
    receiver = receiver.casefold()
    return (name == 'print' or last.endswith(('Error', 'Exception', 'Warning'))
            or last in MESSAGE_CALLS and (receiver in ('logging', 'log', 'logger', 'warnings') or receiver.endswith('logger')))


def _extract_python(root: Path, rel: str, data: bytes, module: str, is_test: bool) -> dict:
    """Everything the store keeps for one file; nothing here depends on another file."""
    info = parse_python(root, rel, module, data=data)
    out = {"module": module, "loc": info.loc, "source_lines": len(data.splitlines()), "parse_error": info.parse_error, "imports": sorted(info.imports),
           "import_lines": info.import_lines, "import_reads": info.import_reads,
           "literal_dynamic_imports": info.literal_dynamic_imports,
           "unknown_dynamic_imports": info.unknown_dynamic_imports,
           "lazy": info.lazy_exports, "bound": sorted(info.symbols),
           "nodes": [], "syspath": [], "keys": [], "facts": {}, "optional": [], "star": False, "getattr": False,
           "submodules": False, "writes": [], "literals": []}
    if info.parse_error:
        return out
    text = read_source(root / rel, data=data)
    tree = syntax_tree(text)
    from flowguard.intent.anchor_syntax import _ENUM_BASES, _enum_names
    enums = _enum_names(tree, _ENUM_BASES)
    if 'flowguard:' in text:
        from flowguard.intent.anchor_syntax import source_facts
        from flowguard.map.common import content_digest
        out.update(source_facts(tree, text, module, rel,
                                source_digest=content_digest(root / rel, data=data), is_test=is_test))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    out.update(syntax_records(tree, module, rel, parents))
    if is_test:
        out["literals"] = []          # a test's strings are its own data, not the code's labels
    out["syspath"] = syspath_entries(tree, rel) if "sys.path" in text or "addsitedir" in text else []
    out["optional"] = sorted(_optional_import_lines(tree))
    out["star"] = any(i.endswith(":*") for i in info.imports)
    out["getattr"] = any(isinstance(n, ast.FunctionDef) and n.name == "__getattr__" for n in tree.body) \
        or "globals()" in text or "sys.modules[" in text     # names this module binds at run time
    out["submodules"] = "sys.modules[" in text                 # os.py binds os.path at run time
    out["doc"] = (ast.get_docstring(tree) or "").strip().split("\n")[0][:100]
    out["module_fp"] = hashlib.sha256("\n".join(ast.dump(s) for s in strip_doc(tree.body) if not isinstance(s, DEFS))
                                      .encode()).hexdigest()[:20]   # module-level code, not the defs in it
    package = module if rel.endswith("__init__.py") else module.rpartition(".")[0]
    out["bound"] = sorted(set(out["bound"]) | module_bindings(tree, text))
    out["lines_all"] = import_lines_all(tree, package)
    out["typing"] = typing_imports(tree, package) if "TYPE_CHECKING" in text else {}
    out["dirrel"] = dir_relative_imports(tree, package) if "from ." in text else []
    facts ={} if is_test else code_facts(tree, module, package)
    if facts:
        out["facts"] = {"module": module, "imports": facts["imports"], "instances": facts["instances"],
                        "classes": facts["classes"], "injected": facts["injected"],
                        "functions": {s: {k: f[k] for k in FACT_KEYS if k in f} for s, f in facts["functions"].items()}}
        out["bound"] = sorted(set(out["bound"]) | set(facts["imports"]))
        routes = [e for e in facts["entrypoints"] if e["kind"] == "http_route"]
        out["keys"] += [("route", e["name"], e.get("line", 0), e.get("symbol", "")) for e in routes]
    aliases = {a.asname or a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    module_level = [n for s in tree.body if not isinstance(s, DEFS) for n in own_nodes([s])]
    out["keys"] += [(k, v, line, "") for k, v, line in keys_of(module_level)]
    if not is_test:
        out["writes"] += sql_writes(module_level, module, rel, "", parents)

    def consts(body, prefix):
        for node in body:
            target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else \
                node.target if isinstance(node, ast.AnnAssign) and node.value is not None else None
            pairs = [(target, node.value)] if isinstance(target, ast.Name) else []
            if isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)) \
                    and len(target.elts) == len(node.value.elts):     # ATOL, RTOL = 1e-8, 1e-9
                pairs = [(t, v) for t, v in zip(target.elts, node.value.elts) if isinstance(t, ast.Name)]
            for name, value in pairs:
                bare = name.id.strip('_')
                if bare.isupper() and (len(bare) > 1 or prefix.rstrip('.') in enums) and (src := _src(value, CONST_CHARS)):
                    out["nodes"].append({"qual": prefix + name.id, "kind": "const", "line": node.lineno,
                                         "end": node.end_lineno, "sig": src, "doc": "", "cls": prefix.rstrip("."),
                                         "fp": hashlib.sha256(ast.dump(value).encode()).hexdigest()[:20],
                                         "shape": [], "size": 0})

    def visit(body, prefix, cls, in_function):
        if not in_function:
            consts(body, prefix)
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = prefix + node.name
                is_class = isinstance(node, ast.ClassDef)
                kind = "class" if is_class else "test" if is_test else "method" if cls else "function"
                own = own_nodes(strip_doc(node.body) + ([] if is_class else
                                node.args.defaults + [d for d in node.args.kw_defaults if d is not None]))
                if is_class:
                    sig = "(" + ", ".join(ast.unparse(b) for b in node.bases) + ")"
                else:
                    sig = "(" + ast.unparse(node.args) + ")" + (" -> " + ast.unparse(node.returns) if node.returns else "")
                dumped_body = None if is_class or is_test else [ast.dump(part) for part in strip_doc(node.body)]
                row = {"qual": qual, "kind": kind, "line": min([d.lineno for d in node.decorator_list] + [node.lineno]),
                       "end": node.end_lineno,
                       "column": len(text.splitlines()[node.lineno-1].encode('utf-8')[:node.col_offset].decode('utf-8')) + 1,
                       "end_column": len(text.splitlines()[node.end_lineno-1].encode('utf-8')[:node.end_col_offset].decode('utf-8')) + 1,
                       "sig": sig, "cls": cls or "",
                       "doc": (ast.get_docstring(node) or "").strip().split("\n")[0][:100],
                       "fp": fingerprint(node, node.name, dumped_body=dumped_body), "shape": shape(own), "size": len(own)}
                if not is_test and not is_class:
                    raw = fgs.analyze(own, aliases)
                    # a getter read as an attribute, never called: `show` lists its attribute reads (`field_reads`)
                    raw["property"] = cls is not None and any(
                        ast.unparse(item).rpartition('.')[2] in ('property', 'cached_property') for item in node.decorator_list)
                    raw["sites"] = decision_sites(own)
                    if raw['sites']:
                        raw['body_fp'] = _fingerprint(dumped_body, node.name)
                    raw['copy_numbers'] = sorted({item.value for item in own if isinstance(item, ast.Constant)
                                                  and type(item.value) in (int, float)})
                    raw['results'] = [(n.lineno,'return',n.value.value) for n in own if isinstance(n,ast.Return) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)]
                    raw['results'] += [(n.lineno,'raise',a.value) for n in own if isinstance(n,ast.Raise) and isinstance(n.exc,ast.Call)
                                       for a in n.exc.args if isinstance(a,ast.Constant) and isinstance(a.value,str)]
                    raw["consts"] = _const_reads(own)
                    params = [a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)]
                    raw["envk"], raw["envs"], via, held = env_reads(own, tuple(params))
                    if via:                                  # a getenv wrapper: where its callers put the name
                        bound = 1 if cls and params and params[0] in ("self", "cls") else 0
                        raw["envp"] = [[params.index(v) - bound if v in params[:len(node.args.posonlyargs)
                                                                                   + len(node.args.args)] else -1, v]
                                       for v in via]
                    raw["cargs"] = call_args(own)
                    env_linked(raw["sites"], held)
                    raw["subj"] = subjects(own)
                    row["raw"] = {k: v for k, v in raw.items() if v}
                    out["keys"] += [(k, v, line, qual) for k, v, line in keys_of(own)]
                    out["keys"] += [("sql", t[4:], node.lineno, qual) for t in raw["sr"] + raw["sw"] if t.startswith("sql:")]
                    out["writes"] += sql_writes(own, module, rel, qual, parents)
                    out["keys"] += [("file", f, node.lineno, qual) for f in raw["fr"] + raw["fw"]]
                elif is_class and qual in enums:
                    row['raw'] = {'enum': True}
                out["nodes"].append(row)
                if is_class:
                    visit(node.body, qual + ".", qual, False)
                else:
                    visit(node.body, qual + ".", None, True)
            elif isinstance(node, (ast.If, ast.Try, ast.With)) and not in_function:
                visit(node.body + getattr(node, "orelse", []) + getattr(node, "finalbody", [])
                      + [s for h in getattr(node, "handlers", []) for s in h.body], prefix, cls, False)
    visit(tree.body, "", None, False)
    if 'rule_pointers' in out:
        from flowguard.intent.anchor_syntax import check_pointer_names
        check_pointer_names(out, rel)
    return out
