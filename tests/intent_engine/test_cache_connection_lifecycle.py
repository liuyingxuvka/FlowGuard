"""Cache readers release their actual SQLite connections before returning."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest

from flowguard.intent import cache, plugin
from flowguard.intent.config import load_config
from flowguard.structure.store import MapCacheError


def capture_connections(monkeypatch):
    connect, opened = sqlite3.connect, []

    def retain(*args, **kwargs):
        connection = connect(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, 'connect', retain)
    return opened


def assert_closed(opened):
    assert len(opened) == 1
    try:
        with pytest.raises(sqlite3.ProgrammingError, match='closed'):
            opened[0].execute('SELECT 1')
    finally:
        opened[0].close()


@pytest.mark.parametrize('malformed', [False, True])
def test_cache_read_closes_real_connection_on_return_and_decode_error(tmp_path, monkeypatch, malformed):
    cfg = load_config(tmp_path)
    with cache.task_writer(cfg) as connection:
        connection.execute('INSERT INTO meta VALUES (?, ?)',
                           ('intent_attempt', '{' if malformed else json.dumps({'sentinel': 'ok'})))
    opened = capture_connections(monkeypatch)
    if malformed:
        with pytest.raises(json.JSONDecodeError):
            cache.read(cfg)
    else:
        assert cache.read(cfg)['attempt'] == {'sentinel': 'ok'}
    assert_closed(opened)


@pytest.mark.parametrize('malformed', [False, True])
@pytest.mark.parametrize('collection', ['current', 'absent', '7.x', 'null', 'empty', 'list', 'incomplete'])
def test_deferred_read_closes_real_connection_on_return_and_query_error(tmp_path, monkeypatch, malformed, collection):
    cfg = load_config(tmp_path)
    with cache.task_writer(cfg) as connection:
        if collection != 'absent':
            receipt = dict(declared=1, collected=1, selected=1, deferred=0, missing=[], sentinel='ok')
            if collection == '7.x':
                receipt['deep'] = False
            elif collection == 'incomplete':
                receipt['sentinel'] = 'missing'
            else:
                receipt = {'null': None, 'empty': {}, 'list': []}.get(collection, receipt)
            plugin._meta(connection, 'intent_collection', receipt)
        connection.execute('DROP TABLE result')
        connection.execute('CREATE TABLE result(other TEXT)' if malformed else 'CREATE TABLE result(item TEXT)')
        connection.execute('INSERT INTO result VALUES (?)', ('kept',))
    opened = capture_connections(monkeypatch)
    state = SimpleNamespace(cfg=cfg, collected={'kept', 'missing'}, selected=set(), deferred={'kept', 'missing'})
    if collection != 'current':
        # The row alone cannot vouch for a deferred check, even if the table is readable.
        assert plugin._missing(state, {'kept', 'missing'}) == ['kept', 'missing']
    elif malformed:
        with pytest.raises(MapCacheError, match='no such column: item'):
            plugin._missing(state, {'kept', 'missing'})
    else:
        assert plugin._missing(state, {'kept', 'missing'}) == ['missing']
    assert_closed(opened)
