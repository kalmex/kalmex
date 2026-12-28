"""Operator flags must keep unreadable state closed for every workspace."""
import uuid

import pytest

from services import feature_flags as ff
from services.conversation_errors import ProviderReplyFailure, THINKING_CONTROL, failure_message

WS = str(uuid.uuid4())
FLAG = 'chat_approvals'


def state(copy, key=FLAG):
    return ff.operator_state_in(ff.parse_snapshot(copy), key, WS)


def test_readable_flag_decides_for_each_workspace():
    snap = ff.parse_snapshot({'flags': [{'key': FLAG, 'workspaces_off': [WS]}], 'groups': []})
    assert ff.operator_state_in(snap, FLAG, WS) == ff.OFF
    assert ff.operator_state_in(snap, FLAG, str(uuid.uuid4())) == ff.ON


def test_no_thinking_level_hint_without_that_control():
    assert THINKING_CONTROL is False
    for code in ('reply_timeout', 'output_limit'):
        assert 'thinking level' not in failure_message(ProviderReplyFailure(code))


@pytest.mark.parametrize('copy', [{'groups': []}, {'flags': None}, {'flags': [{'percent': 5}, {'key': None}]},
                                  {'flags': [{'key': ' Chat_Approvals', 'enabled': 'invalid'}]}])
def test_an_unreadable_flag_is_off(copy):
    assert state(copy) == ff.OFF


def test_a_loaded_list_with_no_operator_row_uses_its_default():
    assert state({'flags': [], 'groups': []}) == ff.ON


def test_an_unrelated_broken_row_leaves_the_operator_switch_readable():
    assert state({'flags': [{'key': 'other_flag', 'percent': 500}, {'key': FLAG, 'everyone': True}]}) == ff.ON


@pytest.mark.parametrize('field', ['groups', 'workspaces_on', 'workspaces_off'])
@pytest.mark.parametrize('value', ['staff', '', None, {}, [1]])
def test_flag_lists_must_be_lists_of_strings(field, value):
    assert state({'flags': [{'key': FLAG, field: value}]}) == ff.OFF


def test_snapshot_is_unlisted_by_default():
    snapshot = ff.Snapshot(source='database')
    assert not snapshot.listed
    assert ff.operator_state_in(snapshot, FLAG, WS) == ff.OFF
