from unittest import mock

import report


def test_make():
    assert report.make() == ['X', 'X', 'Y']


def test_patch_by_string():
    with mock.patch('util.text.shout', return_value='Z'):
        assert report.make()[-1] == 'Z'
