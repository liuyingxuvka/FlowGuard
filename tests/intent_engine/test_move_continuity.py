"""Unique moves retain baseline meaning and show where code went."""
from tests.intent_engine._cli_fixture import report_slot
from contextlib import closing

from flowguard.intent import cache
from flowguard.intent.config import load_config
from flowguard.intent.health import _module_functions
from flowguard.intent.owners import Change
from flowguard.structure import build
from tests.intent_engine.test_static_check import _block, _commit, _flowguard, _git, _static, _static_details, _write


def test_git_rename_retains_baseline_module_function_identity(tmp_path):
    _commit(tmp_path, {
        'alpha.py': 'def decide(number):\n    return number + 1\n',
        'beta.py': 'def decide(number):\n    return number + 2\n',
    })
    _git(tmp_path, 'mv', 'beta.py', 'other.py')
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        change = Change(cfg, graph, 'HEAD')
        current = _module_functions(change)
        before = _module_functions(change, before=True)
        assert [row[:5] for row in before] == [row[:5] for row in current]
        assert 'other:decide' not in change.touched()
    _write(tmp_path, {'other.py': 'def decide(number):\n    return number + 3\n'})
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        change = Change(cfg, graph, 'HEAD')
        assert 'other:decide' in change.touched()


def test_same_copy_can_be_replaced_by_import_of_its_reference(tmp_path):
    _commit(tmp_path, {
        'ref.py': '# flowguard: same TITLE ref\ndef title(text): return text.strip()\n',
        'view.py': '# flowguard: same TITLE\ndef title(text): return text.strip()\n',
    })
    _write(tmp_path, {'view.py': 'from ref import title\n'})
    _, text = _static(tmp_path)
    assert 'same TITLE: copy view.py:title deleted; it now marks ref.py:title (ref)' in text
    assert 'loosened: same TITLE' not in text
    _write(tmp_path, {'view.py': 'TITLE = "draft"\n'})
    _, text = _static(tmp_path)
    assert 'loosened: same TITLE removed from view.py:title' in text


def test_unqualified_call_keeps_removed_method_name_visible_on_request(tmp_path):
    before = 'class Queue:\n    def make_params(self, number):\n        return number + 1\n'
    _commit(tmp_path, {
        'queue_api.py': before,
        'runner.py': 'def evaluate(queue):\n    return queue.make_params(4)\n',
        'tests/test_queue.py': 'from queue_api import Queue\n\ndef test_params(): assert Queue().make_params(4) == 5\n',
    })
    _write(tmp_path, {
        'queue_api.py': before.replace('make_params', 'make_options'),
        'tests/test_queue.py': 'from queue_api import Queue\n\ndef test_params(): assert Queue().make_options(4) == 5\n',
    })
    fact = 'make_params was removed; 1 call by name still uses it: runner.py:evaluate'
    cfg = load_config(tmp_path)
    for options, scope in [(('--static',), cache.STATIC), ((), cache.REPO)]:
        code, text = _flowguard(tmp_path, 'check', *options)
        assert code == 0 and fact not in text, text
        assert all(line['name'] != 'impact:removed-call:make_params' for line in report_slot(cfg, scope)['lines'])
    code, view = _flowguard(tmp_path, 'show', 'make_params')
    assert code == 0
    assert 'not on the map' in view and fact in view
    code, text = _static_details(tmp_path)
    assert code == 0 and fact in text, text
    code, text = _flowguard(tmp_path, 'check', '--all')
    assert code == 0 and fact in text, text
    code, daily = _static(tmp_path)
    assert code == 0 and fact not in daily, daily
    assert all(line['name'] != 'impact:removed-call:make_params' for line in report_slot(cfg, cache.STATIC)['lines'])


def test_show_distinguishes_an_unknown_call_from_a_removal_and_keeps_all_callers(tmp_path):
    _commit(tmp_path, {
        'queue_api.py': 'def make_params(value): return value\n',
        'runner.py': 'def create(queue): return queue.make_params(4)\n'
                     'def retry(queue): return queue.make_params(7)\n'
                     'def another(queue): return queue.get_remote()\n',
    })
    (tmp_path / 'queue_api.py').unlink()
    code, view = _flowguard(tmp_path, 'show', 'make_params', '--full')
    assert code == 0 and 'make_params was removed; 2 calls by name still use it' in view, view
    assert view.count('runner.py:create') == view.count('runner.py:retry') == 1, view
    code, view = _flowguard(tmp_path, 'show', 'get_remote')
    assert code == 0 and 'call by name: runner.py:another' in view and 'was removed' not in view, view


def test_daily_field_impact_still_names_readers_when_a_call_disappears(tmp_path):
    _commit(tmp_path, {
        'queue_api.py': 'def make_params(value): return value\n',
        'runner.py': 'def retry(queue): return queue.make_params(7)\n',
        'prefs.py': 'class Prefs:\n    limit: int\n    def get(self): return self.limit\n',
    })
    (tmp_path / 'queue_api.py').unlink()
    with (tmp_path / 'prefs.py').open('a', encoding='utf-8') as file:
        file.write('    def change(self, limit): self.limit = limit\n')
    code, text = _static(tmp_path)
    assert code == 0 and 'make_params was removed' not in text, text
    assert 'Prefs.limit' in text and '1 reader' in text, text
    daily = report_slot(load_config(tmp_path), cache.STATIC)
    assert all(line['name'] != 'impact:removed-call:make_params' for line in daily['lines'])
    code, details = _static_details(tmp_path)
    assert code == 0 and 'make_params was removed' in details and 'Prefs.limit' in details, details


def test_field_and_case_insensitive_matches_do_not_hide_a_removed_call(tmp_path):
    _commit(tmp_path, {
        'queue_api.py': 'def make_params(value): return value\ndef set_limit(value): return value\n',
        'runner.py': 'def run(queue): return queue.make_params(4) + queue.set_limit(7)\n',
        'prefs.py': 'class Prefs:\n    set_limit: int = 0\n',
    })
    _write(tmp_path, {'queue_api.py': 'def Make_params(value): return value\n'})
    for name, retained in (('make_params', 'Make_params'), ('set_limit', 'Prefs.set_limit')):
        code, view = _flowguard(tmp_path, 'show', name, '--full')
        assert code == 0 and retained in view, view
        assert f'{name} was removed; 1 call by name still uses it: runner.py:run' in view, view
    _write(tmp_path, {'other.py': 'def make_params(value): return value\n'})
    code, view = _flowguard(tmp_path, 'show', 'make_params', '--full')
    assert code == 0 and 'other:make_params' in view and 'was removed' not in view, view


def test_partly_unseen_spread_keeps_explicit_writes(tmp_path):
    previous = '''
        import { prisma } from './db';
        export function update(id, active, email) {
          return prisma.profile.update({ where: { id }, data: { active, email, updatedAt: new Date() } });
        }
    '''
    _commit(tmp_path, {
        'prisma/schema.prisma': 'model Profile {\n id String @id\n active Boolean\n email String\n updatedAt DateTime\n}\n',
        'package.json': '{"name":"example","private":true,"type":"module"}',
        'db.ts': 'export const prisma: any = {};\n',
        'profiles.ts': previous,
    })
    _write(tmp_path, {'profiles.ts': '''
        import { prisma } from './db';
        const FIELDS = ['active', 'email'] as const;
        function commit(id, input) {
          const changes = Object.fromEntries(FIELDS.filter((name) => name in input).map((name) => [name, input[name]]));
          return prisma.profile.update({ where: { id }, data: { ...changes, updatedAt: new Date() } });
        }
        export function update(id, active, email) {
          return commit(id, { active, email });
        }
    '''})
    _, text = _static(tmp_path)
    assert 'no longer writes Profile.active' not in text
    assert 'Profile.?' in text and 'the fields of the spread changes are not visible' in text
    assert 'Profile.updatedAt' in text and 'moved to commit' in text

    _write(tmp_path, {'profiles.ts': previous.replace('data: { active, email,', 'data: { email,')})
    _, text = _static(tmp_path)
    assert 'no longer writes Profile.active' in text


def test_moved_same_member_against_an_existing_file_is_visible_in_show(tmp_path):
    marked = '# flowguard: same LABEL\ndef label(text): return text.strip()\n'
    _commit(tmp_path, {
        'ui.py': marked,
        'texts.py': 'APP_NAME = "sample"\n',
        'common.py': marked,
    })
    _write(tmp_path, {'ui.py': '# presentation code\n', 'texts.py': 'APP_NAME = "sample"\n\n' + marked})
    _, text = _static(tmp_path)
    assert 'loosened: same LABEL' not in text, text
    code, view = _flowguard(tmp_path, 'show', 'LABEL')
    assert code == 0
    assert 'ui.py:label moved to texts.py:label in this change' in view


def test_known_sites_report_unique_rename_and_deleted_site_count(tmp_path):
    contents = '''\
[known.fields]
act = "leave"
why = "listed positions are under review"
sites = ["rename.py:original", "gone.py:deleted", "kept.py:still_here"]
'''
    _commit(tmp_path, {
        '.flowguard/known.toml': contents,
        'rename.py': 'def original(): return 1\n',
        'gone.py': 'def deleted(): return 2\n',
        'kept.py': 'def still_here(): return 3\n',
    })
    _write(tmp_path, {'rename.py': 'def renamed(): return 1\n'})
    _git(tmp_path, 'rm', 'gone.py')
    _, text = _flowguard(tmp_path, 'show', 'known.fields')
    assert 'its code is now renamed (rename.py:1)' in text
    assert 'gone.py was deleted in this change; 1 of 3 sites remains: kept.py:still_here' in text
    assert (tmp_path / '.flowguard/known.toml').read_text() == contents
    _write(tmp_path, {'rename.py': 'def renamed(): return 4\n'})
    _, text = _flowguard(tmp_path, 'show', 'known.fields')
    assert 'its code is now renamed' not in text


def test_changed_import_path_after_move_is_not_a_function_edit(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n',
        'helpers.py': 'def helper(number): return number + 2\n',
        'run.py': 'def result(number):\n    from helpers import helper\n    return helper(number)\n',
        'tests/test_run.py': 'from run import result\ndef test_run(): assert result(2) == 4\n',
    })
    _git(tmp_path, 'mv', 'helpers.py', 'support.py')
    _write(tmp_path, {'run.py': 'def result(number):\n    from support import helper\n    return helper(number)\n'})
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, roots=cfg.roots)) as graph:
        assert 'run:result' not in Change(cfg, graph, 'HEAD').touched()
    from tests.intent_engine.test_session_finish import _pytest
    run = _pytest(tmp_path)
    assert run.returncode == 0
    assert '1 passed' in run.stdout and 'not compared:' not in run.stdout


def test_move_through_two_calls_needs_both_calls_on_every_path(tmp_path):
    initial = '''\
class Record:
    pass


def update(record: Record):
    record.active = True
'''
    _commit(tmp_path, {'record.py': initial})
    helpers = '''\
def confirm(record: Record):
    return save(record)


def save(record: Record):
    record.active = True
'''
    _write(tmp_path, {'record.py': initial.replace('record.active = True', 'return confirm(record)') + '\n\n' + helpers})
    code, text = _static(tmp_path)
    assert code == 0 and 'moved to save, which it calls through confirm' in text, text
    assert 'no longer writes Record.active' not in text
    _write(tmp_path, {'record.py': initial.replace('record.active = True', 'return confirm(record)') + '\n\n' +
                     helpers.replace('return save(record)', 'if record:\n        return save(record)')})
    code, text = _static(tmp_path)
    assert code == 0 and ': 0 red, 2 impact;' in text.splitlines()[0], text
    assert _block(text) == ['impact: save now writes Record.active; 0 other writers, 0 readers (untyped reads not counted) '
                            '+1 more: python -m flowguard show --last'], text
    code, receipt = _flowguard(tmp_path, 'show', '--last')
    step = '-> check them for this change only (python -m flowguard show Record.active)'
    assert code == 0 and [line for line in receipt.splitlines() if line.startswith('impact: ')] == [
        'impact: save now writes Record.active; 0 other writers, 0 readers (untyped reads not counted) ' + step,
        'impact: update no longer writes Record.active; 1 other writer, 0 readers (untyped reads not counted) ' + step,
    ], receipt


def test_short_about_locator_names_holders_and_correct_name_resolves(tmp_path):
    _commit(tmp_path, {
        'service.ts': 'export const holder = { open() { return 1 } };\n',
        'guide.md': '# Guide\n',
    })
    documented = '# Guide\n\n<!-- flowguard: about service.ts:{} -->\nOpen the service.\n'
    _write(tmp_path, {'guide.md': documented.format('open')})
    status, text = _static(tmp_path)
    assert status == 1
    assert 'names nothing in service.ts' in text and 'holder.open is the one member of that name' in text
    _write(tmp_path, {'service.ts': 'export const holder = { open() { return 1 } };\n'
                                    'export const second = { open() { return 2 } };\n'})
    _, text = _static(tmp_path)
    assert 'service.ts:holder.open' in text and 'service.ts:second.open' in text
    _write(tmp_path, {'guide.md': documented.format('holder.open')})
    status, text = _static(tmp_path)
    assert status == 0 and '0 red' in text


def test_show_member_lists_original_comment_spelling(tmp_path):
    marked = '''\
class Viewer:
    # flowguard: same ORIGINAL(number: int) -> total: int
    def score(self, number: int) -> int:
        return number + 1
'''
    _commit(tmp_path, {'viewer.py': marked})
    code, text = _flowguard(tmp_path, 'show', 'viewer.py:Viewer.score')
    assert code == 0
    assert 'comment spelling: # flowguard: same ORIGINAL(number: int) -> total: int' in text
