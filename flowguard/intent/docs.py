"""Documents tied to code (design 4.4; R91, R92): a Markdown text that describes code says so with one comment,

    <!-- flowguard: about backend/src/services/allocation.service.ts:allocationService.create -->

and the text from it to the next marker or heading (or, when a heading follows the marker, that heading's section;
markers stacked above one text all describe it) describes that site, read as a known.toml site is
(`sources.site_resolver`: a function, method, object.method, constant or Model.field of a file, or the path alone of
any file, a data file or a generated one too). When a change edits the site and not that text, the
block says so with an `impact` line, never a red one: the text may now be out of date, and only a reader can tell.
A marker this change writes with a site that names nothing is red; one that an earlier change left so, or whose site
this change removed, is an `impact` line when this change touches it, and `check --all` lists every one.

A text whose site is a file or a folder (`backend/src/services/`) is that module's contract (R98). A change that edits
a function another module calls names the contract of that caller's module when its text stays as it was:
the edited function can change what its caller does. `show PATH` of a
file or folder prints its contracts and the modules it calls and is called by, with theirs (`module_lines`). Both
read the calls the map resolved (`MapHandle.resolved_calls`: a member call on an imported object whose module defines
that member counts), never a call matched by a method's name alone.

A list the code already holds is generated instead: the lines between `<!-- flowguard: generate KIND ARG -->` and
`<!-- flowguard: end -->` are written from the map by `python -m flowguard docs` (`rewrite`), and a run whose region
differs from what the map gives now names it with an `impact` line."""
from __future__ import annotations

import os
import re
import stat

from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from flowguard.map.common import TEXT_BOMS, document_text, git_blob, git_common_directory, git_files, git_run, is_test_file
from flowguard.map.requests import REQUEST_DIR

MARKER = re.compile(r'<!--\s*flowguard:\s*about\s+(\S+?)\s*-->')
HEADING = re.compile(r'(#{1,6})\s')
REVIEW = 'reread that text and correct it if it no longer holds'
NO_TEXT = 'marker at {place} describes no text'
TEXT_STEP = 'put the marker above the text it describes'
DOCUMENT_NAMES = 3
NO_END = 'no <!-- flowguard: end --> marker ends it'
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')
SPAN = re.compile(r'(`+)(?!`).*?(?<!`)\1(?!`)')
CLAUDE_IMPORT = re.compile(r"""(?<!\S)@(?:"[^"]*(?:"|$)|'[^']*(?:'|$)|((?:\\ |[^\s])+))""")
OWNER_START = '<!-- flowguard:owner-start -->'
OWNER_END = '<!-- flowguard:owner-end -->'
RULES_START = re.compile(r'^ {0,3}<!-- flowguard:start -->[ \t]*(?=<!-- flowguard:end -->|\r?$)', re.M)
OWNER_HEADER = ('FlowGuard writes this list from .flowguard/rules.toml: change a rule there, not here. '
                "Each line is an AI summary of the quoted words; a quote marked owner is the owner's own words, "
                'one marked doc comes from that document.')
# Line separators beyond CR and LF, including those JSON leaves unescaped in a quotation.
OWNER_LINE_BREAKS = {value: f'\\u{value:04x}' for value in (0x0B, 0x0C, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)}
OWNER_INSTRUCTIONS = 'instructions:AGENTS.md'
OWNER_DRIFT = "the owner's rules for every task differ from .flowguard/rules.toml"
OWNER_REWRITE = 'python -m flowguard docs rewrites them'


def _outside_fences(text):
    """Keep Markdown line numbers while omitting fenced code samples."""
    lines, fence = [], None
    for line in text.splitlines():
        opening = FENCE.match(line)
        if fence is not None:
            if opening and opening[1][0] == fence[0] and len(opening[1]) >= len(fence) and not line[opening.end():].strip():
                fence = None
            lines.append('')
        elif opening and not (opening[1][0] == '`' and '`' in line[opening.end():]):
            fence = opening[1]
            lines.append('')
        else:
            lines.append(line)
    return lines


def _outside_code(text):
    """Blank inline code as well as fenced samples when looking for Markdown markup."""
    return [SPAN.sub(lambda match: ' ' * len(match[0]), line) for line in _outside_fences(text)]


def imports_shared_agents(root, name, text):
    """Recognize direct imports of the shared project file, outside Markdown code."""
    path = root / name
    actual = Path(os.path.realpath(path))
    shared = Path(os.path.realpath(root / 'AGENTS.md'))
    if not actual.is_relative_to(root) or not shared.is_relative_to(root):
        return False
    folders = {path.parent, actual.parent}
    for original, visible in zip(text.splitlines(), _outside_code(text)):
        prefix = original[:len(original) - len(original.lstrip(' \t'))]
        if len(prefix) >= 4 or '\t' in prefix:
            continue
        for match in CLAUDE_IMPORT.finditer(visible):
            spelling = match[1]
            if spelling is None or spelling.startswith('~') or '\0' in spelling:
                continue
            reference = Path(spelling.replace('\\ ', ' '))
            if reference.anchor and not reference.is_absolute():
                continue
            # A relative import on an alias must still name the same file from either containing directory.
            destinations = {folder / reference for folder in folders}
            if all(target.is_relative_to(root) and target.parent.is_dir() and Path(os.path.realpath(target)) == shared
                   for target in destinations):
                return True
    return False


def owner_region_bounds(name, text):
    """The owner region's top-level marker line numbers (1-based), or None when absent. Read only markers outside code
    and reject a malformed pair before writes."""
    bounds, problem = _owner_region_bounds(_outside_code(text))
    if problem:
        raise ValueError(f'{name}:{problem[0]}: {problem[1]}')
    return bounds


def _owner_overlap(name, bounds, first, last, description):
    if bounds is not None and first <= bounds[1] and bounds[0] <= last:
        return bounds[0], f'the every-task rules region overlaps the {description} at {name}:{first}'
    return None


def require_disjoint_owner_region(name, bounds, first, last, description):
    """Refuse to overwrite either generated region when they claim the same physical lines."""
    if problem := _owner_overlap(name, bounds, first, last, description):
        raise ValueError(f'{name}:{problem[0]}: {problem[1]} -> move the owner region outside that block')


def _owner_region_bounds(plain):
    """Find an owner marker pair, or give the location and cause of a malformed pair."""
    start = end = None
    for number, line in enumerate(plain, 1):
        marker = line.lstrip(' ')
        if len(line) - len(marker) > 3:      # CommonMark's four-space code indentation; a leading tab is code too.
            continue
        marker = marker.rstrip()
        if marker == OWNER_START:
            if start is not None:
                problem = f'duplicate {OWNER_START} marker'
                break
            start = number
        elif marker == OWNER_END:
            if end is not None:
                problem = f'duplicate {OWNER_END} marker'
                break
            if start is None:
                problem = f'no {OWNER_START} marker opens it'
                break
            end = number
    else:
        if start is None or end is not None:
            return ((start, end) if start is not None else None), None
        number, problem = start, f'no {OWNER_END} marker ends it'
    return ((start, end) if start is not None else None), (number, problem)


def _markup_document(root, name, text, previous=''):
    if (name != 'AGENTS.md' and (OWNER_START in text or OWNER_START in previous)
            and (root / name).resolve() == root / 'AGENTS.md'):
        return 'AGENTS.md'
    return name


def _markup(text, document):
    """The generic document's text and visible markup at their original physical line numbers."""
    lines, plain = text.splitlines(), _outside_code(text)
    if (os.path.normcase(document) == os.path.normcase('AGENTS.md') and OWNER_START in text
            and (bounds := _owner_region_bounds(plain)[0]) is not None and bounds[1] is not None):
        first, last = bounds
        lines[first - 1:last] = [None] * (last - first + 1)
        plain[first - 1:last] = [''] * (last - first + 1)
    return lines, plain


def owner_region(cfg, rules=None, *, newline='\n', wordings=()):
    """The generated AGENTS.md owner region and its rule count, in catalog order. Empty when no rule applies to every
    task. Give each summary its complete source quotation where that source holds, without calling an unverifiable
    stored quote the owner's words. Escape quoted line breaks so each rule occupies one physical line."""
    rows = [line[0] for line in _owner_rows(cfg, rules, wordings=wordings)]
    return (newline.join([OWNER_START, OWNER_HEADER, *rows, OWNER_END, '']), len(rows)) if rows else ('', 0)


def owner_region_size(cfg, rules):
    """Size of the generated block alone, with the document's line endings and encoding when writable."""
    from .owners import _counted
    path = cfg.root / 'AGENTS.md'
    text, encoding, note = '', 'utf-8', ''
    if path.is_file():
        decoded = document_text(path.name, path.read_bytes())[0] if write_guard(cfg.root)(path) else None
        if decoded is None:
            note = ' (UTF-8, LF preview)'
        else:
            text, _, encoding = decoded
    region, count = owner_region(cfg, rules, newline=line_ending(text))
    return f'every-task block: {_counted(count, "rule")}, {len(region.encode(encoding))} bytes{note}'


def _owner_rows(cfg, rules, *, revision=None, wordings=()):
    """Exact renderer rows. Recovery at a revision allows either archive label for its known stored quotation."""
    import json
    from . import sources

    if rules is None:
        rules = sources.catalog(cfg, revision).rules.values()
    entries = [(rule, sources.parse(rule.source, strict=True)) for rule in rules if rule.every_task]
    # The brief has already checked the same live citations, including those shared with task matches.
    checked = {said.rule.id: said for said in wordings}
    requests = [source.rids[0] for rule, source in entries if source.rids and rule.id not in checked]
    archive = sources.shared_archive(cfg.root) if requests else None
    if archive is not None:
        archive.read(requests)
    can_check_docs = (revision is None or not any(source.kind == 'doc' for _, source in entries)
                      or sources.authority_docs_readable_at(cfg, revision))
    for rule, source in entries:
        if source.kind == 'doc' and not can_check_docs:
            yield ()
            continue
        if rule.id in checked:
            said = checked[rule.id]
            holds = said.holds
        else:
            holds, _ = sources.catalog_authority(source, cfg, archive, revision=revision)
            said = sources.wording(rule, source, holds, archive)
        if revision is None and said.retire_unverified:
            yield (f'- Check the source before relying on this rule (rule.{rule.id}; {said.source_problem()})',)
            continue
        quote = json.dumps(source.quote, ensure_ascii=False)[1:-1]
        label = sources.quote_label(replace(source, quote=quote), holds)
        labels = (label,)
        if holds and source.rids and (revision is not None or said.unverified):
            stored = f'{replace(said, unverified=True).quote_notice()}: "{quote}"'
            labels = (label, stored) if revision is not None else (stored,)
        yield tuple(f'- {rule.text} (rule.{rule.id}; {item})'.translate(OWNER_LINE_BREAKS) for item in labels)


@dataclass(frozen=True)
class OwnerRegion:
    """The generated span's content, or a diagnostic. Moving otherwise unchanged lines is not an edit."""
    text: str = ''
    problem: str = ''
    line: int = field(default=0, compare=False)
    blocked_listing: int = field(default=0, compare=False)


def read_owner_region(text):
    """Read just the owner region for a check or brief. Normalize the document's line endings for comparison."""
    if OWNER_START not in text and OWNER_END not in text:
        return OwnerRegion()
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    bounds, problem, listing = _owner_region_for_docs('AGENTS.md', text)
    if bounds is None or bounds[1] is None:
        return OwnerRegion(problem=problem[1], line=problem[0]) if problem else OwnerRegion()
    start, end = bounds
    body = ''.join(text.splitlines(keepends=True)[start - 1:end])
    return OwnerRegion(body, problem[1] if problem else '', problem[0] if problem else start, listing)


def owner_instruction(cfg, rules, held, *, wordings=()):
    """The region's (advisory, delivered rule ids). Each complete matching row delivers its own rule."""
    if held.problem:
        return (f'AGENTS.md:{held.line}: {held.problem}',
                'correct the owner region in AGENTS.md before running python -m flowguard docs'), ()
    rules = [rule for rule in rules if rule.every_task]
    expected, _ = owner_region(cfg, rules, wordings=wordings)
    live_rows = set(held.text.splitlines()[1:-1])
    delivered = {rule.id for rule, row in zip(rules, expected.splitlines()[2:-1]) if row in live_rows}
    if expected != held.text:
        step = (OWNER_REWRITE if write_guard(cfg.root)(cfg.root / 'AGENTS.md')
                else 'restore a regular AGENTS.md at the project root before running python -m flowguard docs')
        return (OWNER_DRIFT, step), delivered
    return None, delivered


def _unclosed_owner_prefix(text):
    """The lines and first body index of an unclosed owner region with the generated header, or None."""
    if OWNER_START not in text:
        return None
    bounds, _ = _owner_region_bounds(_outside_code(text))
    if bounds is None or bounds[1] is not None:
        return None
    start = bounds[0]
    lines = text.splitlines()
    return (lines, start) if start < len(lines) and lines[start] == OWNER_HEADER else None


def _owner_row_shape(line):
    return line.startswith('- ') and ' (rule.' in line


def _owner_prefix_length(opened, *established):
    lines, start = opened
    matched = 0
    for rows in established:
        length = 0
        for current, known in zip(lines[start:], rows):
            if current not in known or (length and not _owner_row_shape(current)):
                break
            length += 1
        matched = max(matched, length)
    return matched


def _unmatched_owner_row(opened, *established):
    if not opened:
        return False
    lines, start = opened
    following = start + max(1, _owner_prefix_length(opened, *established))
    return following < len(lines) and _owner_row_shape(lines[following])


def _without_known_owner_prefix(opened, original, *established):
    """Blank only consecutive exact matches from an established owner span, keeping all physical line numbers."""
    lines, start = opened
    matched = _owner_prefix_length(opened, *established)
    if not matched:
        return original
    lines[start:start + matched] = [''] * matched
    return '\n'.join(lines)


def _last_closed_owner_span(change):
    """Use the nearest earlier closed span of root AGENTS.md, regardless of today's wording or authority."""
    if change.baseline == ':':
        return ''
    history = git_run(change.cfg.root, 'log', '--first-parent', '--format=%H', change.baseline, '--', 'AGENTS.md')
    for revision in history.stdout.decode('ascii').splitlines():
        if revision == change.baseline:
            continue
        raw = git_blob(change.cfg.root, revision, 'AGENTS.md')
        if raw is not None:
            text, _ = document('AGENTS.md', raw)
            if span := read_owner_region(text).text:
                return span
    return ''


def _owner_prefix_rows(span):
    return tuple((line,) for line in span.splitlines()[1:-1])


def _catalog_owner_prefix_at_baseline(change):
    rows = tuple(_owner_rows(change.cfg, None, revision=change.baseline))
    return ((OWNER_HEADER,), *rows) if rows else ()


def _protect_quoted_owner_markup(change, now, then):
    """Keep proven generated quotes inert on either side of the document comparison."""
    current_open = _unclosed_owner_prefix(now)
    previous_open = _unclosed_owner_prefix(then or '')
    if not (current_open or previous_open):
        return now, then
    previous = (change.held('last closed owner span', lambda: _last_closed_owner_span(change))
                if previous_open else read_owner_region(then or '').text)
    physical = _owner_prefix_rows(previous)
    live = ()
    if current_open:
        from .sources import working_catalog
        generated, _ = owner_region(change.cfg, working_catalog(change).rules.values())
        live = _owner_prefix_rows(generated)
    historical = ()
    if previous_open and change.baseline != ':' and (
            _unmatched_owner_row(previous_open, physical) or _unmatched_owner_row(current_open, physical, live)):
        historical = change.held('baseline catalog owner prefix', lambda: _catalog_owner_prefix_at_baseline(change))
    if previous_open:
        then = _without_known_owner_prefix(previous_open, then, physical, historical)
    if current_open:
        now = _without_known_owner_prefix(current_open, now, physical, historical, live)
    return now, then


def replace_owner_region(text, region, bounds):
    """Replace the owner region where it stands, or put a new one before the shared rules block."""
    if bounds is None and not region:
        return text, 0
    lines = text.splitlines(keepends=True)
    if bounds is not None:
        start, end = bounds
        lines[start - 1:end] = [region]
        return ''.join(lines), start
    start = next((index for index, line in enumerate(_outside_code(text)) if RULES_START.match(line)), len(lines))
    prefix = ''.join(lines[:start])
    if prefix and not prefix.endswith(('\n', '\r')):
        prefix += line_ending(region)
    return prefix + region + ''.join(lines[start:]), start + 1


def line_ending(text):
    return '\r\n' if '\r\n' in text else '\n'


def write_guard(root):
    """Validate write targets without following an alias, including Git's plain-text Windows symlinks."""
    recorded = set()
    if git_common_directory(root) is not None:
        rows = git_run(root, 'ls-files', '--stage', '-z').stdout.split(b'\0')
        recorded = {os.path.normcase(os.fsdecode(row.partition(b'\t')[2])) for row in rows if row.startswith(b'120000 ')}

    def can_write(path, *, directory=False):
        if not path.is_relative_to(root):
            return False
        relative = path.relative_to(root)
        if any(os.path.normcase(part) in ('..', '.git') for part in relative.parts):
            return False
        folders = (*reversed(relative.parents), relative)
        for prefix in folders[1:]:
            if os.path.normcase(prefix.as_posix()) in recorded:
                return False
            entry = root / prefix
            if os.path.lexists(entry):
                info = entry.lstat()
                valid = stat.S_ISDIR(info.st_mode) if directory or prefix != relative else stat.S_ISREG(info.st_mode)
                if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                    return False  # Writing this inode can change another file, even an archived request.
                if not valid or getattr(info, 'st_reparse_tag', 0):
                    return False
        return True
    return can_write


def require_write_path(root, path, can_write, *, directory=False):
    if not can_write(path, directory=directory):
        name = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        raise ValueError(f'{name}: cannot write through a link or outside the project')


def cache_write_paths(cfg, can_write):
    """The disposable paths init/docs may open for writing, including SQLite's sidecars."""
    for name in ('.gitignore', 'map.sqlite', 'task.sqlite'):
        require_write_path(cfg.root, cfg.cache / name, can_write)
        if name.endswith('.sqlite'):
            for suffix in ('-journal', '-wal', '-shm'):
                require_write_path(cfg.root, cfg.cache / (name + suffix), can_write)


def _archived_words(name):
    return f'/{REQUEST_DIR.as_posix()}/' in f'/{name.casefold()}/'


def _protected_document(name):
    path = PurePosixPath(name.casefold())
    return (_archived_words(name)
            or path.name in {'claude.md', 'claude.local.md', 'gemini.md', 'agents.override.md', 'copilot-instructions.md'}
            or any(parts == ('.github', 'instructions') for parts in zip(path.parts, path.parts[1:])))


def _document_destination(root, name, can_write):
    if _protected_document(name):
        return None
    path = root / name
    if can_write(path):
        return path
    if name.casefold() == 'agents.md' or not can_write(path.parent, directory=True):
        return None
    visited = set()
    while path.is_symlink() and path not in visited:
        visited.add(path)
        linked = path.parent / path.readlink()
        if linked == root or not linked.is_relative_to(root) or _protected_document(linked.relative_to(root).as_posix()):
            return None
        # Resolve each prefix physically. A '..' after a link goes up from the link's target, and checking only the
        # final name would miss a detour through a protected directory or an excursion outside the project.
        for parent in reversed(linked.relative_to(root).parents):
            directory = Path(os.path.realpath(root / parent))
            if (_protected_document(parent.as_posix()) or not can_write(directory, directory=True)
                    or _protected_document(directory.relative_to(root).as_posix())):
                return None
        path = directory / linked.name
        relative = path.relative_to(root).as_posix()
        if relative.casefold() == 'agents.md' or _protected_document(relative):
            return None
    return path if can_write(path) else None


def document(name, data):
    """(text, problem) of a Markdown document's bytes as FlowGuard reads them, through the one reader of project
    documents (`map.common.document_text`: a BOM selects UTF-8 or UTF-16, else UTF-8), with LF newlines; ('', problem)
    when the bytes are no such text, the problem naming the file and the decoder's error."""
    decoded, problem = document_text(name, data)
    return (decoded[0].replace('\r\n', '\n').replace('\r', '\n'), '') if decoded else ('', problem)


def documents(root, *, eligible=None, references=False, first=False):
    """The Markdown files of the project (`map.common.git_files`: in Git tracked or not, Git's ignore rules applied;
    outside Git the map's own folder walk) that hold a marker, as `document` reads them; one whose bytes are no UTF-8
    or UTF-16 text is listed when its bytes spell a marker, so that its reader reports why it cannot be read."""
    found = []
    for name in sorted(name for name in git_files(root) if name.endswith('.md') and (eligible is None or eligible(name))):
        path = root / name
        if path.is_file() and (resolved := path.resolve()).is_relative_to(root):
            # A request can quote document instructions. Their text is evidence, never live markup.
            if _archived_words(name) or (resolved != path and _archived_words(resolved.relative_to(root).as_posix())):
                continue
            if references:
                with path.open('rb') as source:
                    prefix = source.read(max(map(len, _REFERENCE_PREFIXES)))
                    if not prefix.startswith(_REFERENCE_PREFIXES):
                        continue
                    data = prefix + source.read()
            else:
                data = path.read_bytes()
            text, problem = document(name, data)
            marked = 'flowguard:' in text or problem and b'flowguard:' in data
            if marked and (not references or _reference(text)):
                found.append(name)
                if first:
                    break
    return found


def _marker_start(lines, plain, index):
    start = index + 1
    while start < len(lines) and (not (lines[start] or '').strip()
                                 or MARKER.search(plain[start]) and not MARKER.sub('', plain[start]).strip()):
        start += 1
    return start


def markers(text, *, document=''):
    """[(site, line, span)] of the `about` markers of a document's text: `span` is the text the marker describes, the
    lines after it to the next marker or heading; when a heading follows the marker, that heading's section, to the
    next heading of its level or above. Markers stacked above one text, on lines of their own, all describe that text:
    a checked-in generated file's line marked with its producer and each input file (PEMEL23-11), where 5.0.1 gave
    each marker but the last no text, so that a change to its site named it even when the line was rewritten. A marker
    or heading inside code or a quote in the shared owner region is none."""
    lines, plain = _markup(text, document)
    found = []
    for index, line in enumerate(plain):
        match = MARKER.search(line)
        if not match:
            continue
        start = _marker_start(lines, plain, index)
        heading = HEADING.match(plain[start]) if start < len(lines) else None
        end = start + 1 if heading else start
        while end < len(lines) and not MARKER.search(plain[end]):
            other = HEADING.match(plain[end])
            if other and (not heading or len(other[1]) <= len(heading[1])):
                break
            end += 1
        found.append((match[1], index + 1, '\n'.join(line for line in lines[start:end] if line is not None).strip()))
    return found


# Reference notes are deliberately opt-in. The source location is evidence of a declaration,
# never a live database query or proof that the project should implement a sentence.
REFERENCE = '<!-- flowguard: reference -->'
_REFERENCE_PREFIXES = (REFERENCE.encode(), *(bom + REFERENCE.encode(encoding) for bom, encoding in TEXT_BOMS))
REFERENCE_STEP = ("do not change the code to match this text without the owner's yes; "
                  "correct the text when the code is the intended state")
_FIELD = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?')
_NUMBER = r'-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'
_INTERVAL = re.compile(rf'({_NUMBER})\s*(?:\.\.|[-–—~]|to|至)\s*({_NUMBER})')
_BRACKETS = re.compile(rf'([\[(])\s*({_NUMBER})\s*,\s*({_NUMBER})\s*([\])])')
_ACTIONS = ('Cascade', 'SetNull', 'Restrict', 'NoAction', 'SetDefault')
_HEADINGS = {'field': 'field', 'column': 'field', '字段': 'field', '列': 'field',
             'table': 'table', '表': 'table', 'model': 'table', '模型': 'table',
             'range': 'range', '范围': 'range', '取值范围': 'range',
             'values': 'values', 'allowed values': 'values', '可选值': 'values', '取值': 'values',
             'on delete': 'ON DELETE', 'ondelete': 'ON DELETE', '删除行为': 'ON DELETE'}


def _reference(text):
    return text.startswith(REFERENCE) and text.partition('\n')[0].rstrip() == REFERENCE


def _reference_declarations(graph):
    """One index for all opted-in files. Conflicting declarations give no single answer."""
    from ..structure.readers import prisma, sql

    schemas = [s for s in graph.schemas() if not is_test_file(s['file']) and not graph.archived(s['file'])]
    active = graph.prisma_schemas_in_use() - graph.prisma_schemas_guessed()
    facts, short, aliases = {}, {}, {}

    def add(kind, key, value, where):
        if kind == 'values' and not all(isinstance(v, str) and re.fullmatch(r'[-\w]+', v) for v in value):
            return
        facts.setdefault((kind, key), {})[value] = where

    for schema in prisma.schema_folders(schemas):
        if schema['errors'] or not active.issuperset(schema['files']):
            continue
        enums = {}
        for item in schema['enums']:
            if members := item.get('review_members'):
                names, codes = (tuple(sorted(group)) for group in zip(*members))
                enums[item['name']] = names, codes
                add('values', item['name'], names, f'{item["file"]}:{item["line"]}')
        models = {model['name'] for model in schema['models']}
        for model in schema['models']:
            file, name, table = model['file'], model['name'], model['table']
            fields = {f['name']: f for f in model['fields']}
            declared = f'{file}:{model["line"]}'
            columns = frozenset(f['column'] for f in fields.values() if prisma.is_column(f, models))
            if name != table:
                add('columns', name, frozenset(fields), declared)
            add('columns', table, columns if name != table else columns.union(fields), declared)
            for field, row in fields.items():
                where = f'{file}:{row["line"]}'
                key, column = f'{name}.{field}', f'{table}.{row["column"]}'
                aliases.setdefault(key, set()).add(column)
                if row['type'] in enums:
                    names, codes = enums[row['type']]
                    if names != codes:
                        add('values', key, names, where)
                    add('values', column, codes, where)
                if row.get('on_delete'):
                    for child in [field, *(row.get('relation') or {}).get('fields', ())]:
                        if child in fields:
                            add('ON DELETE', f'{table}.{fields[child]["column"]}', row['on_delete'], where)
    for description in sql.describe(schemas, reference=True):
        if description['partial']:
            continue
        for table in description['tables'].values():
            if table['columns'] is None:
                continue
            name = table['name']
            add('columns', name, frozenset(table['columns'].values()), f'{table["file"]}:{table["line"]}')
            for rule in table['reference_checks']:
                if not (column := table['columns'].get(rule['column'].casefold())):
                    continue
                field, where = f'{name}.{column}', f'{rule["file"]}:{rule["line"]}'
                if 'values' in rule:
                    add('values', field, tuple(sorted(rule['values'])), where)
                elif 'low' in rule and 'high' in rule:
                    add('range', field, (rule['low'], rule['high'], rule['low_inclusive'], rule['high_inclusive']), where)
    for row in graph.declarations():
        if (not is_test_file(row['file']) and not graph.archived(row['file'])
                and all(isinstance(v, str) for v in row['values'])):
            add('values', row['name'], tuple(sorted(row['values'])), f'{row["file"]}:{row["line"]}')
    for (kind, table), answers in facts.items():
        if kind == 'columns':
            for field in set().union(*answers):
                key = f'{table}.{field}'
                short.setdefault(field, set()).add(key)
    return facts, short, aliases


def _reference_difference(change, field, kind, written):
    from decimal import Decimal
    facts, short, aliases = change.held('reference declarations', lambda: _reference_declarations(change.graph))
    if kind == 'columns':
        table, dot, column = field.partition('.')
        if not dot:
            return ''
        field = table
    else:
        if (kind, field) not in facts and len(short.get(field, ())) == 1:
            field, = short[field]
        if field in aliases:
            if len(aliases[field]) != 1:
                return ''
            column, = aliases[field]
            if kind != 'values' or (kind, field) not in facts:
                field = column
    answers = facts.get((kind, field), {})
    if len(answers) != 1:
        return ''
    (value, where), = answers.items()
    if kind == 'columns':
        if column.casefold() in {item.casefold() for item in value}:
            return ''
        return f'column not listed at {where}'
    if kind == 'range':
        if match := _INTERVAL.fullmatch(written):
            low, high = match.groups()
            left = right = True
        elif match := _BRACKETS.fullmatch(written):
            low, high, left, right = match[2], match[3], match[1] == '[', match[4] == ']'
        else:
            return ''
        a, b, inclusive, closed = value
        if (Decimal(a), Decimal(b), inclusive, closed) == (Decimal(low), Decimal(high), left, right):
            return ''
        actual = f'{"[" if inclusive else "("}{a}, {b}{"]" if closed else ")"}'
    elif kind == 'values':
        members = re.split(r'\s*[,，/|、]\s*', written)
        if len(members) < 2 or not all(re.fullmatch(r'[-\w]+', item) for item in members):
            return ''
        if set(members) == set(value):
            return ''
        actual = ', '.join(value)
    else:
        action = written.replace(' ', '').casefold()
        if action not in {word.casefold() for word in _ACTIONS} or action == value.casefold():
            return ''
        actual = value
    return f'{kind} {written}, declaration {actual} at {where}'


def _removed_reference_names(change):
    """Require a former declaration and no remaining declaration with this spelling."""
    files = change.baseline_paths() if change.baseline else ()
    if not files:
        return set()
    graph = change.graph
    if graph.con.execute("SELECT 1 FROM file WHERE parse_error != '' LIMIT 1").fetchone():
        return set()
    lost = set()
    for file in files:
        if not is_test_file(file) and not graph.archived(file):
            for node in change.old_part(file, 'nodes') or ():
                lost.update((node['qual'], node['qual'].rpartition('.')[2]))
    if lost:
        for qual, short in graph.con.execute("SELECT qual,short FROM node WHERE kind NOT IN ('module','missing')"):
            lost.difference_update((qual, short))
        for _, _, data in graph._kinds('assignments.fields', 'assignments.member_dispatch', 'exports'):
            lost.difference_update(field.rpartition(':')[2] for field in data.get('assignments.fields', ()) if field)
            lost.difference_update(data.get('assignments.member_dispatch', {}).get('declarations', ()))
            lost.difference_update(data.get('exports', ()))
    return lost


def _reference_claims(line, headers):
    """Accept labelled Markdown table columns and simple inline field declarations only."""
    if headers:
        cells = [c.strip().replace('`', '') for c in line.strip().strip('|').split('|')]
        if len(cells) == len(headers):
            row = dict(zip(headers, cells))
            field = row.get('field', '')
            if row.get('table'):
                field = row['table'] + '.' + field
            if _FIELD.fullmatch(field):
                yield field, 'columns', ''
                for kind in ('range', 'values', 'ON DELETE'):
                    if row.get(kind):
                        yield field, kind, row[kind]
        return
    if m := re.fullmatch(r'\s*(?:[-*] )?`(\w+(?:\.\w+)?)`\s*[:：]?\s*(.+?)\.?\s*', line):
        tail = m[2].replace('`', '')
        for heading, kind in _HEADINGS.items():
            if kind not in ('field', 'table') and tail.casefold().startswith(heading):
                yield m[1], kind, tail[len(heading):].lstrip(' :：=')
                return
        if _INTERVAL.fullmatch(tail) or _BRACKETS.fullmatch(tail):
            yield m[1], 'range', tail


def _reference_path(change, value, relative_to):
    """Consult the project inventory. Never stat or follow the path supplied by the text."""
    from ..map.inventory import list_files
    from ..structure import store

    if not re.fullmatch(r'(?:[\w.-]+/)*[\w.-]+\.\w+', value) or '..' in value.split('/'):
        return False
    path = (PurePosixPath(relative_to).parent / value).as_posix()
    root = change.graph.root
    patterns = change.held('reference exclusions', lambda: store.ignored(root))
    if store.matches_any(path, patterns):
        return False
    return path not in change.held('reference files', lambda: set(list_files(root)))


def _reference_notes(change, name, text):
    """Line-numbered differences for explicit reference documents, shared by show and the inventory."""
    if not _reference(text):
        return
    document_name = _markup_document(change.graph.root, name, text)
    visible, _ = _markup(text, document_name)
    excluded = {i for _, _, _, start, end, _ in regions(text, document=document_name)
                for i in range(start, end if end is not None else len(visible))}
    headers = ()
    sample_free = '\n'.join(raw if visible[i] is not None and i not in excluded else ''
                            for i, raw in enumerate(_outside_fences(text)))
    lines = re.sub(r'<!--.*?(?:-->|\Z)', lambda m: '\n' * m[0].count('\n'), sample_free, flags=re.S).split('\n')
    for i, raw in enumerate(lines):
        if raw.startswith(('    ', '\t')) or raw.lstrip().startswith('>'):
            headers = ()
            continue
        line = raw.strip()
        if not line.startswith('|'):
            headers = ()
        elif i+1 < len(lines) and re.fullmatch(r'\s*\|(?:\s*:?-+:?\s*\|)+\s*', lines[i+1]):
            headers = [_HEADINGS.get(c.strip().casefold()) for c in line.strip('|').split('|')]
            continue
        for field, kind, written in _reference_claims(line, headers):
            if difference := _reference_difference(change, field, kind, written):
                yield i+1, f'{field}: {difference}'
        for match in re.finditer(r'`([^`]+)`|\[[^\]]*\]\(([^)]+)\)', line):
            value = match[1] or match[2].partition('#')[0]
            if match[2] or '/' in value:
                if _reference_path(change, value, name if match[2] else ''):
                    yield i+1, f'{value} missing from the project file list'
            elif match[1] and _FIELD.fullmatch(symbol := value.removesuffix('()')):
                if symbol in change.held('removed reference names', lambda: _removed_reference_names(change)):
                    yield i+1, f'{symbol} declaration removed since the task start'


def _revised_decisions(change, rules):
    """Match exact sites. A writer of a field is not a pointer to that field's description."""
    from .sources import catalog

    if not rules or not change.baseline:
        return {}
    prior = catalog(change.cfg, change.baseline).rules
    revised = {}
    for words in rules:
        rule = words.rule
        old = prior.get(rule.id)
        if words.holds and old and (old.text, old.source) != (rule.text, rule.source):
            for site in rule.sites:
                revised.setdefault(site, set()).add(f'rule.{rule.id}')
    return revised


def findings(change, touched, *, everything=False, rules=()):
    """Report each unchanged `about` marker if its site was edited (including comments) or an existing rule
    with a valid source at that site changed text or source. A new broken marker is red. An unresolved marker
    gets an impact line when touched. A generated region that is out of date, or that cannot be written
    while its marker is older than this change, is an `impact` line when this change edits a file it is generated from
    (`_generated_from`) or the region or its marker itself (`everything`: every one); one this change writes that
    cannot be written is red. Each is counted in `stats['stale_regions']`, those that cannot be written also in
    `stats['unwritable_regions']`, for the session brief (R99). Without a baseline nothing is compared, and no region
    is counted. Owner instruction drift is reported separately and never fails a check."""
    from .owners import Findings
    from .signals import Line
    from .sources import _input, catalog, site_resolver, working_catalog
    found = Findings(stats=dict(stale_regions=0, unwritable_regions=0))
    graph, resolve, linked = change.graph, None, None       # both read once, when a marker needs them
    neighbours = []
    revised = _revised_decisions(change, rules)
    saw_agents = False
    for name in documents(graph.root, references=not change.baseline):
        agents = os.path.normcase(name) == os.path.normcase('AGENTS.md')
        saw_agents |= agents
        old = graph._baseline_bytes(change.baseline, name) if change.baseline else None
        then = document(name, old)[0] if old is not None else None
        now, unread = document(name, (graph.root / name).read_bytes())
        for number, (line, detail) in enumerate(_reference_notes(change, name, now)):
            found.stats['references'] = found.stats.get('references', 0) + 1
            if everything:
                place = f'{name}:{line}'
                found.lines.append(Line('impact', f'docs:reference:{place}:{number}', '', f'{place} reference: {detail}',
                                        REFERENCE_STEP, (place,), ()))
        if not change.baseline:
            continue
        if unread:
            if everything or name in change.files:
                found.lines.append(Line('impact', f'docs:{name}', '', unread, 'save it as UTF-8 for its markers to be read',
                                        (name,), ()))
            continue
        held = read_owner_region(now) if agents else OwnerRegion()
        if agents:
            _owner_region_finding(found, change, held, then or '', everything=everything)
        subject = _markup_document(graph.root, name, now, then or '')
        if os.path.normcase(subject) == os.path.normcase('AGENTS.md'):
            now, then = _protect_quoted_owner_markup(change, now, then)
        before = {(site, span) for site, _, span in markers(then, document=subject)} if then is not None else set()
        sites_then = {site for site, _ in before}
        for site, line, span in markers(now, document=subject):
            place = f'{name}:{line}'
            if not span:
                found.issues.append(_input(f'docs:{place}', 'document', place, [NO_TEXT.format(place=place)],
                                           TEXT_STEP, [name]))
                continue
            path = site.rpartition(':')[0] or site
            if ':' not in site:             # a file's or a folder's path alone: the text is that module's contract
                nodes, files = set(), module_files(graph, site)
                problem = '' if files else (f'site {site}: no mapped file in this folder' if site.endswith('/')
                                            else f'site {site}: no such file in this repository')
            else:
                if resolve is None:
                    resolve = site_resolver(graph, change)
                nodes, files, problem = resolve(site)
            if problem:
                if site not in sites_then:          # this change wrote the marker
                    step = (f'the marker at {place} needs an exact member name'
                            if 'member of that name' in problem or 'members of that name:' in problem else
                            f'name one function, constant or Model.field, a file or a folder (path/), in the marker at {place}')
                    found.issues.append(_input(f'docs:{place}', f'about {site}', place, [problem], step, [name]))
                elif everything or path in change.baseline_paths():
                    found.lines.append(Line('impact', f'docs:{place}', '', f'{place} describes {site}, which names nothing now',
                                            'update that text and its marker, or remove them', (place,), (problem,)))
                continue
            edited = bool(nodes & touched) or bool(files & change.files)
            if edited and (site, span) in before:
                found.lines.append(Line('impact', f'docs:{place}', '', f'{place} describes {site}, which this change edits',
                                        REVIEW, (place,), ()))
            elif site in revised and (site, span) in before:
                names = ', '.join(sorted(revised[site]))
                message = f'{place} describes {site}, but {names} changed'
                found.lines.append(Line('impact', f'docs:{place}', '', message, REVIEW, (place,), ()))
            elif ':' not in site and (site, span) in before:
                if linked is None:
                    linked = _linked(graph, touched)
                links = [(other, how, node) for other, (how, node, path) in linked.items() if path in files]
                if links:
                    other, _, node = links[0]
                    caller_file, _, caller = _site_of(graph, other).rpartition(':')
                    _, _, edited = _site_of(graph, node).rpartition(':')
                    message = f'{caller} of {caller_file}, which {place} describes, calls {edited} (edited)'
                    detail = tuple(f'{_site_of(graph, other)} calls {_site_of(graph, node)} (edited)'
                                   for other, _, node in links)
                    neighbours.append(Line('impact', f'docs:neighbour:{place}', '', message,
                                           REVIEW, (place, caller_file), detail))
        old_regions = regions(then, document=subject) if then is not None else []
        regions_then = {(kind, argument) for kind, argument, *_ in old_regions}
        kept = {(kind, argument, body) for kind, argument, _, _, _, body in old_regions}     # as the baseline has them
        for line, kind, argument, body, problem in stale(graph, name, now):
            place = f'{name}:{line}'
            found.stats['stale_regions'] += 1
            found.stats['unwritable_regions'] += bool(problem)
            if problem and (kind, argument) not in regions_then:      # this change wrote the region
                found.issues.append(_input(f'docs:{place}', f'generate {kind} {argument}', place, [problem],
                                           f'correct the marker at {place}', [name]))
            elif not (everything or (kind, argument, body) not in kept or _generated_from(change, kind, argument)):
                continue            # as an earlier change left it, from sources this change leaves alone (R99)
            elif problem:
                found.lines.append(Line('impact', f'docs:{place}', '', f'{place} generate {kind} {argument} cannot be written',
                                        'correct its marker or remove the region', (place,), (problem,)))
            else:
                step = ('move the owner region outside this listing before running python -m flowguard docs'
                        if line == held.blocked_listing else 'python -m flowguard docs rewrites it')
                found.lines.append(Line('impact', f'docs:{place}', '', f'{place} generate {kind} {argument} is out of date',
                                        step, (place,), ()))
    if change.baseline and not saw_agents and (everything or any(rule.every_task for found_catalog in
                                            (working_catalog(change), catalog(change.cfg, change.baseline))
                                            for rule in found_catalog.rules.values())):
        _owner_region_outside_documents(found, change, everything=everything)
    found.lines.extend(neighbours)
    return found


def _owner_region_outside_documents(found, change, *, everything):
    """Read root instructions even when the Git-scoped Markdown list omits them."""
    path = change.cfg.root / 'AGENTS.md'
    now = ''
    if path.is_file() and path.resolve().is_relative_to(change.cfg.root):
        now, problem = document(path.name, path.read_bytes())
        if problem:
            return
    # An ignored file without a known revision has no evidence of a region edit against this task's baseline.
    then = now
    if path.name in change.baseline_paths():
        old = change.graph._baseline_bytes(change.baseline, path.name)
        then = document(path.name, old)[0] if old is not None else ''
    _owner_region_finding(found, change, read_owner_region(now), then, everything=everything)


def _owner_region_finding(found, change, held, then, *, everything):
    from .signals import Line
    from .sources import catalog, working_catalog

    current = working_catalog(change)
    rules = current.rules.values()
    if not (held.text or held.problem or any(rule.every_task for rule in rules)):
        return
    edited = held != read_owner_region(then) or current.rule_bytes != catalog(change.cfg, change.baseline).rule_bytes
    if edited or everything:
        notice, _ = owner_instruction(change.cfg, rules, held)
        if not notice:
            return
        message, step = notice
        text = f'{OWNER_INSTRUCTIONS}: {message}'
        found.lines.append(Line('impact' if edited else 'before', OWNER_INSTRUCTIONS, text=text, step=step,
                                places=(f'AGENTS.md:{held.line}' if held.line else 'AGENTS.md',)))


def _generated_from(change, kind, argument):
    """Whether this change edits, adds or removes what a region of `kind` is generated from (`generated`): for
    `functions` and `constants` the file the argument names; for `fields` and `values` the declaration facts of the
    model or the set, read per file from the map at the baseline and now, which must differ: for `fields` the model's
    fields with their types and columns in a Prisma schema, for `values` what a file outside tests and archives
    declares of the set (`_declaration`: a JS/TS set's members, a Prisma enum's, the Prisma field's type and column
    or a JS/TS member's type of `Model.field`, a SQL CHECK's set on its column). A comment or any other edit of a file
    that declares the set changes nothing of it, and a file that merely holds the set's or the field's name declares
    nothing."""
    paths = change.baseline_paths()
    if kind in ('functions', 'constants'):
        return argument in paths
    if kind not in ('fields', 'values'):
        return False
    graph = change.graph
    kinds = ('language', 'schema', 'value_sets', 'typed_fields')
    now = {path: facts for path, _, facts in graph._kinds(*kinds)}
    records = {path: (change.old_record(path, kinds), now.get(path)) for path in sorted(paths)
               if change.module(path) is not None}
    if kind == 'fields':
        def fields(facts):
            return [[(column['name'], column['type'], column['list'], column['optional'], column['column'])
                     for column in item['fields']] for item in ((facts or {}).get('schema') or {}).get('models', ())
                    if item['name'] == argument]
        return any(fields(then) != fields(current) for path, (then, current) in records.items() if path.endswith('.prisma'))
    read = [pair for path, pair in records.items() if not is_test_file(path) and not graph.archived(path)]
    names, enums = _set_names(graph, argument, [facts for pair in read for facts in pair if facts])
    return any(_declaration(graph, then, argument, names, enums) != _declaration(graph, current, argument, names, enums)
               for then, current in read)


def _set_names(graph, argument, extra):
    """(JS/TS set names, Prisma enum names) a `values ARGUMENT` set is read through, now or in the fact records `extra`
    (changed files at the baseline): for `Model.field` the sets its JS/TS members name (`typed_fields`, an alias such
    as `granularity: Granularity`) and the enums its Prisma fields are typed with; for another name that name; then
    the sets each JS/TS alias of one of them names, `(typeof GRANULARITIES)[number]`, as `MapHandle._ts_values`
    follows them."""
    model, dot, field = argument.partition('.')
    names, enums = set(), set()
    if dot and field and '.' not in field:
        records = [facts for _, _, facts in graph._kinds('typed_fields')] + list(extra)
        names = {row['of'] for facts in records for row in facts.get('typed_fields') or ()
                 if row['container'] == model and row['field'] == field and row['kind'] == 'alias'}
        schemas = [schema for schema in graph.schemas() if schema.get('kind') == 'prisma'] + \
            [facts['schema'] for facts in extra if (facts.get('schema') or {}).get('kind') == 'prisma']
        enums = {column['type'] for schema in schemas for item in schema.get('models', ()) if item['name'] == model
                 for column in item.get('fields', ()) if column['name'] == field}
    else:
        names, enums = {argument}, {argument}
    rows = [row for found in graph._ts_sets().values() for row in found] + \
        [row for facts in extra for row in facts.get('value_sets') or ()]
    while True:
        more = {row['of'] for row in rows if row['kind'] == 'alias' and row['name'] in names} - names
        if not more:
            return names, enums
        names |= more


def _declaration(graph, facts, argument, names, enums):
    """What one file's fact record (now or at the baseline; None when the file does not exist then) declares of the
    set a `values ARGUMENT` region is written from, without positions: the JS/TS sets of one of `names` (`_set_names`)
    with their kind, members and the set an alias names, the Prisma enums of one of `enums` with their members and,
    for `Model.field`, the JS/TS members of that type and field with their types, the field in a Prisma model with
    its type and column (through which a CHECK's set is read) and the set of each SQL CHECK on its column. Empty when
    the file declares nothing of it."""
    if not facts:
        return []
    found = [('set', row['name'], row['kind'], row.get('values'), row.get('members'), row.get('of'))
             for row in facts.get('value_sets') or () if row['name'] in names]
    schema = facts.get('schema') or {}
    found += [('enum', enum['name'], [member['name'] for member in enum['fields']])
              for enum in schema.get('enums', ()) if enum['name'] in enums]
    model, dot, field = argument.partition('.')
    if not (dot and field and '.' not in field):
        return found
    found += [('member', row['container'], row['field'], row['kind'], row.get('values'), row.get('of'))
              for row in facts.get('typed_fields') or () if row['container'] == model and row['field'] == field]
    if schema.get('kind') == 'prisma':
        return found + [('field', item['name'], column['name'], column['type'], column['column'])
                        for item in schema.get('models', ()) if item['name'] == model
                        for column in item.get('fields', ()) if column['name'] == field]
    models = graph._models()
    for item in [*schema.get('tables', ()), *schema.get('changes', ())]:
        table = item.get('name') or item['table']
        owner = models.table_model(table)
        for check in item.get('checks', ()):
            column = models.column_field(owner, check['column']) if owner == model else None
            if column is not None and column['name'] == field:
                found.append(('check', table, check['column'], check['values']))
    return found


# ---- modules: their contracts and connections (R98) ---------------------------------------------------------------

def module_files(graph, site):
    """The files a module site covers: a file's path, that file when it exists (an `about` marker may describe a file
    the map does not read, `docker-compose.yml`); a folder's (`path/`), every mapped file under it. Empty when there
    is none."""
    path = graph.root / site
    if not site or any(part in ('', '.', '..') for part in site.rstrip('/').split('/')) \
            or not path.resolve().is_relative_to(graph.root):
        return set()
    if site.endswith('/'):
        return {path for (path,) in graph.con.execute('SELECT path FROM file') if path.startswith(site)}
    return {site} if path.is_file() else set()


def _file_of(graph, node):
    row = graph.con.execute('SELECT file FROM node WHERE id = ?', (node,)).fetchone()
    return row[0] if row else ''


def _site_of(graph, node):
    """A function node as `path:qual`, the way a site names it."""
    row = graph.con.execute('SELECT file, qual FROM node WHERE id = ?', (node,)).fetchone()
    return f'{row[0]}:{row[1]}' if row else node


def _linked(graph, touched):
    """{function of another file: (how, edited function, its file)} for the functions this change edits (`touched`): the
    functions of other files that call one ('calls'), by the calls the map
    resolved (`MapHandle.resolved_calls`: a call matched by its name alone connects nothing), first edited function
    by id."""
    if not touched:
        return {}
    _, callers = graph.resolved_calls()
    linked = {}
    for node in sorted(touched):
        home = _file_of(graph, node)
        for other in sorted(callers.get(node, ())):
            path = _file_of(graph, other)
            if other not in touched and path not in ('', home):
                linked.setdefault(other, ('calls', node, path))
    return linked


def _headings(text, marked, document):
    """(heading line, heading text, site) for sections with an about marker."""
    lines, plain = _markup(text, document)
    headings = {index: match for index, value in enumerate(plain) if (match := HEADING.match(value))}
    for site, line, _ in marked:
        start = _marker_start(lines, plain, line - 1)
        index = start if start in headings else max((i for i in headings if i < line), default=-1)
        if index >= 0:
            title = MARKER.sub('', lines[index][headings[index].end():]).strip()
            yield index + 1, re.sub(r'\s+#+$', '', title), site


def _marks(graph):
    """Document markers, generated regions, read problems and marked headings, read once per map view."""
    if 'document_marks' not in graph._derived:
        found, generating, unread, headings = [], [], [], []
        for name in documents(graph.root):
            text, problem = document(name, (graph.root / name).read_bytes())
            if problem:
                unread.append(f'{problem}; its about markers are not read')
            subject = _markup_document(graph.root, name, text)
            marked = [(site, line, span) for site, line, span in markers(text, document=subject) if span]
            found.extend((name, line, site) for site, line, _ in marked)
            generating.extend((name, line, kind, argument) for kind, argument, line, *_ in regions(text, document=subject))
            headings.extend((name, line, title, site) for line, title, site in _headings(text, marked, subject))
        graph._derived['document_marks'] = found, generating, unread, headings
    return graph._derived['document_marks']


def heading_lines(graph, query):
    """Search the headings that carry an about marker, apart from document prose."""
    from .sources import site_resolver
    words = set(re.findall(r'[^\W_]+', query.casefold()))
    if not words:
        return []
    _, _, _, headings = _marks(graph)
    resolve, lines = None, []
    for file, line, title, site in dict.fromkeys(headings):
        if not words <= set(re.findall(r'[^\W_]+', title.casefold())):
            continue
        if ':' in site:
            resolve = resolve or site_resolver(graph)
            if resolve(site)[2]:
                continue
        elif not module_files(graph, site):
            continue
        lines.append(f'{file}:{line} {title!r} describes {site}')
    return lines


def described_by(graph, places, models=()):
    """`show NAME` of a function, method, constant or Model.field (5.0 gate: Planning Tool's `show
    resolveFullPspNumber` did not say that a text describes it): `described by DOC:LINE (about SITE)` for each about
    marker whose site names one of `places`, [(file, names, node)]: that file, a folder holding it, or `file:name` for
    one of its names that the one reading of a site (`sources.site_resolver`, as `check --static` reads the marker)
    resolves without a problem, to that node when the place has one (GA-0: a marker `capacity.service.ts:getUtilization`,
    which names nothing because the method is `capacityService.getUtilization`, describes nothing); and `described by
    DOC:LINE (generate KIND ARG)` for each generated region that lists one (gate-5): a `functions` or `constants` region
    of that file that writes a row of one of its names (`listed`), a `fields` region of one of `models`. In document and
    line order, then a line for each document whose markers cannot be read. Nothing is read when there is no place and
    no model."""
    if not places and not models:
        return []
    from .sources import site_resolver
    found, generating, unread, _ = _marks(graph)
    resolve, rows, lines = None, {}, []
    for name, line, site in found:
        path, colon, symbol = site.rpartition(':')
        if colon:
            hits = [node for file, names, node in places if path == file and symbol in names]
            if not hits:
                continue
            resolve = resolve or site_resolver(graph)
            nodes, _, problem = resolve(site)
            if problem or not any(node is None or node in nodes for node in hits):
                continue
        elif not any(site == file or site.endswith('/') and file.startswith(site) for file, _, _ in places):
            continue
        lines.append((name, line, f'about {site}'))
    for name, line, kind, argument in generating:
        if kind == 'fields' and argument in models or kind in ('functions', 'constants') and any(
                file == argument and names & rows.setdefault((kind, file), listed(graph, kind, file))
                for file, names, _ in places):
            lines.append((name, line, f'generate {kind} {argument}'))
    order = {name: index for index, name in enumerate(dict.fromkeys(item[0] for item in [*found, *generating]))}
    lines.sort(key=lambda item: (order[item[0]], item[1]))
    return list(dict.fromkeys(f'described by {name}:{line} ({what})' for name, line, what in lines)) + unread


def module_lines(graph, site, *, full=False, cfg=None):
    """`show PATH` of an existing file or folder (R98), as (its first line, the texts that describe it, the rest):
    `described by DOC:LINE (about SITE)` for each marker whose file or folder site covers a file of it, with the site it
    names, and `described by DOC:LINE (generate KIND path)` for each generated region that lists the functions or
    constants of one of its files (gate-5: such a file gets no `described by no text` advice); then each module (file)
    it calls or is called by, with the number of calls and the texts that describe that module (a folder's site named, a
    region's kind: `described by DOC:LINE generate functions`). The calls are those the map resolved
    (`MapHandle.resolved_calls`), from any function of those files, a callback too: `logger.warn(...)` on a `logger`
    imported from the module that defines it counts, a JS/TS member call matched by its name alone (`rows.find`,
    `days.get`) does not. What is no module says so in its first line: a Markdown file is a document (`document
    docs/notes/roles.md`), whose about markers (`DOC:LINE describes SITE`, and whether the site names nothing) and
    generated regions (`DOC:LINE generate KIND ARG` and whether it is up to date) follow; a file the map does not read
    is no source file (`pyproject.toml`); a folder without a file the map reads has none, with the number of Markdown
    documents under it. The repository's root folder `./` holds every mapped file; no about marker names it."""
    if site.endswith('.md'):
        return [f'document {site}'], [], document_lines(graph, site, full=full, cfg=cfg)
    if site.endswith('/'):          # the repository's root folder `./` holds every mapped file
        files = module_files(graph, site) if site != './' else {path for (path,) in graph.con.execute('SELECT path FROM file')}
        if not files:
            count = sum(name.startswith(site) and name.endswith('.md') for name in git_files(graph.root))
            return [f'folder {site}: no source file the map reads'
                    + (f'; {count} Markdown document{"s" * (count != 1)}' if count else '')], [], []
    elif not graph.con.execute('SELECT 1 FROM file WHERE path = ?', (site,)).fetchone():
        from ..structure.readers.registry import language_for
        from ..structure.store import mapped
        if language_for(site) and not mapped(graph.root, [site]):
            return [f'{site} is excluded from the map'], [], []
        return [f'{site}: no source file the map reads, and no Markdown document'], [], []
    else:
        files = {site}
    contracts = {}          # file -> (place, site) of the markers whose file or folder site covers it
    found, generating, unread, _ = _marks(graph)
    for name, line, marked in found:
        if ':' not in marked:
            for path in module_files(graph, marked):
                contracts.setdefault(path, []).append((f'{name}:{line}', marked))
    for name, line, kind, argument in generating:      # gate-5: a region that lists a file's functions or constants
        if kind in ('functions', 'constants'):
            contracts.setdefault(argument, []).append((f'{name}:{line}', f'generate {kind} {argument}'))
    functions = graph.functions()
    mine = [node for node, item in functions.items() if item['file'] in files]       # a callback's calls count too
    test_files = {file for file, in graph.con.execute('SELECT path FROM file WHERE is_test = 1')}
    named = sum('<' not in functions[node]['qual'] and functions[node]['file'] not in test_files for node in mine)
    down, up = graph.resolved_calls()
    outward, inward = {}, {}
    for node in mine:
        for others, into in ((down.get(node, ()), outward), (up.get(node, ()), inward)):
            for other in others:
                path = functions[other]['file'] if other in functions else ''
                if path and path not in files:
                    into[path] = into.get(path, 0) + 1
    def described(path):            # a folder's text says which folder it describes, a region its kind
        places = [place + (f' {marked.rpartition(" ")[0]}' if marked.startswith('generate ') else
                           f' about {marked}' if marked != path else '') for place, marked in contracts.get(path, [])]
        return f'; described by {", ".join(dict.fromkeys(places))}' if places else ''
    own = list(dict.fromkeys(f'described by {place} ({marked if marked.startswith("generate ") else "about " + marked})'
                             for path in sorted(files) for place, marked in contracts.get(path, [])))
    tests = sum(count for path, count in graph.con.execute("SELECT file,count(*) FROM node WHERE kind='test' GROUP BY file")
                if path in files)
    tests += sum('<' not in functions[node]['qual'] and functions[node]['file'] in test_files for node in mine)
    head = [f'module {site}: {len(files)} file{"s" * (len(files) != 1)}, {named} function{"s" * (named != 1)}'
            + (f', {tests} test function{"s" * (tests != 1)}' if tests else '')]
    rest = []
    if not own and site != './' and not files <= test_files:
        rest.append(f'no registered contract (no about marker names {site})')
        folder = PurePosixPath(site) if site.endswith('/') else PurePosixPath(site).parent
        nearby = {parent: level for level, parent in enumerate((folder, *folder.parents))}
        marked = {name for name, *_ in [*found, *generating]}
        texts = sorted((name for name in git_files(graph.root) if name.endswith('.md') and name not in marked
                        and PurePosixPath(name).parent in nearby),
                       key=lambda name: (nearby[PurePosixPath(name).parent], name))
        rest.extend(f'unmarked text nearby: {name}' for name in texts[:3])
        rest.append(f'put <!-- flowguard: about {site} --> above the Markdown text that is its contract')
    rest += [f'calls {path} ({count} call{"s" * (count != 1)}{described(path)})' for path, count in sorted(outward.items())]
    rest += [f'called by {path} ({count} call{"s" * (count != 1)}{described(path)})' for path, count in sorted(inward.items())]
    return head, own, rest + unread


def _unbound_names(graph, text, marked, generated_regions):
    """Exact file or node spellings in inline code, excluding places already tied by this document."""
    generated_lines = {i for _, _, _, start, end, _ in generated_regions if end is not None for i in range(start, end)}
    mentions = dict.fromkeys(match[0][len(match[1]):-len(match[1])].strip()
                            for index, line in enumerate(_outside_fences(text)) if index not in generated_lines
                            for match in SPAN.finditer(re.sub(r'<!--.*?-->', '', line)))
    if not mentions:
        return []
    sites = {site for site, _, span in marked if span}
    folders = [site for site in sites if site.endswith('/')]
    known, tied = set(), set(sites)
    for (file,) in graph.con.execute('SELECT path FROM file'):
        known.add(file)
        if any(file.startswith(folder) for folder in folders):
            tied.add(file)
    for ident, file, qual, short in graph.con.execute("SELECT id,file,qual,short FROM node WHERE kind != 'module'"):
        site = f'{file}:{qual}'
        names = {ident, site, qual, short}
        known.update(names)
        if site in sites or file in tied:
            tied.update(names)
    return [name for name in mentions if name in known and name not in tied]


def document_lines(graph, name, *, full=False, cfg=None):
    """`show DOC` of a Markdown document (5.0 gate: Planning Tool's `show docs/FUNCTION_INVENTORY.md` printed only its
    first line): each about marker, `DOC:LINE describes SITE` (`, which names nothing: ...` when its site names nothing,
    read as `findings` reads it), then each generated region, `DOC:LINE generate KIND ARG` with whether it is up to date
    (`stale`): `is up to date`, `is out of date -> python -m flowguard docs rewrites it`, or `cannot be written: ...`.
    A document whose bytes are no UTF-8 or UTF-16 text says so instead."""
    from .sources import site_resolver
    target = graph.root / name
    if not target.resolve().is_relative_to(graph.root):
        return [f'{name} lies outside the project root']
    text, problem = document(name, target.read_bytes())
    if problem:
        return [f'{problem}; its about markers are not read']
    lines, resolve = [], None
    if _reference(text):
        from .config import load_config
        from .owners import Change, baseline
        cfg = cfg or load_config(graph.root)
        change = Change(cfg, graph, baseline(cfg))
        lines.extend(f'{name}:{line} reference: {detail} -> {REFERENCE_STEP}'
                     for line, detail in _reference_notes(change, name, text))
    subject = _markup_document(graph.root, name, text)
    marked = markers(text, document=subject)
    for site, line, span in marked:
        place = f'{name}:{line}'
        if not span:
            lines.append(f'{NO_TEXT.format(place=place)} -> {TEXT_STEP}')
            continue
        if ':' not in site:
            files = module_files(graph, site)
            absent = '' if files else (f'site {site}: no mapped file in this folder' if site.endswith('/')
                                       else f'site {site}: no such file in this repository')
        else:
            resolve = resolve or site_resolver(graph)
            absent = resolve(site)[2]
        lines.append(f'{place} describes {site}' + (f', which names nothing: {absent}' if absent else ''))
    out_of_date = {line: problem for line, _, _, _, problem in stale(graph, name, text)}
    generated_regions = regions(text, document=subject)
    for kind, argument, line, *_ in generated_regions:
        state = ('is up to date' if line not in out_of_date else
                 f'cannot be written: {out_of_date[line]}' if out_of_date[line] else
                 'is out of date -> python -m flowguard docs rewrites it')
        lines.append(f'{name}:{line} generate {kind} {argument} {state}')
    names = _unbound_names(graph, text, marked, generated_regions)
    lines.extend(f'names {item} (no marker ties it)' for item in (names if full else names[:DOCUMENT_NAMES]))
    if not full and len(names) > DOCUMENT_NAMES:
        from .owners import _counted
        lines.append(f'{_counted(len(names) - DOCUMENT_NAMES, "more name")}: '
                     f'python -m flowguard show {name} --full lists them all')
    return lines


# ---- generated regions --------------------------------------------------------------------------------------------
# `<!-- flowguard: generate KIND ARG -->` ... `<!-- flowguard: end -->`: the lines between are FlowGuard's, written
# from the map by `python -m flowguard docs`. They carry no line numbers, which an edit above would date.

GENERATE = re.compile(r'<!--\s*flowguard:\s*generate\s+(\S+)\s+(\S+?)\s*-->')
END = re.compile(r'<!--\s*flowguard:\s*end\s*-->')
KINDS = ('fields', 'values', 'functions', 'constants')


def regions(text, *, document=''):
    """[(kind, argument, line, start, end, body)] of a document's generated regions: `line` is the marker's line
    (1-based), the body the lines from `start` to `end` (0-based, `end` the end marker's index, or None when the
    region has no end marker). A marker inside code or a quote in the shared owner region is none."""
    lines, plain = _markup(text, document)
    found = []
    for index, line in enumerate(plain):
        match = GENERATE.search(line)
        if match and not lines[index].expandtabs(4).startswith('    '):
            # A listing never owns a following rules block. Keep old end markers as
            # boundaries even when indentation or an inline example precedes them.
            end = None
            for other in range(index + 1, len(lines)):
                following = plain[other]
                if RULES_START.match(following):
                    break
                if END.search(following):
                    end = other
                    break
                if GENERATE.search(following):
                    break
            found.append((match[1], match[2], index + 1, index + 1, end,
                          '\n'.join(value for value in lines[index + 1:end] if value is not None).strip('\n')
                          if end is not None else ''))
    return found


def validate_owner_region_for_docs(document, text):
    """Check the regions this writer understands before it builds a map or writes any document."""
    _, problem, _ = _owner_region_for_docs(document, text)
    if problem:
        line, message, step = problem
        raise ValueError(f'{document}:{line}: {message}' + (f' -> {step}' if step else ''))


def _owner_region_for_docs(document, text):
    bounds, problem = _owner_region_bounds(_outside_code(text))
    if problem:
        return bounds, (*problem, ''), 0
    if bounds is not None:
        for kind, _, line, _, end, _ in regions(text, document=document):
            if (kind in KINDS and end is not None
                    and (overlap := _owner_overlap(document, bounds, line, end + 1, 'generated listing'))):
                return bounds, (*overlap, 'move the owner region outside that block'), line
    return bounds, None, 0


def _cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ').strip()


def generated(graph, kind, argument):
    """(the Markdown of one region, '') or ('', what is wrong, without the region's `generate KIND ARG`, which each
    caller prints before it): `fields Model` a table of a Prisma model's fields with
    each schema file's type where they differ and each scalar field's column (a relation field has none: its cell is
    `relation Model`), `values NAME` the members of the value set declared under that name
    (`owners.value_sets_named`, the sets the values lines of `show NAME` give, but for the enum of a Prisma schema not
    in use: what only test files declare left out; the Prisma enum of a schema in use when there is one, else the JS/TS
    sets; sets with the same members in another order are one set; several different sets cannot be written),
    `functions path` the functions and methods of one file that no other function holds (a closure or a callback is
    left out), each by the name a flowguard comment or `show` resolves (`anchors._declared_name`: `service.save` for
    a member of an object, never a line number) with its whole signature as declared, and `constants path` the
    module-level literal constants with their values of one file."""
    if kind not in KINDS:
        return '', f'the kinds are {", ".join(KINDS)}'
    if kind == 'fields':
        found = [(schema['file'], item) for schema in graph.schemas() if schema['kind'] == 'prisma'
                 for item in schema.get('models', ()) if item['name'] == argument]
        if not found:
            return '', f'no Prisma model {argument}'
        from ..structure.readers.prisma import is_column
        models = graph._models().by_name
        order, types, columns = [], {}, {}
        for file, item in sorted(found, key=lambda pair: pair[0]):
            for column in item.get('fields', ()):
                name = column['name']
                if name not in types:
                    order.append(name)
                text = column['type'] + ('[]' if column.get('list') else '') + ('?' if column.get('optional') else '')
                types.setdefault(name, {}).setdefault(text, []).append(file)
                # A relation field has no column of its own: its cell names the model it relates to.
                columns.setdefault(name, (column.get('column') or name) if is_column(column, models)
                                   else f'relation {column["type"]}')
        every = {file for file, _ in found}
        def typed(name):
            if len(types[name]) == 1 and set(next(iter(types[name].values()))) == every:
                return next(iter(types[name]))
            return ', '.join(f'{text} ({", ".join(files)})' for text, files in types[name].items())
        rows = [f'| {_cell(name)} | {_cell(typed(name))} | {_cell(columns[name])} |' for name in order]
        return '\n'.join(['| Field | Type | Column |', '|---|---|---|', *rows]), ''
    if kind == 'values':
        from .owners import value_sets_named        # the sets `show NAME` lists as its values lines
        rows = value_sets_named(graph, argument)
        # The Prisma enum of a schema in use is the set the database holds: a JS/TS mirror of it is not another set.
        # Sets with the same members in another order are one set, written in the order of the first.
        used = [values for values, _, _, used, _ in rows if used]
        chosen = [values for values, _, _, used, enum in rows if used and enum] or used
        sets = list(dict.fromkeys(frozenset(values) for values in chosen))
        if len(sets) != 1:
            unused = [where for _, where, _, used, _ in rows if not used]
            return '', (
                f'{len(sets)} different value sets have that name' if sets else
                f'only the enum of a Prisma schema not in use has that name ({"; ".join(unused)})' if unused else
                'no value set of that name')
        return '\n'.join(f'- `{value}`' for value in chosen[0]), ''
    if not (graph.root / argument).is_file():
        return '', 'no such file in this repository'
    if kind == 'functions':
        rows = _function_rows(graph, argument)
        if not rows:
            return '', f'the map reads no functions in {argument}'
        lines = [f'| `{_cell(qual)}` | `{_cell(" ".join(sig.split()))}` |' for _, qual, sig in rows]
        return '\n'.join(['| Function | Signature |', '|---|---|', *lines]), ''
    rows = _constant_rows(graph, argument)
    if not rows:
        return '', f'no module-level literal constant in {argument}'
    return '\n'.join(['| Constant | Value |', '|---|---|', *(f'| `{_cell(name)}` | `{_cell(value)}` |' for _, name, value in rows)]), ''


def _function_rows(graph, path):
    """[(line, name, signature)] of a `functions path` region: the functions and methods of the file that no other
    function holds, each by the name a flowguard comment or `show` resolves (`anchors._declared_name`)."""
    from ..structure import store
    from .anchors import _declared_name
    own = [item for item in graph.functions().values() if item['file'] == path]

    def start(item):
        return item['line'], item.get('column') or 0

    def end(item):
        return item['end_line'] or item['line'], item.get('end_column') or 0

    def nested(item):          # inside another function or method of the file: a closure, a callback
        return any(other is not item and start(other) <= start(item) and end(item) <= end(other)
                   and (start(other), end(other)) != (start(item), end(item)) for other in own)
    raw = {node: store.unpack(data) if data else {} for node, data in graph.con.execute(
        'SELECT id, raw FROM node WHERE file = ?', (path,))}
    rows = sorted((item['line'], _declared_name(path, item['qual'], raw.get(item['id'], {})), item['sig'])
                  for item in own if not nested(item))
    return [row for row in rows if '<' not in row[1]]


def _constant_rows(graph, path):
    """[(line, name, value as JSON)] of a `constants path` region: the module-level literal constants of the file."""
    import json
    return sorted((row['line'], row['target'], json.dumps(row['value'], ensure_ascii=False)) for row in graph.assignments()
                  if row['file'] == path and ':' not in row['node'] and not row.get('field') and row.get('literal'))


def listed(graph, kind, path):
    """The names a `functions path` or `constants path` region writes a row for, as `generated` writes them."""
    return {name for _, name, _ in (_function_rows if kind == 'functions' else _constant_rows)(graph, path)}


def stale(graph, document, text):
    """[(line, kind, argument, body, problem)] of the regions of one document that differ from what the map gives now
    (problem '') or cannot be generated (an unknown kind or argument, no end marker), with each region's body as
    `regions` reads it."""
    found = []
    subject = _markup_document(graph.root, document, text)
    for kind, argument, line, _, end, body in regions(text, document=subject):
        if end is None:
            found.append((line, kind, argument, body, NO_END))
            continue
        now, problem = generated(graph, kind, argument)
        if problem or now.strip() != body.strip():
            found.append((line, kind, argument, body, problem))
    return found


def rewrite(graph, can_write):
    """`python -m flowguard docs`: write each generated region of every document from the map. Returns
    [(document, line, kind, argument, problem)] of the regions it rewrote (problem '') or could not write."""
    done = []
    destinations = {}

    def eligible(name):
        if path := _document_destination(graph.root, name, can_write):
            destinations[name] = path
        return name in destinations

    for document in documents(graph.root, eligible=eligible):
        path = destinations[document]
        decoded, problem = document_text(document, path.read_bytes())
        if decoded is None:
            done.append((document, 0, '', '', problem))
            continue
        raw, bom, encoding = decoded
        lines = raw.splitlines(keepends=True)
        changed = False
        for kind, argument, line, start, end, body in reversed(regions(raw, document=document)):
            if end is None:
                done.append((document, line, kind, argument, NO_END))
                continue
            now, problem = generated(graph, kind, argument)
            if problem:
                done.append((document, line, kind, argument, problem))
            elif now.strip() != body.strip():
                newline = line_ending(lines[line - 1])
                lines[start:end] = [row + newline for row in now.split('\n')]
                changed = True
                done.append((document, line, kind, argument, ''))
        if changed:
            path.write_bytes(bom + ''.join(lines).encode(encoding))
    return sorted(done)
