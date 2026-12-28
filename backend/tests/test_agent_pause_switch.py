import uuid
from unittest.mock import MagicMock

from services.agent import autonomy

WS = str(uuid.uuid4())


def client(paused: bool, resumed: int = 0):
    c = MagicMock()
    held = [{'resumed': f'w{n}', 'left': resumed - n - 1} for n in range(resumed)] + [{'resumed': None, 'left': 0}]

    def rpc(name, params):
        r = MagicMock()
        r.execute.return_value.data = {'paused': paused} if name == 'kalmex_business_pause' else held.pop(0)
        return r
    c.rpc.side_effect = rpc
    t = c.table.return_value
    t.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
        {'modes': {}, 'paused': paused, 'paused_at': None, 'updated_at': None}]
    return c


def test_pause_is_one_database_change():
    c = client(True)
    out = autonomy.set_paused(c, WS, True)
    # one change; the read beside it names who paused
    assert [x.args for x in c.rpc.call_args_list if x.args[0] != 'kalmex_pause_name'] == [
        ('kalmex_business_pause', {'p_user': WS, 'p_paused': True})]
    c.table.assert_called_with(autonomy.TABLE)
    assert not [x for x in c.table.call_args_list if x.args and x.args[0] == 'user_settings']
    assert out['paused'] is True and 'background_unconfirmed' not in out


def test_resume_only_changes_the_business_pause():
    c = client(False, resumed=2)
    out = autonomy.set_paused(c, WS, False)
    names = [x.args[0] for x in c.rpc.call_args_list]
    assert names == ['kalmex_business_pause']
    assert out['paused'] is False


def test_a_pause_whose_answer_was_lost_is_asked_again(monkeypatch):
    """14 Dec, dry run: the database gave no answer once, and "Pause everything" was lost while the person believed it."""
    import httpx

    from services import db_retry
    monkeypatch.setattr(db_retry.time, 'sleep', lambda s: None)
    asked = []

    class Once(httpx.BaseTransport):
        def handle_request(self, request):
            asked.append(request.url.path)
            if len(asked) == 1:
                raise httpx.ReadTimeout('no answer', request=request)
            return httpx.Response(200, json={'paused': True})

    http = httpx.Client(transport=db_retry.RetryTransport(Once()), base_url='http://db')

    class C:
        def rpc(self, name, params):
            class Call:
                def execute(self):
                    return http.post(f'/rest/v1/rpc/{name}', json=params)
            return Call()
    monkeypatch.setattr(autonomy, 'settings', lambda client, ws: {'paused': True})
    assert autonomy.set_paused(C(), WS, True)['paused'] is True
    assert asked == ['/rest/v1/rpc/kalmex_business_pause'] * 2
