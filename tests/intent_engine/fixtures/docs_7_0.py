"""A byte-exact copy of FlowGuard 7.0.0's Markdown marker parser (U6b), for tests that read a document as 7.0 reads
it: a Markdown form a later version reads (A2's line-1 reference comment) must leave every span 7.0 parses as it
was, and where it cannot, the upgrade note says what 7.0 does. Test data, not product code: never edit it;
`capture_7_0.py` writes it and `test_7_0_fixtures.py` checks it.

Source: commit 1978ef770b86001ab427941ea8888c304fefbe3d ("Release FlowGuard v7.0.0"). Each block below is the line
range its comment names, byte for byte (`reference_7_0.json` keeps each range's SHA-256): `MARKER` (docs.py:31),
`_marker_start` and `markers` (docs.py:87-117) and what `markers` needs to run. 7.0 reads a document's bytes with
`document` (docs.py:64-69), whose text comes from `document_text` (common.py:774-784): `decode_text` (a BOM selects
UTF-8 or UTF-16, else UTF-8), then CRLF and CR become LF. The copy holds `decode_text` but neither `document` nor
`document_text`, so it reads decodable text only, as
`markers(decode_text(data)[0].replace('\r\n', '\n').replace('\r', '\n'))`. On bytes that no such codec reads, the
copy raises UnicodeDecodeError, where 7.0's `document` gives no text and a problem naming the file
(`x.md is no UTF-8 or UTF-16 text: ...`), so 7.0 reads no marker in them.
"""
import re


# 7.0 flowguard/intent/docs.py lines 31-32
MARKER = re.compile(r'<!--\s*flowguard:\s*about\s+(\S+?)\s*-->')
HEADING = re.compile(r'(#{1,6})\s')


# 7.0 flowguard/intent/docs.py lines 38-39
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')
SPAN = re.compile(r'(`+)(?!`).*?(?<!`)\1(?!`)')


# 7.0 flowguard/intent/docs.py lines 42-61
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


# 7.0 flowguard/intent/docs.py lines 87-117
def _marker_start(lines, plain, index):
    start = index + 1
    while start < len(lines) and (not lines[start].strip()
                                 or MARKER.search(plain[start]) and not MARKER.sub('', plain[start]).strip()):
        start += 1
    return start


def markers(text):
    """[(site, line, span)] of the `about` markers of a document's text: `span` is the text the marker describes, the
    lines after it to the next marker or heading; when a heading follows the marker, that heading's section, to the
    next heading of its level or above. Markers stacked above one text, on lines of their own, all describe that text:
    a checked-in generated file's line marked with its producer and each input file (PEMEL23-11), where 5.0.1 gave
    each marker but the last no text, so that a change to its site named it even when the line was rewritten. A marker
    or heading inside code (`_outside_code`) is none."""
    lines, plain = text.splitlines(), _outside_code(text)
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
        found.append((match[1], index + 1, '\n'.join(lines[start:end]).strip()))
    return found


# 7.0 flowguard/map/common.py lines 756-757
# The byte order marks project text may start with, and the encoding each selects.
TEXT_BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


# 7.0 flowguard/map/common.py lines 760-768
def decode_text(data: bytes) -> tuple[str, bytes, str]:
    """(text, bom, encoding) of project text that FlowGuard reads and may write back, such as AGENTS.md and
    CLAUDE.md: a BOM selects UTF-8 or UTF-16 (little or big endian, as Windows PowerShell 5.1's `>` writes it) and is
    not part of the text; without one the bytes are UTF-8. `bom + text.encode(encoding)` gives the bytes back. Raises
    UnicodeDecodeError for bytes that encoding cannot read (a Latin-1 file)."""
    for bom, encoding in TEXT_BOMS:
        if data.startswith(bom):
            return data[len(bom):].decode(encoding), bom, encoding
    return data.decode("utf-8"), b"", "utf-8"
