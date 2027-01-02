"""A change of a fact is asked again once when the database could not order it, and never after a refusal."""
import pytest


@pytest.mark.parametrize('code, attempts', [('40001', 2), ('42501', 1)])
def test_change_retries_only_one_serialization_failure(code, attempts):
    import asyncio
    from services.stated_facts.forget import change

    class Busy(Exception):
        pass

    calls = []

    class Client:
        def rpc(self, name, params):
            calls.append(name)
            error = Busy()
            error.code = code
            raise error

    with pytest.raises(Busy):
        asyncio.run(change(Client(), 'kalmex_fact_restore', {}))
    assert len(calls) == attempts
