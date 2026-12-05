"""The source reader and its fingerprint agree on physical newlines."""
from pathlib import Path

import pytest

from flowguard.map.common import content_digest, read_source


@pytest.mark.parametrize('raw,expected', [
    (b'\xef\xbb\xbfVALUE = 1\r', 'VALUE = 1\n'),
    (b'# coding: latin-1\rVALUE = "\xe9"\r', '# coding: latin-1\nVALUE = "é"\n'),
    (b'#!/bin/python\r# coding: latin-1\rVALUE = "\xe9"\r',
     '#!/bin/python\n# coding: latin-1\nVALUE = "é"\n'),
])
def test_carriage_return_sources_keep_bom_and_declared_encoding(raw, expected):
    assert read_source(Path('subject.py'), data=raw) == expected


def test_physical_source_newlines_share_identity_but_binary_bytes_do_not():
    assert content_digest(Path('subject.py'), data=b'x\r') == content_digest(Path('subject.py'), data=b'x\n')
    assert content_digest(Path('subject.bin'), data=b'x\r', source_only=True) != content_digest(
        Path('subject.bin'), data=b'x\n', source_only=True)


@pytest.mark.parametrize('raw, reason', [
    (b'# coding: no-such-codec\ndef compute():\n    return 42\n', 'unknown encoding'),
    (b'# coding: rot_13\ndef compute():\n    return 42\n', 'is not a text encoding'),
    (b'\xef\xbb\xbf# coding: latin-1\ndef compute():\n    return 42\n', 'encoding problem'),
    (b'def compute():\n    return "\xff"\n', 'invalid'),
])
def test_map_refuses_the_source_encodings_python_rejects(tmp_path, raw, reason):
    from contextlib import closing
    from flowguard.structure import build

    file = tmp_path / 'subject.py'
    file.write_bytes(raw)
    with pytest.raises(SyntaxError, match=reason):
        compile(raw, 'subject.py', 'exec')
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.node('subject:compute') is None
        [error] = graph.con.execute("SELECT parse_error FROM file WHERE path = 'subject.py'").fetchone()
        assert reason in error


def test_a_valid_latin1_python_source_keeps_its_map_and_literal_value(tmp_path):
    from contextlib import closing
    from flowguard.structure import build

    raw = b'# coding: latin-1\nNAME = "caf\xe9"\ndef compute():\n    return NAME\n'
    (tmp_path / 'subject.py').write_bytes(raw)
    compile(raw, 'subject.py', 'exec')
    with closing(build(tmp_path, workers=1)) as graph:
        assert graph.node('subject:compute') is not None
        [error] = graph.con.execute("SELECT parse_error FROM file WHERE path = 'subject.py'").fetchone()
        assert error == ''
        assert read_source(tmp_path / 'subject.py').splitlines()[1] == 'NAME = "café"'
