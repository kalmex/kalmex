"""Seen in use, 16 Dec: "block my schedule for tomorrow 10am" with no calendar connected opened a plan card. The plan was written
without the calendar tool; after connecting, the same plan ran, made a task instead and failed. Three rules hold now."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from tests.chat_provider_fakes import act

CALENDAR = {'key': 'calendar_block', 'label': 'Calendar block', 'status': 'needs_connection', 'reason_code': 'not_connected',
            'way_forward_key': 'ability.way.connect', 'no_referral': False, 'tools': ['add_calendar_block'],
            'time_class': 'quick', 'needs': [], 'connection': 'google'}
MAIL = {**CALENDAR, 'key': 'send_email', 'label': 'Send email', 'tools': ['send_email']}


def delegated(*acts):
    return lambda c: [act('delegate', say='Started.', mode='long', title='Block calendar tomorrow',
                          brief='Block tomorrow at 10:00', acts=list(acts))]


def version(options):
    return {'plan': {'title': 'Block', 'tools': ['create_task'], 'steps': [], 'needs': [
        {'key': 'cal', 'kind': 'calendar', 'write': True, 'open': True, 'value': '', 'label': 'Calendar to use',
         'options': options}]}}


def test_a_site_already_given_is_read_again_though_it_carries_the_business_name():
    """Seen in use, 16 Dec: their own site was read, then refused seven messages later ("do it"), for holding the business name."""
    import asyncio
    from services.agent import search_privacy as sp
    from services.agent.work_read import PrivateSearchRefused
    ctx = NS(private_search=sp.PrivateReads(), turn_id='t', question='do it', background=False, language='en', timezone='UTC',
             now=datetime(2026, 12, 16, 8, tzinfo=timezone.utc))
    sp.context(ctx, None, None, [{'name': 'Example Studio'}, {'from': 'Dana Moreno <dana.moreno@example.test>'}])
    terms = 'https://example-studio.com/terms'
    with pytest.raises(PrivateSearchRefused):
        asyncio.run(sp.check_address(ctx, terms))
    sp.given_site(ctx, 'https://example-studio.com/')
    asyncio.run(sp.check_address(ctx, terms))
    sp.given_site(ctx, 'https://shop.example.test/dana-moreno')         # found by a search: it opens as it is
    asyncio.run(sp.check_address(ctx, 'https://shop.example.test/dana-moreno'))
    for held in ('https://other.com/example-studio', 'https://example-studio.com/?to=dana.moreno@example.test'):
        with pytest.raises(PrivateSearchRefused):
            asyncio.run(sp.check_address(ctx, held))
