"""Load the pytest integration early in projects that opted in through init."""

import os

import pytest


PLUGIN = 'flowguard.intent.plugin'
MARKER = '.flowguard/pytest-enabled'


def enable(config):
    manager = config.pluginmanager
    if not manager.is_blocked(PLUGIN) and not manager.has_plugin(PLUGIN):
        manager.import_plugin(PLUGIN)
        # A plugin registered during this hook is not part of its current call.
        manager.get_plugin(PLUGIN).pytest_load_initial_conftests(config)


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config):
    options = early_config.known_args_namespace
    if not options.noconftest and os.path.isfile(early_config.rootpath / MARKER):
        enable(early_config)
