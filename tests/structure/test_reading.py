"""Reading through the 1.x readers: BOM, coding cookie, CRLF; fingerprints; keys."""

STANDING = """
def refusal(member, today):
    \"\"\"Why the member may not borrow, or None.\"\"\"
    if member.suspended:
        return "suspended"
    if (today - member.expires_on).days > 3:
        return "expired"
    return None
"""


def test_bom_crlf_and_cookie_files_are_read(repo):
    plain = STANDING.lstrip("\n")
    repo.write({
        "pkg/__init__.py": "",
        "pkg/plain.py": plain,
        "pkg/bom.py": b"\xef\xbb\xbf" + plain.replace("\n", "\r\n").encode(),
        "pkg/latin.py": b"# -*- coding: latin-1 -*-\n# caf\xe9\n" + plain.encode(),
    })
    m = repo.build()
    assert m.stats["parsed"] == 4
    assert not [n for n in m.nodes(kind="module") if n["id"].startswith("pkg.") and not m.nodes(module=n["id"])]
    fps = {m.node(f"pkg.{name}:refusal")["fp"] for name in ("plain", "bom", "latin")}
    assert len(fps) == 1, "BOM, CRLF and a coding cookie do not change the body"
    sites = m.sites("pkg.bom:refusal")
    assert [(s["field"], s["op"], s["value"]) for s in sites] == [
        ("member.suspended", "truth", ""), ("(today - member.expires_on).days", "Gt", "3")]
    assert all(s["leads"] == "return" for s in sites)


def test_source_newline_equivalence_uses_the_shared_content_owner(repo):
    from flowguard.map.common import content_digest
    source = b'def answer():\n    return 42\n'
    repo.write({'answer.py': source})
    first = repo.build()
    original = first.node('answer:answer')
    first.close()
    repo.write({'answer.py': source.replace(b'\n', b'\r')})
    second = repo.build()
    try:
        assert second.stats['parsed'] == 0
        assert second.node('answer:answer') == original
        stored = second.con.execute('SELECT sha FROM file WHERE path=?', ('answer.py',)).fetchone()[0]
        assert stored == content_digest(repo.path / 'answer.py')
    finally:
        second.close()


def test_fingerprint_ignores_name_docstring_and_positions_only(repo):
    repo.write({"a.py": STANDING, "b.py": "\n\n\n" + STANDING.replace("refusal", "why_not").replace(
        '"""Why the member may not borrow, or None."""', '"""Another text."""'),
                "c.py": STANDING.replace("> 3", ">= 3")})
    m = repo.build()
    assert m.node("a:refusal")["fp"] == m.node("b:why_not")["fp"]
    assert m.node("a:refusal")["fp"] != m.node("c:refusal")["fp"]
    assert m.node("a:refusal")["doc"] == "Why the member may not borrow, or None."


def test_keys_routes_sql_env_config_versions(repo):
    repo.write({"web.py": """
        import os
        from flask import Flask
        app = Flask(__name__)
        __version__ = "2.4.1"

        @app.route("/api/loans", methods=["POST"])
        def create_loan(db, config):
            if os.environ.get("KWP_READONLY"):
                raise PermissionError("read only")
            if config["max_loans"] < 1:
                return None
            if db.schema_version not in ("1.2", "1.3"):
                raise RuntimeError("schema")
            db.execute("INSERT INTO loans (member, item) VALUES (?, ?)")
            return db.execute("SELECT id FROM members WHERE active = 1")
    """})
    m = repo.build()
    keys = {(k["kind"], k["value"], k["node"]) for k in m.keys()}
    assert ("route", "POST /api/loans", "web:create_loan") in keys
    assert ("env", "KWP_READONLY", "web:create_loan") in keys
    assert ("config", "max_loans", "web:create_loan") in keys
    assert ("version", "1.2", "web:create_loan") in keys and ("version", "1.3", "web:create_loan") in keys
    assert ("version", "2.4.1", "web") in keys
    assert {("sql", "loans", "web:create_loan"), ("sql", "members", "web:create_loan")} <= keys
    membership = [s for s in m.sites("web:create_loan") if s["op"] == "NotIn"]
    assert membership and membership[0]["vkind"] == "set"


def test_match_arms_and_excluded_paths(repo):
    repo.write({
        "pyproject.toml": '[tool.flowguard]\nexclude = ["vendor/**"]\n',
        "loans.py": """
            def status_action(loan):
                match loan.status:
                    case "lost" | "damaged":
                        raise ValueError("not returnable")
                    case "out":
                        return "return"
                    case _:
                        return None
        """,
        "vendor/big.py": "def huge():\n    return 1\n",
    })
    m = repo.build()
    sites = [(s["field"], s["op"], s["const"], s["leads"]) for s in m.sites("loans:status_action")]
    assert sites == [("loan.status", "In", "('lost', 'damaged')", "raise"), ("loan.status", "Eq", "'out'", "return")]
    assert m.node("vendor.big:huge") is None and m.stats["files"] == 1


def test_project_settings_and_pytest_paths_share_the_existing_toml_reader(tmp_path):
    from flowguard.intent.config import load_config, search_paths
    from flowguard.structure.store import project_config
    (tmp_path / 'pyproject.toml').write_text(
        '\ufeff[tool.flowguard]\r\nroots = ["lib"]\r\nintent = "checks"\r\n'
        'exclude = ["vendor/**"]\r\narchives = ["history/**"]\r\npropagate = ["handOn"]\r\n'
        '[tool.pytest.ini_options]\r\npythonpath = ["helpers", "."]\r\n', encoding='utf-8')
    cfg = load_config(tmp_path)
    assert cfg.roots == [tmp_path / 'lib'] and cfg.intent == tmp_path / 'checks'
    assert cfg.exclude == ['vendor/**']
    assert project_config(tmp_path)['archives'] == ['history/**']
    assert project_config(tmp_path)['propagate'] == ['handOn']
    assert search_paths(cfg) == [tmp_path, tmp_path / 'lib', tmp_path / 'helpers', tmp_path]


def test_the_maps_import_roots_read_tool_flowguard_through_its_one_reader(tmp_path):
    # Round A of 5.1, FD3 open 2: roots.config_roots read `[tool.flowguard] roots` with its own tomllib and `.get`
    # chain, so called directly `roots = "src"` gave the roots s, r and c and a file that did not parse gave none,
    # while the CHANGELOG said every reader of [tool.flowguard] reads it through store.project_config. It now does:
    # only `roots` is judged, of its type or refused with the file's text, as the map build refuses it; the packaging
    # tables of a package's own pyproject.toml are read as before.
    import pytest
    from flowguard.structure import roots
    from flowguard.structure.store import UnreadableConfig
    path = tmp_path / 'pyproject.toml'
    path.write_text('[tool.flowguard]\nroots = ["lib", "../out"]\nscreen_lines = "40"\n', encoding='utf-8')
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg/pyproject.toml').write_text('[tool.setuptools.packages.find]\nwhere = ["src"]\n', encoding='utf-8')
    assert roots.config_roots(tmp_path, ['pyproject.toml', 'pkg/pyproject.toml']) == [
        ('lib', '[tool.flowguard] roots'), ('pkg/src', 'pkg/pyproject.toml (package directory src)')]
    for text, words in (('roots = "src"', r'^pyproject\.toml: tool\.flowguard\.roots is a string \(not an array of strings\)$'),
                        ('roots = ["src", 5]', r'^pyproject\.toml: tool\.flowguard\.roots\[1\] is an integer \(not a string\)$'),
                        ('[tool]\nflowguard = "x"', r'^pyproject\.toml: tool\.flowguard is a string \(not a table\)$'),
                        ('[tool.flowguard]\nroots = [', r'^pyproject\.toml does not parse: ')):
        path.write_text(text if text.startswith('[') else f'[tool.flowguard]\n{text}\n', encoding='utf-8')
        with pytest.raises(UnreadableConfig, match=words):
            roots.config_roots(tmp_path, ['pyproject.toml'])
    assert roots.config_roots(tmp_path, ['pkg/pyproject.toml']) == [('pkg/src', 'pkg/pyproject.toml (package directory src)')]


def test_a_packages_own_pyproject_is_read_by_the_same_reader_and_one_it_cannot_read_declares_no_roots(tmp_path):
    # Review of 5.1 (FD4 nit 0, R85): roots._toml read a package's own pyproject.toml with its own tomllib and `.get`
    # chains, catching only OSError and TOMLDecodeError: Latin-1 bytes escaped as a bare UnicodeDecodeError naming no
    # file, `[tool] setuptools = "x"` as `AttributeError: 'str' object has no attribute 'get'`, and a file that did not
    # parse was read as empty, its roots silently missing. Each pyproject.toml's packaging and pytest tables are read
    # by `store._project_sections`, which judges each table and key config_roots reads and names the file.
    import pytest
    from flowguard.structure import roots
    from flowguard.structure.store import UnreadableConfig
    package = tmp_path / 'pkg/pyproject.toml'
    package.parent.mkdir()
    for raw, words in (
            (b'# caf\xe9\n[project]\n', r"^pkg/pyproject\.toml is no UTF-8 text: 'utf-8' codec can't decode byte 0xe9"),
            (b'[project]\n<<<<<<< HEAD\n', r'^pkg/pyproject\.toml does not parse: Invalid statement'),
            (b'[tool]\nsetuptools = "x"\n', r'^pkg/pyproject\.toml: tool\.setuptools is a string \(not a table\)$'),
            (b'tool = 5\n', r'^pkg/pyproject\.toml: tool is an integer \(not a table\)$'),
            (b'[tool.setuptools]\npackage-dir = "src"\n',
             r'^pkg/pyproject\.toml: tool\.setuptools\.package-dir is a string \(not a table\)$'),
            (b'[tool.setuptools.packages]\nfind = "src"\n',
             r'^pkg/pyproject\.toml: tool\.setuptools\.packages\.find is a string \(not a table\)$'),
            (b'[tool.setuptools.packages.find]\nwhere = "src"\n',
             r'^pkg/pyproject\.toml: tool\.setuptools\.packages\.find\.where is a string \(not an array of strings\)$'),
            (b'[tool.poetry]\npackages = 5\n', r'^pkg/pyproject\.toml: tool\.poetry\.packages is an integer \(not an array\)$'),
            (b'[tool.pytest]\nini_options = "x"\n',
             r'^pkg/pyproject\.toml: tool\.pytest\.ini_options is a string \(not a table\)$'),
            (b'[tool.pytest.ini_options]\npythonpath = 5\n',
             r'^pkg/pyproject\.toml: tool\.pytest\.ini_options\.pythonpath is an integer \(not a string or an array\)$')):
        package.write_bytes(raw)
        with pytest.raises(UnreadableConfig, match=words):
            roots._tool(tmp_path, 'pkg/pyproject.toml')
        # Review of 5.1 (FX): refusing it stopped every route of a project holding such a file below its root (a
        # cookiecutter template's pyproject.toml with Jinja lines: check, show and vitest's preparation exit 2, so the
        # project's own vitest tests did not run, R85). Such a file declares no roots; its package root stays, as for
        # an empty file.
        assert roots.config_roots(tmp_path, ['pkg/pyproject.toml']) == [('pkg', 'pkg/pyproject.toml (package root)')], raw
    # what each reads of its type gives its roots as before; a value config_roots does not read is not judged
    for raw, found in (
            (b'[tool.setuptools]\npackages = ["pkg"]\npackage-dir = {"" = "lib"}\n', [('pkg/lib', 'pkg/pyproject.toml (package directory lib)')]),
            (b'[tool.poetry]\npackages = [{include = "x", from = "src"}, "loose"]\nname = 5\n',
             [('pkg/src', 'pkg/pyproject.toml (package directory src)')]),
            (b'[tool.pytest.ini_options]\npythonpath = "a b"\naddopts = 5\n',
             [('pkg', 'pkg/pyproject.toml (package root)'), ('pkg/a', 'pytest pythonpath in pkg/pyproject.toml'),
              ('pkg/b', 'pytest pythonpath in pkg/pyproject.toml')]),
            (b'[tool.ruff]\nline-length = "x"\n', [('pkg', 'pkg/pyproject.toml (package root)')])):
        package.write_bytes(raw)
        assert roots.config_roots(tmp_path, ['pkg/pyproject.toml']) == found, raw


def test_packaging_sections_share_one_read_but_never_an_earlier_file(tmp_path, monkeypatch):
    from pathlib import Path
    import pytest
    from flowguard.structure import roots
    from flowguard.structure.store import UnreadableConfig

    path = tmp_path / 'pyproject.toml'
    path.write_text('[tool.pytest.ini_options]\npythonpath = ["app"]\n', encoding='utf-8')
    original = Path.read_text
    reads = []

    def read(file, *args, **kwargs):
        if file == path:
            reads.append(file)
        return original(file, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', read)
    assert roots._tool(tmp_path, path.name) == {
        'setuptools': {}, 'poetry': {}, 'pytest': {'ini_options': {'pythonpath': ['app']}}}
    assert reads == [path]
    path.write_text('[tool.poetry]\npackages = 1\n', encoding='utf-8')
    with pytest.raises(UnreadableConfig, match=r'pyproject\.toml: tool\.poetry\.packages'):
        roots._tool(tmp_path, path.name)
    assert reads == [path, path]


def test_only_an_absent_pyproject_uses_empty_settings(tmp_path, monkeypatch):
    import tomllib
    import pytest
    from pathlib import Path
    from flowguard.intent.config import load_config, search_paths
    from flowguard.structure.store import UnreadableConfig, project_config
    assert project_config(tmp_path) == {}
    cfg = load_config(tmp_path)
    assert search_paths(cfg) == [tmp_path]
    path = tmp_path / 'pyproject.toml'
    path.write_text('[tool.flowguard\n', encoding='utf-8')
    # a TOML error is refused naming the file (5.1: `pyproject.toml does not parse: ...`, with tomllib's own words)
    for read in (lambda: project_config(tmp_path), lambda: load_config(tmp_path), lambda: search_paths(cfg)):
        with pytest.raises(UnreadableConfig, match=r'^pyproject\.toml does not parse: ') as refused:
            read()
        assert isinstance(refused.value.__cause__, tomllib.TOMLDecodeError)
    path.write_text('[tool.flowguard]\n', encoding='utf-8')
    original = Path.read_text
    def unreadable(current, *args, **kwargs):
        if current == path:
            raise PermissionError('project settings cannot be read')
        return original(current, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', unreadable)
    for read in (lambda: project_config(tmp_path), lambda: load_config(tmp_path), lambda: search_paths(cfg)):
        with pytest.raises(PermissionError, match='project settings cannot be read'):
            read()



def test_import_root_ini_errors_are_reported_on_cold_and_warm_builds(repo):
    from flowguard.intent.cli import _map_notice

    paths = {"shared/pkg/__init__.py": "", "shared/pkg/util.py": "def helper(): return 1\n"}
    repo.write({**paths, "pytest.ini": "[pytest]\npythonpath = shared\n[pytest]\n"})
    graph = repo.build()
    for _ in range(2):
        diagnostic, = graph.capabilities()["root_diagnostics"]
        assert diagnostic["subject"] == "pytest.ini"
        assert "already exists" in diagnostic["error"]
        assert "Map import roots: pytest.ini:" in _map_notice(graph)
        assert not any(row["how"].startswith("pytest pythonpath") for row in graph.roots())
        graph.refresh()
    assert graph.stats["changed"] is False

    repo.write({"pytest.ini": b"[pytest]\npythonpath = \xff\n"})
    graph.refresh()
    diagnostic, = graph.capabilities()["root_diagnostics"]
    assert diagnostic["subject"] == "pytest.ini"
    assert "can't decode byte" in diagnostic["error"]

    repo.write({"pytest.ini": "[pytest]\npythonpath = shared\n"})
    graph.refresh()
    assert "root_diagnostics" not in graph.capabilities()
    assert {"path": "shared", "how": "pytest pythonpath in pytest.ini"} in graph.roots()


def test_import_root_ini_open_error_keeps_independent_roots(tmp_path, monkeypatch):
    from pathlib import Path

    from flowguard.structure import roots

    read = Path.read_text

    def denied(path, *args, **kwargs):
        if path.name == "pytest.ini":
            raise PermissionError("test fixture access denied")
        return read(path, *args, **kwargs)

    (tmp_path / "setup.cfg").write_text("[tool:pytest]\npythonpath = shared\n", encoding="utf-8")
    monkeypatch.setattr(Path, "read_text", denied)
    diagnostics = []
    assert roots.config_roots(tmp_path, ["pytest.ini", "setup.cfg"], diagnostics=diagnostics) == [
        ("shared", "pytest pythonpath in setup.cfg")]
    assert diagnostics == [("pytest.ini", "test fixture access denied")]


def test_external_import_path_with_same_prefix_cannot_bind_local_alias(repo, monkeypatch):
    import sys

    partner = repo.path.with_name(repo.path.name + "-tools")
    partner.mkdir()
    (partner / "fg_fixture_pkg.py").write_text("EXTERNAL = True\n", encoding="utf-8")
    repo.write({
        "tools/fg_fixture_pkg/__init__.py": "def local_only(): return True\n",
        "tools/fg_also_local/__init__.py": "def ordinary(): return True\n",
        "consume.py": "import fg_fixture_pkg\nimport fg_also_local\n",
    })
    monkeypatch.setattr(sys, "path", [str(partner), *sys.path])
    graph = repo.build()
    assert graph.node("tools.fg_fixture_pkg:local_only")
    assert not graph.node("fg_fixture_pkg:local_only")
    assert graph.node("fg_also_local:ordinary")


def test_failed_external_import_probe_reports_error_and_does_not_bind_local_alias(repo, monkeypatch):
    import importlib.machinery

    find_spec = importlib.machinery.PathFinder.find_spec

    def broken_finder(name, path=None, target=None):
        if name == "fg_fixture_pkg":
            raise ImportError("test fixture finder unavailable")
        return find_spec(name, path, target)

    repo.write({
        "tools/fg_fixture_pkg/__init__.py": "def local_only(): return True\n",
        "tools/fg_also_local/__init__.py": "def ordinary(): return True\n",
        "consume.py": "import fg_fixture_pkg\nimport fg_also_local\n",
    })
    monkeypatch.setattr(importlib.machinery.PathFinder, "find_spec", broken_finder)
    graph = repo.build()
    assert not graph.node("fg_fixture_pkg:local_only")
    assert graph.node("fg_also_local:ordinary")
    assert graph.capabilities()["root_diagnostics"] == [
        {"subject": "fg_fixture_pkg", "error": "external import lookup failed: test fixture finder unavailable"}]
