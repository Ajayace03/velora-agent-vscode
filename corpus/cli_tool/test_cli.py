import cli
from unittest import mock


def test_build():
    assert cli.main(['build']) == 'dist'


def test_init_logs():
    with mock.patch('commands_init.log') as log:
        cli.main(['init'])
    log.assert_called_once_with('init')
