"""A forget reaches the messages its rules name, in the database itself."""
import uuid

from db.tests.test_forget_rights_db import answered, facts_row
from db.tests.test_request_record import begin, db, new_chat, team  # noqa: F401


def test_every_rule_hides_the_message_it_names_and_a_strangers_forget_none(team):
    """R5 (in flight when the forget began) hides an open message as well as an answered one; a rule that read the words
    (R1) does too; another person's forget of something else hides neither."""
    from db.tests.test_registry_results_chats_rights import client_of
    from services.brain.model_feed import visible_ids
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        open_rid, _ = begin(c, owner, ws, chat, 'Open one')
        done_rid = answered(c, ws, owner, chat, 'Two harbours are open.')
        stays = answered(c, ws, owner, chat, 'The third one is closed.')
        client = client_of(team, owner)
        hid = lambda: [c.execute('select kalmex_private.model_request_hidden(%s,%s)', (ws, r)).fetchone()[0]  # noqa: E731
                       for r in (open_rid, done_rid, stays)]
        seen = lambda kind: visible_ids(client, ws, kind, [open_rid, done_rid, stays])  # noqa: E731
        facts_row(c, ws, member.user_id, [uuid.uuid4()])
        assert hid() == [False] * 3 and seen('request') == seen('turn') == {open_rid, done_rid, stays}
        for rule in ('R5', 'R1'):
            forget = facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [open_rid, done_rid], chat, rule)
            assert hid() == [True, True, False] and seen('request') == seen('turn') == {stays}, rule
            c.execute('delete from kalmex_private.model_hidden where forget_id = %s', (forget,))
            assert hid() == [False] * 3, rule
