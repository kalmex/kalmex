"""Rate limits and service logs: the EU copy of the logs (services/log_store.py): every stored line carries the
business, person and request or job id, so one search of kalmex_service_logs answers what one business
did; configure() keeps the EU copy when it sets the logs up again; no secrets or e-mail addresses."""
import logging
import time

from services import log_store, logs
from services.log_store import EuLogStore


def wait_for(cond, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_the_eu_copy_carries_the_business_and_survives_a_new_set_up(monkeypatch):
    got = []
    store = EuLogStore(writer=lambda rows: got.extend(rows), cleaner=lambda days: None, every=0.05, batch=1)
    monkeypatch.setenv('KALMEX_LOG_STORE', 'on')
    monkeypatch.setattr(log_store, '_installed', None)
    monkeypatch.setattr(log_store, 'EuLogStore', lambda **kw: store)
    root = logging.getLogger()
    try:
        assert logs.keep_eu_copy() is store and store in root.handlers
        logs.configure(process='web', force=True)
        assert store in root.handlers, 'configure() dropped the EU copy'
        from services.tenancy import workspace_context
        ws = '11111111-2222-4333-8444-555555555555'
        with workspace_context(ws):
            logging.getLogger('services.leads').warning('lead import failed for owner@example.com, key sk-ant-api03-%s',
                                                        'x' * 40)
        logging.getLogger('services.leads').warning('a line outside any business')
        assert wait_for(lambda: len(got) >= 2), got
        inside, outside = got[-2]['message'], got[-1]['message']
        assert f'workspace={ws}' in inside, inside
        assert 'owner@example.com' not in inside and 'x' * 40 not in inside, inside
        assert outside == 'a line outside any business', outside
    finally:
        root.removeHandler(store)
        store.close()
        logs.configure(process='web', force=True)
