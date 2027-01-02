"""A caller that writes the cost of its own calls (the answer's loop) is not metered a second time."""
from __future__ import annotations


def test_the_meter_leaves_a_call_metered_by_its_caller():
    from services.usage import meter
    assert meter._caller_meters.get() is False
    with meter.caller_meters():
        assert meter._caller_meters.get() is True
    assert meter._caller_meters.get() is False
