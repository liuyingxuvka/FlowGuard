"""A point read keeps archive integrity without checking unrelated owner bodies."""
import hashlib
import json
import shutil

import pytest

from _pure_helpers import call, git


def test_show_one_request_keeps_full_archive_links_and_checks_only_its_body(tmp_path, capsys, monkeypatch):
    from flowguard.intent import cli
    from flowguard.map import requests

    root = tmp_path / 'project'
    root.mkdir()
    raw = '\ufeff主人的原话\r\nsecond line\n'.encode()
    requests.store_request(root, b'older words\n', identifier='Rold')
    requests.store_request(root, raw, identifier='Rtarget', supersedes=['Rold'])
    requests.store_request(root, b'unrelated words\n', identifier='Rother')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'Store words\n\nRequest: Rtarget')
    stamp = git(root, 'rev-parse', '--short=7', 'HEAD').decode().strip()
    rows = requests.owner_words(root)['rows']
    assert [row['id'] for row in rows] == ['Rother', 'Rtarget', 'Rold']
    by_id = {row['id']: row for row in rows}
    assert by_id['Rtarget']['supersedes'] == ['Rold']
    assert by_id['Rold']['superseded_by'] == ['Rtarget']
    assert by_id['Rtarget']['cited_by'] == ['commit ' + stamp]
    code, output, errors = call(root, capsys, 'req', 'list')
    assert code == 0 and not errors and 'Rold request' in output and 'superseded' in output

    (root / '.flowguard/requests/Rother.md').write_bytes(b'changed unrelated body')
    checked = []
    original = requests._request_problems
    def checking(root, identifier, unverified, *, protection=None):
        checked.append(identifier)
        return original(root, identifier, unverified, protection=protection)
    def unrelated(*args, **kwargs):
        pytest.fail('a point read must not scan intent, build the map or read archive citations')
    monkeypatch.setattr(requests, '_request_problems', checking)
    monkeypatch.setattr(requests, 'request_citations', unrelated)
    monkeypatch.setattr(cli.cache, 'read', unrelated)
    monkeypatch.setattr(cli, 'build', unrelated)
    code, output, errors = call(root, capsys, 'show', 'Rtarget')
    assert (code, output, errors) == (0, 'OWNER Rtarget\n' + raw.decode('utf-8-sig') + '\n', '')
    assert checked == ['Rtarget']


@pytest.mark.parametrize('damage', ['body', 'sidecar', 'missing_sidecar', 'index', 'attributes'])
def test_show_rechecks_target_bytes_index_and_attributes(tmp_path, capsys, damage):
    from flowguard.map.requests import store_request

    store_request(tmp_path, b'original private words\n', identifier='Rtarget')
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'Original words')
    body = tmp_path / '.flowguard/requests/Rtarget.md'
    if damage == 'body':
        body.write_bytes(b'changed private words\n')
    elif damage == 'sidecar':
        body.with_suffix('.json').write_bytes(b'not JSON')
    elif damage == 'missing_sidecar':
        body.with_suffix('.json').unlink()
    elif damage == 'index':
        body.write_bytes(b'changed private words\n')
        git(tmp_path, 'add', '.flowguard/requests/Rtarget.md')
        body.write_bytes(b'original private words\n')
    else:
        (tmp_path / '.git/info/attributes').write_text('.flowguard/requests/Rtarget.md text\n')
    code, output, errors = call(tmp_path, capsys, 'show', 'Rtarget')
    assert code == 2 and not output and 'stored original is not verified' in errors
    assert 'private words' not in errors


@pytest.mark.parametrize('supersedes', ['Rold', ['../Rold']])
def test_show_rejects_original_sidecar_with_invalid_supersedes(tmp_path, capsys, supersedes):
    from flowguard.map.records import prepare_directory, write_once
    from flowguard.map.requests import REQUEST_DIR

    # A malformed archived input with its own original-byte receipt still needs schema validation.
    raw = b'private original words\n'
    item = dict(id='Rbad', kind='request', received='2026-11-07T00:00:00+00:00',
                sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), supersedes=supersedes)
    prepare_directory(tmp_path, REQUEST_DIR, ('.md', '.json'))
    write_once(tmp_path, REQUEST_DIR / 'Rbad.md', raw)
    write_once(tmp_path, REQUEST_DIR / 'Rbad.json', json.dumps(item).encode())
    code, output, errors = call(tmp_path, capsys, 'show', 'Rbad')
    assert code == 2 and not output and 'stored original is not verified' in errors
    assert 'private original words' not in errors


@pytest.mark.parametrize('damage', ['edited', 'missing'])
def test_show_keeps_damaged_or_deleted_protected_retirement_hidden(tmp_path, capsys, damage):
    from flowguard.map.requests import store_request, retire_request

    store_request(tmp_path, b'retired private words\n', identifier='Rtarget')
    retire_request(tmp_path, 'Rtarget')
    record = tmp_path / '.flowguard/requests/retired/Rtarget.json'
    if damage == 'missing':
        record.unlink()  # The first-write receipt must still make this a retired request.
    else:
        record.write_bytes(b'not JSON')
    code, output, errors = call(tmp_path, capsys, 'show', 'Rtarget')
    assert code == 0 and not errors and output.startswith('RETIRED Rtarget:')
    assert 'private words' not in output
    (tmp_path / '.flowguard/requests/Rtarget.json').write_bytes(b'not JSON')
    code, output, errors = call(tmp_path, capsys, 'show', 'Rtarget')
    assert code == 2 and not output and 'stored original is not verified' in errors


def test_a_point_read_does_not_read_an_unrelated_sidecar_twice(tmp_path, monkeypatch):
    from pathlib import Path
    from flowguard.map import requests

    target = b'target original words\r\n'
    requests.store_request(tmp_path, target, identifier='Rtarget')
    requests.store_request(tmp_path, b'unrelated original words\n', identifier='Rother')
    other = tmp_path / requests.REQUEST_DIR / 'Rother.json'
    real, reads = Path.read_bytes, []

    def read(path):
        if path == other:
            reads.append(path)
            if len(reads) > 1:
                raise PermissionError('unrelated sidecar became unavailable after the first read')
        return real(path)

    monkeypatch.setattr(Path, 'read_bytes', read)
    result = requests.request_state(tmp_path, 'Rtarget')
    assert result['kind'] == 'request' and not result['superseded_by']
    assert reads == [other]
    assert (tmp_path / requests.REQUEST_DIR / 'Rtarget.md').read_bytes() == target


def test_archive_reads_batch_effective_attributes_and_recheck_them_on_the_next_read(tmp_path, monkeypatch):
    from flowguard.map import records, requests

    root = tmp_path / 'request archive'
    root.mkdir()
    requests.store_request(root, b'previous decision\r\n', identifier='Rbase')
    requests.store_request(root, b'next decision\n', identifier='Rnext', supersedes=['Rbase'])
    requests.store_request(root, b'previously misattributed\n', identifier='Rold')
    requests.retire_request(root, 'Rold', note='The draft was forwarded')
    requests.store_choice(root, b'the first option\n', b'first option\nsecond option\n', ['first option'],
                          identifier='Rchoice')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'Archive fixtures')

    calls = []
    git_run = records.git_run

    def observe(root, *args, **kwargs):
        if args[0] == 'check-attr':
            calls.append((args, kwargs.get('input')))
        return git_run(root, *args, **kwargs)

    monkeypatch.setattr(records, 'git_run', observe)
    identifiers = ['Rbase', 'Rchoice', 'Rold']
    rows = requests.request_states(root, identifiers)
    assert rows['Rbase']['superseded_by'] == ['Rnext']
    assert rows['Rchoice']['kind'] == 'choice' and rows['Rchoice']['edited'] is None
    assert rows['Rold']['retired'] and not rows['Rold']['retire_note']
    [batch] = calls
    assert batch[0][:3] == ('check-attr', '-z', '--stdin')
    planned = {f'.flowguard/requests/{prefix}{identifier}.{suffix}'.encode()
               for identifier in ('Rbase', 'Rnext', 'Rchoice', 'Rold')
               for prefix, suffix in (('', 'md'), ('', 'json'), ('offers/', 'md'), ('retired/', 'json'))}
    assert set(batch[1].split(b'\0')) == {*planned, b''}

    (root / '.git/info/attributes').write_text(
        '.flowguard/requests/Rnext.json text filter=changed ident\n'
        '.flowguard/requests/offers/Rchoice.md text\n'
        '.flowguard/requests/retired/Rold.json filter=changed\n', encoding='utf-8')
    calls.clear()
    rows = requests.request_states(root, identifiers)
    assert rows['Rbase']['superseded_by'] == []
    assert rows['Rchoice']['offer_edited'] and 'offers/Rchoice.md: text=set' in rows['Rchoice']['edited']
    assert rows['Rold']['retired'] and rows['Rold']['retire_note'] == (
        'edited: Git attributes transform immutable bytes in .flowguard/requests/retired/Rold.json: filter=changed; '
        'use -text and disable other transforms')
    assert len(calls) == 1 and calls[0][0][:3] == ('check-attr', '-z', '--stdin')

    calls.clear()
    assert requests.owner_word(root, 'Rbase')['edited'] is None
    [batch] = calls
    assert batch[0][:3] == ('check-attr', '-z', '--stdin')
    assert set(batch[1].split(b'\0')) == {b'', b'.flowguard/requests/Rbase.md', b'.flowguard/requests/Rbase.json',
                                        b'.flowguard/requests/offers/Rbase.md', b'.flowguard/requests/retired/Rbase.json'}


def test_show_without_original_fact_keeps_sidecar_comparison(tmp_path, capsys):
    from flowguard.map.requests import store_request

    original = tmp_path / 'original'
    original.mkdir()
    store_request(original, b'original copied words\r\n', identifier='Rtarget')
    git(original, 'init', '-q')
    git(original, 'add', '.')
    git(original, 'commit', '-qm', 'Original words')
    copied = tmp_path / 'copy'
    shutil.copytree(original, copied, ignore=shutil.ignore_patterns('.git', 'cache'))
    code, output, errors = call(copied, capsys, 'show', 'Rtarget')
    assert (code, output, errors) == (0, 'STORED Rtarget (original unverifiable here)\noriginal copied words\r\n\n', '')
    (copied / '.flowguard/requests/Rtarget.md').write_bytes(b'changed copied words')
    code, output, errors = call(copied, capsys, 'show', 'Rtarget')
    assert code == 2 and not output and 'stored original is not verified' in errors


@pytest.mark.parametrize('replaced', [False, True])
def test_uncertain_retirement_does_not_become_an_instruction_on_another_machine(tmp_path, capsys, replaced):
    from flowguard.map.requests import retire_request, store_request

    store_request(tmp_path, b'Draft text.', identifier='R2')
    if replaced:
        store_request(tmp_path, b'Use different words.', identifier='R3', supersedes=['R2'])
    retire_request(tmp_path, 'R2')
    copied = tmp_path / 'copy'
    shutil.copytree(tmp_path / '.flowguard/requests', copied / '.flowguard/requests')
    (copied / '.flowguard/rules.toml').write_text(
        """[rule.export]
text = "Draft text."
source = 'R2 "Draft text."'
""")
    for command in (('show', 'R2'), ('show', 'rule.export'), ('show', 'rules'), ('show', 'rules', '--full'),
                    ('new-task',)):
        status, shown, errors = call(copied, capsys, *command)
        assert (status, errors) == (0, ''), (command, shown)
        assert 'retire record unverified' in shown, (command, shown)
        assert all(label not in shown for label in ('Draft text.', 'RETIRED R2', 'quote found in R2')), shown
    from flowguard.intent import docs
    from flowguard.intent.config import load_config

    with (copied / '.flowguard/rules.toml').open('a') as stream:
        stream.write('every_task = true\n')
    region, count = docs.owner_region(load_config(copied))
    assert count == 1 and 'retire record unverified' in region and 'Draft text.' not in region
    assert ' (rule.export; retire record unverified)' in region
    if replaced:
        assert 'superseded by R3' in call(copied, capsys, 'show', 'rule.export')[1]


def test_show_replacement_links_do_not_choose_an_authority_or_revive_retired_words(tmp_path, capsys):
    from flowguard.map.requests import retire_request, store_request

    store_request(tmp_path, b'Keep exports private.', identifier='R1')
    store_request(tmp_path, b'Draft text.', identifier='R2', supersedes=['R1'])
    store_request(tmp_path, b'Ask before sharing.', identifier='R3', supersedes=['R1'])
    store_request(tmp_path, b'Ask the author.', identifier='R4', supersedes=['R3'])
    store_request(tmp_path, b'Do not use the draft.', identifier='R5', supersedes=['R2'])
    retire_request(tmp_path, 'R2')
    (tmp_path / '.flowguard/rules.toml').write_text(
        """[rule.export]
text = "Private exports."
source = 'R1 "Keep exports private."'
""")
    code, old, err = call(tmp_path, capsys, 'show', 'R1')
    assert (code, err) == (0, '')
    assert 'superseded by R2, R3' in old and old.endswith('OWNER R1\nKeep exports private.\n')
    assert 'Draft text.' not in old and 'R4' not in old
    assert 'RETIRED R2' in call(tmp_path, capsys, 'show', 'R2')[1]
    retired = call(tmp_path, capsys, 'show', 'R2', '--full')[1]
    assert 'RETIRED R2' in retired and 'superseded by R5' in retired and 'Draft text.' not in retired
    copied = tmp_path / 'copy'
    shutil.copytree(tmp_path / '.flowguard/requests', copied / '.flowguard/requests')
    uncertain = call(copied, capsys, 'show', 'R2', '--full')[1]
    assert 'retire record unverified' in uncertain and 'superseded by R5' in uncertain and 'Draft text.' not in uncertain
    middle = call(tmp_path, capsys, 'show', 'R3', '--full')[1]
    assert 'supersedes R1' in middle and 'superseded by R4' in middle
    listed = call(tmp_path, capsys, 'req', 'list')[1]
    assert 'superseded by R2, R3' in listed and 'supersedes R3' in listed
    assert 'superseded by R5' in listed
    for query in ('rule.export', 'rules'):
        shown = call(tmp_path, capsys, 'show', query, '--full')[1]
        assert 'R1 is superseded by R2, R3' in shown and 'review replacements and their scope' in shown
        assert 'update it from' not in shown and 'Draft text.' not in shown


def test_request_details_distinguish_shared_origins_from_a_later_partial_change(tmp_path, capsys):
    from flowguard.map.requests import store_request

    store_request(tmp_path, b'Keep signed terms. Use calendar days.', identifier='R1')
    store_request(tmp_path, b'New contracts use working days.', identifier='R2')
    (tmp_path / '.flowguard/rules.toml').write_text("""
[rule.signed]
text = "Keep signed terms."
source = 'R1 "Keep signed terms."'
[rule.old-days]
text = "Use calendar days for old contracts."
source = 'R1 "Use calendar days."'
[rule.new-days]
text = "New contracts use working days."
source = 'R2 "New contracts use working days."'
""")
    old = call(tmp_path, capsys, 'show', 'R1', '--full')[1]
    assert 'cited by rule.signed, rule.old-days' in old and 'rule.new-days' not in old
    assert 'superseded' not in old and old.endswith('OWNER R1\nKeep signed terms. Use calendar days.\n')
    new = call(tmp_path, capsys, 'show', 'R2', '--full')[1]
    assert 'cited by rule.new-days' in new and 'rule.old-days' not in new


def test_unverifiable_choice_keeps_attribution_and_offers_separate(tmp_path, capsys):
    from flowguard.map.requests import store_choice

    source = tmp_path / 'source'
    source.mkdir()
    store_choice(source, b'A', b'A. Hold\nB. Ship\n', ['A. Hold'], identifier='R1')
    copy = tmp_path / 'copy'
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns('.git', 'cache'))
    code, text, err = call(copy, capsys, 'show', 'R1', '--full')
    assert (code, err) == (0, '')
    assert text.splitlines()[:3] == ['STORED R1 (original unverifiable here)', 'stored reply:', 'A']
    assert "the agent's words" in text and text.endswith('picked: "A. Hold"\n')


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16', 'utf-32'])
def test_request_details_respect_json_encodings_and_escaped_links(tmp_path, capsys, encoding):
    from flowguard.map.requests import store_request

    store_request(tmp_path, b'Use the old terms.', identifier='R1')
    store_request(tmp_path, b'New terms.', identifier='R2', supersedes=['R1'])
    sidecar = tmp_path / '.flowguard/requests/R2.json'
    text = sidecar.read_text().replace('"R1"', r'"\u00521"')
    sidecar.write_bytes(text.encode(encoding))
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'add', '.flowguard/requests')
    git(tmp_path, 'commit', '-qm', 'Import records')
    assert 'R1 is superseded by R2' in call(tmp_path, capsys, 'show', 'R1')[1]


def test_reading_an_id_that_occurs_in_another_choice_does_not_read_its_words(tmp_path, capsys, monkeypatch):
    from flowguard.map import requests

    requests.store_request(tmp_path, b'Original record.', identifier='R1')
    requests.store_request(tmp_path, b'Older draft.', identifier='R9')
    requests.store_choice(tmp_path, b'First', b'R1\nR2\n', ['R1'], identifier='R10', supersedes=['R9'])
    reads = []
    inspect = requests.inspect_integrity

    def track(root, path):
        reads.append(path.name)
        return inspect(root, path)

    monkeypatch.setattr(requests, 'inspect_integrity', track)
    assert call(tmp_path, capsys, 'show', 'R1') == (0, 'OWNER R1\nOriginal record.\n', '')
    assert 'R1.md' in reads and 'R10.md' not in reads


OFFER = '要怎么处理旧的 PSP 字段？\nA. 先保留一个版本，并在 CHANGELOG 写迁移\nB. 直接删除\n'.encode()
PICKED = 'A. 先保留一个版本，并在 CHANGELOG 写迁移'


def test_a_choice_row_carries_its_reply_offer_and_picks_and_its_offer_is_checked_like_its_reply(tmp_path, capsys):
    """R105: the options the agent offered are part of the choice record. An edited or deleted offer makes the whole
    record unverified, in the row, in show, as a link and as a source, naming the offer file and its restore step."""
    from flowguard.intent import sources
    from flowguard.intent.config import load_config
    from flowguard.map.common import MapError
    from flowguard.map.requests import owner_words, request_state, store_choice, validate_request_links

    root = tmp_path / 'project'
    root.mkdir()
    store_choice(root, '选 A'.encode(), OFFER, [PICKED], identifier='R106')
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'Store the choice')
    row = request_state(root, 'R106')
    assert (row['kind'], row['offer'], row['picked'], row['reply'], row['edited'], row['offer_edited']) == (
        'choice', '.flowguard/requests/offers/R106.md', [PICKED], 'typed', None, False)
    cfg = load_config(root)
    picked = sources.parse('R106 picked "先保留一个版本"', strict=True)
    assert sources.catalog_authority(picked, cfg, None)[0]
    offer = root / '.flowguard/requests/offers/R106.md'
    for damage in ('edited', 'deleted'):
        if damage == 'edited':
            offer.write_bytes(OFFER.replace('B. 直接删除'.encode(), 'B. 保留'.encode()))
        else:
            offer.unlink()
        row = request_state(root, 'R106')
        assert row['offer_edited'] and row['edited'].startswith('offer of R106 differs from its stored original (')
        assert 'git -C' in row['edited'] and '.flowguard/requests/offers/R106.md' in row['edited'], row['edited']
        assert 'first_line' not in row         # a row holds no owner words, edited or not
        assert [item['edited'] for item in owner_words(root)['rows']] == [row['edited']]
        code, output, errors = call(root, capsys, 'show', 'R106')
        assert code == 2 and not output and 'stored original is not verified' in errors
        assert sources.catalog_authority(picked, cfg, sources.Archive(root)) == (
            False, 'offer of R106 differs from its stored original -> restore the stored original')
        with pytest.raises(MapError, match='offer_edited: offer of R106 differs from its stored original'):
            validate_request_links(root, [dict(id='R106', part=False)])
        git(root, 'checkout', '--', '.flowguard/requests/offers/R106.md')
        assert request_state(root, 'R106')['edited'] is None


def test_a_5_0_sidecar_with_choice_fields_or_a_choice_without_them_is_invalid(tmp_path, capsys):
    """`_metadata` requires offer, picked and reply on a choice and refuses them on every other kind."""
    from flowguard.map.records import prepare_directory, write_once
    from flowguard.map.requests import REQUEST_DIR, request_state

    raw = b'private original words\n'
    digest = hashlib.sha256(raw).hexdigest()
    offer = dict(sha256=digest, bytes=len(raw))
    prepare_directory(tmp_path, REQUEST_DIR, ('.md', '.json'))
    shapes = {'Rplain': dict(kind='request', picked=['x']), 'Rbare': dict(kind='choice'),
              'Rreply': dict(kind='choice', offer=offer, picked=['x'], reply='clicked'),
              'Rnone': dict(kind='choice', offer=offer, picked=[], reply='typed')}
    for identifier, fields in shapes.items():
        item = dict(id=identifier, received='2026-11-23T08:00:00+00:00', sha256=digest, bytes=len(raw), **fields)
        write_once(tmp_path, REQUEST_DIR / (identifier + '.md'), raw)
        write_once(tmp_path, REQUEST_DIR / (identifier + '.json'), json.dumps(item).encode())
        assert request_state(tmp_path, identifier)['kind'] is None, identifier
        code, output, errors = call(tmp_path, capsys, 'show', identifier)
        assert code == 2 and not output and 'stored original is not verified' in errors
