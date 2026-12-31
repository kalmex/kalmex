"""Script decisions, verify the actual prompt, release, notes and retry."""
import asyncio
import uuid


from services.brain import chat_actions

ASK = 'Write a detailed test plan for a drop test of the enclosure'
PLAN = 'Enclosure drop test plan. Inspect the seams. Drop each face onto concrete. Record cracks and test the latch.'
SIDE = 'Use separate samples for destructive drops.'
AGAIN = 'The test plan is above. What should change?'
TAG = '[[repeat:same]]'


def press(role, target):
    rid = str(uuid.uuid4())
    asyncio.run(role.handle(rid, 'Write it again', values={'regenerate': target}))
    return rid


def controls(record, rid):
    return [n for n in record.answer_of(rid).get('notes') or [] if 'repeat' in n or 'which' in n]


def test_regeneration_is_a_separate_person_message(monkeypatch):
    from tests.test_conversation_server_part import _mini_app

    sent = []

    class Writer:
        def writer(self, rid, message, **options):
            sent.append(options['regenerate'])
            return self

        async def begin(self):
            return {'seq': 3, 'writer': 'alive'}

    client = _mini_app(monkeypatch, trip=lambda *_: Writer())
    path = f'/brain/v2/chats/{uuid.uuid4()}/requests'
    body = {'id': str(uuid.uuid4()), 'message': 'Write it again', 'regenerate': str(uuid.uuid4())}
    for extra in [{'origin': 'retry'}, {'regenerate': True}, {'pictures': [str(uuid.uuid4())]},
                  {'confirmation': {'question': str(uuid.uuid4()), 'kind': 'style_confirm', 'accept': True}}]:
        assert client.post(path, json={**body, **extra}).status_code == 422
    assert client.post(path, json=body).status_code == 202
    assert sent == [body['regenerate']]
