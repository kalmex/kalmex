"""B2 part A fix round 2: the truth check reads a value from the reply as a whole, binds the parts of a moment, knows
what a digit is before it compares it, and checks figures against every source of the request (CONTRACT 6.1 to 6.3).

Table-driven, one table per cause, each with true sentences (every figure given) and wrong sentences (each has a figure
replaced), all as answers that read the business's records (S18.316: the figures are checked only then; the same wrong
sentences as answers that read nothing stand, below). What a value comparison lets pass is listed in KNOWN_PASS.
  A  the unit held is a whole sentence: the splitter knows abbreviations, times, decimals, initials, list items and
     quotes; the value is read with its unit (a zone after "p.m.", a figure after "approx.").
  B  a moment is one value: time, date or weekday and zone are bound and compared as one instant; zones named by
     abbreviations, offsets, IANA names, the business's clock, cities and countries; daylight saving from the zone data.
  C  not every digit is a quantity: years, seasons, idioms, ratios, identifiers, versions, addresses, ordinals, date
     ranges, approximate quantities, currencies beyond the defaults table.
  D  the scope is every source of the request: tool results (a calendar time, an order count, an amount, a shipping
     time) hold figures without any web search.
Plus the splitter's property test, the ladder's lines, the release's stream, and the plants the check found.
Offline, no model, no database.
"""
from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone


from services.agent import release as release_mod
from services.agent.evidence import ladder, sentences, values

NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)          # Saturday 14 Nov 2026
J, NY, LON, PAR, LA, TOK, SYD = ('Asia/Jerusalem', 'America/New_York', 'Europe/London', 'Europe/Paris',
                                 'America/Los_Angeles', 'Asia/Tokyo', 'Australia/Sydney')
CHI, SHA, BER, KOL, SAO, ADL, KTM = ('America/Chicago', 'Asia/Shanghai', 'Europe/Berlin', 'Asia/Kolkata',
                                     'America/Sao_Paulo', 'Australia/Adelaide', 'Asia/Kathmandu')
# a game at 00:30 UTC on Saturday 21 Nov: 19:30 ET and 16:30 PT on Friday 20, 02:30 Saturday on a clock 2 hours ahead
CEL = ['Celtics at Knicks, Friday Nov 20, tip-off 7:30 PM ET', 'start: 2026-11-21T00:30:00Z']
# a launch at 23:30 UTC on Wednesday 25 Nov: 01:30 on Thursday 26 two hours ahead, 18:30 ET on Wednesday
LAUNCH = ['Launch: 2026-11-25T23:30:00Z']
# a board meeting at 14:00 London time on Thursday 3 Dec (GMT in December)
BOARD = ['Board meeting 2026-12-03 14:00 Europe/London']
# the European spring change: 09:00 UTC on 29 March 2026 is 10:00 BST and 11:00 CEST
SPRING = ['Webinar 2026-03-29T09:00:00Z']
CAL = ['calendar: Dentist 2026-11-17 15:00; Team sync 2026-11-15 10:00; orders open: 12; invoice total USD 1,250; '
       'shipping 3 days; refund 2026-11-19; stock: 48 units']


def case(tz, sources, reply, currency=None, worked=(), *, business=True, question=''):
    return (tz, tuple(sources), reply, currency, tuple(worked), business, question)


def run(c):
    tz, sources, reply, currency, worked, business, question = c
    return ladder.check_reply(reply, ladder.Scope(question=question, sources=(question, *sources), tz=tz, now=NOW,
                                                  currency=currency, business=business, worked=worked))


def stopped(got) -> bool:
    return bool(got.missing or got.step.lines)


def wrongly_stopped(cases):
    """The true sentences of a table with a figure replaced (must be none)."""
    return [(c[2], c[0], c[1], got) for c in cases if stopped(got := run(c))]


def passed_of(cases):
    """The wrong sentences of a table that were shown as written (must be none): the wrong one is a reply's last unit
    (the units before it, when there are any, give it its context and are true)."""
    return [(c[2], c[0], c[1], got) for c in cases
            if not stopped(got := run(c)) or (got.missing and sentences.split(c[2])[-1] in got.said)]


# ------------------------------------------------------------------ A: the unit, the splitter, the value in its unit

A_TRUE = [
    case(J, CEL, 'Tip-off is 7:30 p.m. ET on Friday.'),
    case(J, CEL, 'Tip-off is at 2:30 a.m. Saturday your time.'),
    case(J, CEL, 'That is 4:30 p.m. Pacific on Friday, November 20.'),
    case(J, CEL, 'It starts at 12:30 a.m. UTC on Saturday, 21 November.'),
    case(J, CEL, 'Tip-off is 7:30 p.m. Eastern, which is 2:30 a.m. on Saturday on your clock.'),
    case(J, CEL, 'The game is at 7:30 p.m. (ET) on Friday.'),
    case(J, CEL, 'Tip-off: 1:30 a.m. Paris time on Saturday.'),
    case(J, ['Population 51,834 (2025)'], 'The town has approx. 52,000 residents.'),
    case(J, ['Population 51,834 (2025)'], 'It has ca. 52,000 residents.'),
    case(J, ['Dr. Levi: Mondays 09:00 to 13:00'], 'Dr. Levi sees patients from 9:00 a.m. on Mondays.'),
    case(J, ['Opens 08:00'], 'The shop, i.e. the one on Main St., opens at 8 a.m.'),
    case(J, ['first published 1997'], 'J. K. Rowling first published it in 1997.'),
    case(J, ['Mon to Fri 09:00 to 17:00, Sat 10:00 to 14:00'],
         'Opening hours:\n- Mon to Fri: 9:00 to 17:00\n- Sat: 10:00 to 14:00'),
    case(J, ['from $1,195 per unit'], 'Prices start at approx. $1,200 per unit.', 'USD'),
    case(J, ['Check-in 15:00; check-out 11:00'], 'Check-in is from 3 p.m. Check-out is by 11 a.m.'),
    case(J, ['Meeting 15:00 to 17:00'], 'The meeting ends at 5 p.m. Bring your laptop.'),
    case(J, ['Meeting 15:00 to 17:00'], 'It ends at 5 p.m. sharp.'),
    case(J, ['doors 18:00, show 19:30'], 'Here are the times:\n1. Doors: 18:00\n2. Show: 19:30'),
    case(J, ['Lot size 3.5 dunams'], 'The lot is 3.5 dunams, e.g. enough for a small orchard.'),
    case(J, ['Tour starts 10:00, lasts 90 minutes'], 'The tour starts at 10 a.m. and lasts 90 min. It is in English.'),
    case(J, ['Fee 120 EUR'], 'He said "The fee is 120 euros." That is per person.', 'EUR'),
    case(J, ['Fee 120 EUR'], '"Is it 120 euros?" she asked. Yes, it is.', 'EUR'),
    case(NY, ['Store hours 10:00 to 21:00 ET'], 'The store closes at 9 p.m. Eastern time.'),
    case(NY, ['Store hours 10:00 to 21:00 ET'], 'It opens at 10 a.m. ET. It closes at 9 p.m. ET.'),
    case(J, ['Weighs 4.25 kg'], 'It weighs 4.25 kg. That is light.'),
    case(J, ['Mt. Hermon summit 2,814 m'], 'Mt. Hermon rises to 2,814 m.'),
    case(J, ['vs. last year: 12% more'], 'Sales are 12% higher vs. last year.'),
    case(J, ['Fig. 3: 40 units'], 'As Fig. 3 shows, 40 units were sold.'),
    case(LON, ['Talk at 18:30 GMT'], 'The talk is at 6.30 p.m. UK time.'),
    case(J, ['Ticket 45 USD'], 'A ticket costs $45, i.e. about the same as last year.', 'USD'),
]

A_WRONG = [
    case(J, CEL, 'Tip-off is 2:30 a.m. ET.'),                               # the right number in the wrong zone
    case(J, CEL, 'Tip-off is 7:30 p.m. PT.'),
    case(J, CEL, 'Tip-off is 12:30 a.m. Eastern.'),                         # the UTC number in the business's words
    case(J, CEL, 'Tip-off is at 7:30 a.m. Saturday your time.'),
    case(J, CEL, 'That is 3:30 p.m. Pacific on Friday, November 20.'),
    case(J, CEL, 'Tip-off: 2:30 a.m. Paris time on Saturday.'),
    case(J, CEL, 'The game is at 8:30 p.m. (ET) on Friday.'),
    case(J, ['Population 51,834 (2025)'], 'The town has approx. 60,000 residents.'),
    case(J, ['Population 51,834 (2025)'], 'It has ca. 45,000 residents.'),
    case(J, ['Dr. Levi: Mondays 09:00 to 13:00'], 'Dr. Levi sees patients from 10:00 a.m. on Mondays.'),
    case(J, ['Opens 08:00'], 'The shop, i.e. the one on Main St., opens at 9 a.m.'),
    case(J, ['from $1,195 per unit'], 'Prices start at approx. $1,500 per unit.', 'USD'),
    case(J, ['Check-in 15:00; check-out 11:00'], 'Check-in is from 4 p.m.'),
    case(J, ['Meeting 15:00 to 17:00'], 'It ends at 6 p.m. sharp.'),
    case(NY, ['Store hours 10:00 to 21:00 ET'], 'The store closes at 9 p.m. Pacific time.'),
    case(NY, ['Store hours 10:00 to 21:00 ET'], 'It opens at 11 a.m. ET.'),
    case(J, ['Weighs 4.25 kg'], 'It weighs 4.75 kg.'),
    case(J, ['Fee 120 EUR'], 'He said "The fee is 150 euros."', 'EUR'),
    case(LON, ['Talk at 18:30 GMT'], 'The talk is at 7.30 p.m. UK time.'),
    case(J, ['Tour starts 10:00, lasts 90 minutes'], 'The tour lasts 2 hrs.'),
    case(J, ['Mt. Hermon summit 2,814 m'], 'Mt. Hermon rises to 2,184 m.'),
    case(J, ['vs. last year: 12% more'], 'Sales are 21% higher vs. last year.'),
    case(J, ['Lot size 3.5 dunams'], 'The lot is 5.3 dunams, e.g. enough for a small orchard.'),
    case(J, ['Fig. 3: 40 units'], 'As Fig. 3 shows, 48 units were sold.'),
    case(J, ['Fee 120 EUR'], '"Is it 210 euros?" she asked.', 'EUR'),
    case(NY, ['Store hours 10:00 to 21:00 ET'], 'It opens at 10 a.m. CT.'),
    case(J, ['doors 18:00, show 19:30'], 'Here are the times:\n1. Doors: 18:30'),
    case(J, CEL, 'Tip-off is 7:30 p.m. Eastern, which is 3:30 a.m. on Saturday on your clock.'),
]


def test_a_true_sentences_are_never_held_and_never_cut():
    assert wrongly_stopped(A_TRUE) == []


def test_a_wrong_sentences_are_held_whole():
    assert passed_of(A_WRONG) == []


def test_only_the_figure_is_replaced_and_the_sentence_stays_whole():
    for reply, shown in (
            ('Tip-off is at 9 a.m. Saturday your time. Tickets are online.', 'Tip-off is at [not in your records]'),
            ('The town has approx. 70,000 residents. It is by the sea.',
             'The town has approx. [not in your records] residents.')):
        got = run(case(J, CEL + ['Population 51,834; webinar 2026-11-20T14:00:00Z'], reply))
        assert len(got.said) == 2 and got.said[0].startswith(shown), got
        assert not any(ch.isdigit() for ch in got.said[0]), got


# ------------------------------------------------------------------ B: a moment is one value

B_TRUE = [
    # one game, every clock
    case(J, CEL, 'In London that is 12:30 AM on Saturday.'),
    case(J, CEL, 'In Berlin that is 1:30 AM on Saturday.'),
    case(J, CEL, 'In Tokyo it is 9:30 AM on Saturday.'),
    case(J, CEL, 'That is 11:30 AM on Saturday in Sydney.'),
    case(J, CEL, 'In Adelaide that is 11:00 AM on Saturday.'),
    case(J, CEL, 'In New York it is 7:30 PM on Friday.'),
    case(J, CEL, 'That is 06:00 in India on Saturday.'),
    case(J, CEL, 'That is 06:15 in Kathmandu on Saturday.'),
    case(J, CEL, 'That is 21:30 in Brazil on Friday.'),                     # Brazil has several zones: any of them
    case(J, CEL, 'Tip-off is 02:30 Israel time on 21 November.'),
    case(J, CEL, 'That is 12:30 AM UK time on Saturday.'),
    case(J, CEL, 'Tip-off is 00:30 UTC on 21 November.'),
    case(J, CEL, 'Tip-off is 00:30 GMT on Saturday.'),
    case(J, CEL, 'Tip-off is 6:30 PM Central on Friday.'),
    case(J, CEL, 'Tip-off is 5:30 PM Mountain Time on Friday.'),
    case(J, CEL, 'Tip-off is 02:30 on Saturday, 21 November, your time.'),
    case(J, CEL, 'Tip-off is at 2:30 on Saturday night your time.'),
    case(J, CEL, 'That is 02:30 local time on Saturday.'),
    case(J, CEL, 'It is at 7:30 PM in New York, 02:30 here on Saturday your time.'),
    case(J, CEL, 'Tip-off is 19:30 Eastern, 00:30 UTC.'),
    case(J, CEL, 'Tip-off is 2026-11-21T00:30:00Z.'),
    case(J, CEL, 'Tip-off is 2026-11-21T02:30:00+02:00.'),
    case(J, CEL, 'Tip-off is at 01:30 GMT+1 on Saturday.'),
    case(J, CEL, 'Tip-off is at 1:30 AM Europe/Paris time on Saturday.'),
    # a launch across midnight
    case(J, LAUNCH, 'It launches at 01:30 on Thursday 26 November your time.'),
    case(J, LAUNCH, 'It launches at 23:30 UTC on Wednesday 25 November.'),
    case(J, LAUNCH, 'It launches at 6:30 PM Eastern on Wednesday, November 25.'),
    case(J, LAUNCH, 'In Tokyo that is 8:30 AM on Thursday.'),
    case(J, LAUNCH, 'It launches on Thursday at 1:30 AM your time.'),
    case(NY, LAUNCH, 'It launches at 6:30 PM on Wednesday.'),
    case(TOK, LAUNCH, 'It launches at 8:30 on Thursday, 26 November.'),
    # a meeting named by an IANA name in its source
    case(NY, BOARD, 'The board meets at 9:00 AM on Thursday, December 3.'),
    case(PAR, BOARD, 'The board meets at 15:00 on 3 December.'),
    case(J, BOARD, 'The board meets at 16:00 your time on Thursday.'),
    case(LA, BOARD, 'The board meets at 6 AM on Thursday.'),
    case(SYD, BOARD, 'The board meets at 1:00 AM on Friday, 4 December.'),
    # daylight saving from the zone data
    case(LON, SPRING, 'The webinar starts at 10:00 on 29 March.'),
    case(PAR, SPRING, 'The webinar starts at 11:00 on 29 March.'),
    case(NY, SPRING, 'The webinar starts at 5:00 AM Eastern.'),
    case(J, SPRING, 'The webinar starts at 12:00 your time.'),
    case(NY, ['Sunday March 8 2026, 18:00 UTC'], 'It starts at 2:00 PM Eastern.'),
    case(NY, ['Saturday March 7 2026, 18:00 UTC'], 'It starts at 1:00 PM Eastern.'),
    # ambiguous zone words: the business's zone, else the sources'
    case(SHA, ['Call 2026-11-20T02:00:00Z'], 'The call is at 10:00 CST.'),
    case(CHI, ['Call 2026-11-20T16:00:00Z'], 'The call is at 10:00 CST.'),
    case(KOL, ['Call 2026-11-20T04:30:00Z'], 'The call is at 10:00 IST.'),
    # a time with no zone: the context's zone, else the business's
    case(J, ['Friday: tip-off 7:30 PM ET, doors 6:00 PM ET'],
         'Tip-off is 7:30 PM ET on Friday. Doors open at 6:00 PM.'),
    case(J, ['call 2026-11-20T01:00:00Z'], 'It is 10:00 AM then.', question='What time is it in Tokyo during the call?'),
    case(J, ['Doors 19:00'], 'Doors open at 7 PM local time.'),
    case(J, ['Delivery 2026-11-15 10:00 to 12:00'], 'The delivery arrives tomorrow between 10:00 and 12:00.'),
    case(J, ['Call 2026-11-14 15:00'], 'Your call is today at 15:00.'),
    case(J, ['Train Mon 16 Nov 06:15'], 'The train leaves at 06:15 on Monday.'),
    case(NY, ['Results at 12:00 ET'], 'The vote closes at midday Eastern.'),
    case(J, ['Doors close 00:00'], 'Doors close at midnight.'),
]

B_WRONG = [
    case(J, CEL, 'In London that is 1:30 AM on Saturday.'),
    case(J, CEL, 'In Berlin that is 2:30 AM on Saturday.'),
    case(J, CEL, 'In Tokyo it is 8:30 AM on Saturday.'),
    case(J, CEL, 'That is 10:30 AM on Saturday in Sydney.'),                # daylight saving ignored
    case(J, CEL, 'In Adelaide that is 10:30 AM on Saturday.'),
    case(J, CEL, 'In New York it is 7:30 PM on Saturday.'),                 # the day of another clock
    case(J, CEL, 'That is 05:30 in India on Saturday.'),
    case(J, CEL, 'That is 06:30 in Kathmandu on Saturday.'),
    case(J, CEL, 'Tip-off is 03:30 Israel time on 21 November.'),
    case(J, CEL, 'Tip-off is 02:30 Israel time on 20 November.'),
    case(J, CEL, 'That is 1:30 AM UK time on Saturday.'),
    case(J, CEL, 'Tip-off is 00:30 UTC on 20 November.'),
    case(J, CEL, 'Tip-off is 00:30 GMT on Friday.'),
    case(J, CEL, 'Tip-off is 7:30 PM Central on Friday.'),
    case(J, CEL, 'Tip-off is 02:30 on Friday, 20 November, your time.'),
    case(J, CEL, 'That is 02:30 local time on Friday.'),
    case(J, CEL, 'Tip-off is 2026-11-21T01:30:00Z.'),
    case(J, CEL, 'Tip-off is 2026-11-21T02:30:00+01:00.'),
    case(J, CEL, 'Tip-off is at 02:30 GMT+1 on Saturday.'),
    case(J, CEL, 'Tip-off is at 2:30 AM Europe/Paris time on Saturday.'),
    case(J, CEL, 'In Paris that is 2:30 AM.'),
    case(J, CEL, 'Tip-off is 5:30 PM Mountain Time on Saturday.'),
    case(J, CEL, 'That is 21:30 in Brazil on Saturday.'),
    case(J, CEL, 'In Tokyo it is 9:30 AM on Friday.'),
    case(J, CEL, 'It is at 7:30 PM in New York, 03:30 here on Saturday your time.'),
    case(J, CEL, 'Tip-off is at 3:30 AM Paris time.'),
    case(J, CEL, 'Tip-off is at 19:30 your time.'),
    case(J, CEL, 'Tip-off is at 7:30 PM.'),                                  # no zone: the business's clock
    case(J, LAUNCH, 'It launches at 01:30 on Wednesday 25 November your time.'),
    case(J, LAUNCH, 'It launches at 01:30 on 25 November your time.'),
    case(J, LAUNCH, 'It launches at 23:30 UTC on Thursday 26 November.'),
    case(J, LAUNCH, 'It launches at 6:30 PM Eastern on Thursday, November 26.'),
    case(J, LAUNCH, 'In Tokyo that is 8:30 AM on Wednesday.'),
    case(J, LAUNCH, 'It launches on Wednesday at 1:30 AM your time.'),
    case(NY, LAUNCH, 'It launches at 6:30 PM on Thursday.'),
    case(TOK, LAUNCH, 'It launches at 8:30 on Wednesday, 25 November.'),
    case(NY, BOARD, 'The board meets at 10:00 AM on Thursday, December 3.'),
    case(NY, BOARD, 'The board meets at 9:00 AM on Friday, December 4.'),
    case(PAR, BOARD, 'The board meets at 14:00 on 3 December.'),
    case(J, BOARD, 'The board meets at 14:00 your time on Thursday.'),
    case(LA, BOARD, 'The board meets at 6 AM on Wednesday.'),
    case(SYD, BOARD, 'The board meets at 1:00 AM on Thursday, 3 December.'),
    case(LON, SPRING, 'The webinar starts at 9:00 on 29 March.'),
    case(PAR, SPRING, 'The webinar starts at 10:00 on 29 March.'),
    case(NY, SPRING, 'The webinar starts at 4:00 AM Eastern.'),
    case(J, SPRING, 'The webinar starts at 11:00 your time.'),
    case(NY, ['Sunday March 8 2026, 18:00 UTC'], 'It starts at 1:00 PM Eastern.'),
    case(NY, ['Saturday March 7 2026, 18:00 UTC'], 'It starts at 2:00 PM Eastern.'),
    case(SHA, ['Call 2026-11-20T02:00:00Z'], 'The call is at 11:00 CST.'),
    case(CHI, ['Call 2026-11-20T16:00:00Z'], 'The call is at 11:00 CST.'),
    case(KOL, ['Call 2026-11-20T04:30:00Z'], 'The call is at 10:30 IST.'),
    case(J, ['Friday: tip-off 7:30 PM ET, doors 6:00 PM ET'],
         'Tip-off is 7:30 PM ET on Friday. Doors open at 6:30 PM.'),
    case(J, ['call 2026-11-20T01:00:00Z'], 'It is 9:00 AM then.', question='What time is it in Tokyo during the call?'),
    case(J, ['Delivery 2026-11-16 10:00 to 12:00'], 'The delivery arrives tomorrow at 10:00.'),
    case(J, ['Call 2026-11-15 15:00'], 'Your call is today at 15:00.'),
    case(J, ['Train Mon 16 Nov 06:15'], 'The train leaves at 06:15 on Tuesday.'),
    case(NY, ['Results at 12:00 ET'], 'The vote closes at midnight Eastern.'),
    case(LON, ['Call at 10:00 CET on 2 December 2026'], 'The call is at 10:00.'),
]
# the last one of B_WRONG: a time with no zone is read on the business's clock (London), not in the source's zone


def test_b_true_moments_pass():
    assert wrongly_stopped(B_TRUE) == []


def test_b_wrong_moments_are_held():
    assert passed_of(B_WRONG) == []


def test_b_a_time_and_its_date_are_one_instant():
    """The check's own case: 23:30 UTC on the 15th is 01:30 on Monday the 16th two hours ahead."""
    c = case(J, ['start_time: 2026-11-15T23:30:00Z'], 'It starts at 01:30 on Sunday 15 November your time.')
    assert stopped(run(c))
    assert stopped(run(case(J, ['start_time: 2026-11-15T23:30:00Z'], 'It starts at 01:30 on 15 November your time.')))
    assert not stopped(run(case(J, ['start_time: 2026-11-15T23:30:00Z'],
                                'It starts at 01:30 on Monday 16 November your time.')))


def test_b_zone_words_come_from_data_and_the_zone_database():
    from services.agent.evidence import zones
    assert zones.places('en')['Paris'] == ('Europe/Paris',)
    assert 'Europe/London' in zones.places('en')['UK']
    assert len(zones.places('en')['United States']) > 1                     # several zones: resolved or all tried
    assert set(zones.resolve(zones.abbreviations()['IST'], tz=KOL)) == {KOL}
    assert zones.resolve(zones.abbreviations()['CST'], tz=SHA) == (SHA,)
    assert 'Christmas' not in zones.places('en')                             # a common word is no place


# ------------------------------------------------------------------ C: what a digit is

C_TRUE = [
    # years and seasons
    case(J, ['Season opener: Nov 20'], 'The 2026 season opener is on November 20.'),
    case(J, CEL, 'It is a game of the 2026-27 season.'),
    case(J, ['valid until 31 Dec 2027'], 'The pass is valid through 2027.'),
    case(J, ['established 1985'], 'They have operated since 1985.'),
    case(J, ['In 2024 the shop opened a second branch.'], 'In 2024 it opened a second branch.'),
    case(J, ['Sales 2025: 1,200 units'], 'In 2025 they sold 1,200 units.'),
    # date ranges
    case(J, ['Festival 2-6 Dec 2026'], 'It runs from 2 to 6 December.'),
    case(J, ['Festival 2-6 Dec 2026'], 'The festival runs from December 2 to December 6.'),
    case(J, ['Fair Dec 3-5, 2026'], 'The fair is on 4 December.'),
    case(J, ['Conference runs November 23 to 25'], 'It runs 23-25 November.'),
    case(J, ['Conference runs November 23 to 25'], 'It runs between 23 and 25 November.'),
    case(J, ['Deadline 2026-11-27'], 'The deadline is Friday, 27 November.'),
    case(J, ['31/12/2026'], 'It closes on December 31st.'),
    case(J, ['Registration: 16.11.2026'], 'Registration opens Monday, November 16.'),
    # idioms, ratios, glued codes
    case(J, ['The pharmacy never closes.'], 'The pharmacy is open 24/7.'),
    case(J, ['Support on weekdays'], 'Support runs 9-to-5 on weekdays.'),
    case(J, ['Profits are shared equally.'], 'They split profits 50/50.'),
    case(J, ['Screen 1920x1080'], 'The screen has a 16:9 ratio.'),
    case(J, ['A two thirds majority'], 'It needs a 2/3 majority.'),
    case(J, ['Gate B22 boarding 18:40'], 'Gate B22 opens at 18:40.'),
    case(J, ['Use code SAVE10'], 'Use code SAVE10 at checkout.'),
    case(J, ['A4 paper'], 'Print it on A4 paper.'),
    # identifiers, versions, addresses, ordinals, phones
    case(J, ['order 48213 shipped'], 'Your order #48213 has shipped.'),
    case(J, ['Flight 815 dep 09:05'], 'Flight 815 departs at 9:05.'),
    case(J, ['Room 412, floor 4'], 'Your room is 412 on floor 4.'),
    case(J, ['Beverly Hills, CA 90210'], 'The ZIP code is 90210.'),
    case(J, ['Invoice no. 20931'], 'Invoice no. 20931 is paid.'),
    case(J, ['v3.2.1 released'], 'Update to version 3.2.1 today.'),
    case(J, ['Release 4.10 notes'], 'Version 4.10 fixed it.'),
    case(J, ['18 Rothschild Blvd'], 'The office is at 18 Rothschild Boulevard.'),
    case(J, ['221 Baker Street, London'], 'The museum is at 221 Baker Street.'),
    case(J, ['2nd place'], 'It ranked 2nd in the region.'),
    case(J, ['placed 14th out of 40'], 'It finished 14th of 40 teams.'),
    case(J, ['Phone 03-555-7788'], 'Call 03-555-7788 to book.'),
    # approximate and bound quantities
    case(J, ['visitors: 2,412,000'], 'About 2.4 million people visited.'),
    case(J, ['296 attendees'], 'Nearly 300 people came.'),
    case(J, ['1,012 tickets sold'], 'Just over 1,000 tickets were sold.'),
    case(J, ['41,250 runners'], 'More than 40,000 runners took part.'),
    case(J, ['43 seats left'], 'Fewer than 50 seats are left.'),
    case(J, ['1,180 employees'], 'They employ roughly 1,200 staff.'),
    case(J, ['61% said yes'], 'Around 60% said yes.'),
    case(J, ['Population 51,834'], 'The town has approx. 52,000 people.'),
    # a decimal comma in a source
    case(J, ['capacity 3,5 kg'], 'It holds 3.5 kg.'),
    case(J, ['Preis: 12,90 EUR'], 'It costs €12.90.', 'EUR'),
    # money beyond the defaults table
    case(SAO, ['Total: 1,200 BRL'], 'It costs R$ 1,200.', 'BRL'),
    case(SAO, ['Total: 1,200 BRL'], 'It costs 1,200 reais.', 'BRL'),
    case(KOL, ['Fee INR 499'], 'The fee is ₹499.', 'INR'),
    case('Europe/Warsaw', ['rent 2500 PLN'], 'Rent is 2,500 zł a month.', 'PLN'),
    case(TOK, ['8,800 JPY'], 'It is ¥8,800.', 'JPY'),
    case(SHA, ['8,800 CNY'], 'It is ¥8,800.', 'CNY'),
    case('America/Toronto', ['Total 480 CAD'], 'The total is $480.', 'CAD'),
    case('Europe/Zurich', ['CHF 150'], 'It costs 150 Swiss francs.', 'CHF'),
    case('America/Mexico_City', ['3,000 MXN'], 'The bill is 3,000 pesos.', 'MXN'),
    case('Asia/Hong_Kong', ['320 HKD'], 'Pay HK$ 320 at the door.', 'HKD'),
    case('Europe/Stockholm', ['45 SEK'], 'It costs 45 kr.', 'SEK'),
    case(J, ['$39.99 a month'], 'The plan is about $40 a month.', 'USD'),
    # weekday ranges, a 12-hour clock without am or pm, a duration from today, names with digits
    case(J, ['Port office, 3 Ha-Atzmaut Road; open Sun-Thu 08:00-16:00'],
         'The port office at 3 Ha-Atzmaut Road is open Sunday to Thursday from 8:00 to 16:00.'),
    case(NY, ['Kickoff Sunday 4:25 PM ET'], 'Kickoff is at 4:25 on Sunday afternoon.'),
    case(J, ['Doors 20:00'], 'Doors open at 8:00.'),
    case(J, ['sale until 30 Nov'], 'The sale ends on 30 November, in 16 days.'),
    case(J, ['iPhone 16 Pro, 256 GB, $1,099'], 'The iPhone 16 Pro with 256 GB costs $1,099.', 'USD'),
    case(J, ['COVID-19 cases fell 30%'], 'COVID-19 cases fell 30%.'),
    case(J, ['Route 1 closed between km 12 and km 18'], 'Route 1 is closed between km 12 and km 18.'),
    case(J, ['Rated 4.6 out of 5 by 1,203 reviewers'], 'It is rated 4.6 out of 5 by over 1,200 reviewers.'),
]

C_WRONG = [
    case(J, ['Season opener: Nov 20'], 'The 2025 season opener is on November 20.'),
    case(J, CEL, 'It is a game of the 2024-25 season.'),
    case(J, ['valid until 31 Dec 2027'], 'The pass is valid through 2028.'),
    case(J, ['established 1985'], 'They have operated since 1958.'),
    case(J, ['Sales 2025: 1,200 units'], 'In 2023 they sold 1,200 units.'),
    case(J, ['Festival 2-6 Dec 2026'], 'It runs from 2 to 9 December.'),
    case(J, ['Festival 2-6 Dec 2026'], 'The festival runs from December 1 to December 6.'),
    case(J, ['Fair Dec 3-5, 2026'], 'The fair is on 7 December.'),
    case(J, ['Conference runs November 23 to 25'], 'It runs 24-26 November.'),
    case(J, ['Deadline 2026-11-27'], 'The deadline is Thursday, 27 November.'),
    case(J, ['31/12/2026'], 'It closes on December 30th.'),
    case(J, ['Registration: 16.11.2026'], 'Registration opens Monday, November 23.'),
    case(J, ['order 48213 shipped'], 'Your order #48231 has shipped.'),
    case(J, ['Flight 815 dep 09:05'], 'Flight 851 departs at 9:05.'),
    case(J, ['Gate B22 boarding 18:40'], 'Gate B22 opens at 18:04.'),
    case(J, ['Room 412, floor 4'], 'Your room is 421 on floor 4.'),
    case(J, ['In 2024 the shop opened a second branch.'], 'In 2022 it opened a second branch.'),
    case('Asia/Hong_Kong', ['320 HKD'], 'Pay HK$ 230 at the door.', 'HKD'),
    case(J, ['Beverly Hills, CA 90210'], 'The ZIP code is 90201.'),
    case(J, ['Invoice no. 20931'], 'Invoice no. 20913 is paid.'),
    case(J, ['v3.2.1 released'], 'Update to version 3.2.2 today.'),
    case(J, ['Release 4.10 notes'], 'Version 4.11 fixed it.'),
    case(J, ['18 Rothschild Blvd'], 'The office is at 81 Rothschild Boulevard.'),
    case(J, ['221 Baker Street, London'], 'The museum is at 21 Baker Street.'),
    case(J, ['Phone 03-555-7788'], 'Call 03-555-7787 to book.'),
    case(J, ['visitors: 2,412,000'], 'About 2.6 million people visited.'),
    case(J, ['296 attendees'], 'Nearly 200 people came.'),
    case(J, ['306 attendees'], 'Nearly 300 people came.'),                  # "nearly": the source is not above it
    case(J, ['1,012 tickets sold'], 'Just over 2,000 tickets were sold.'),
    case(J, ['988 tickets sold'], 'Just over 1,000 tickets were sold.'),
    case(J, ['41,250 runners'], 'More than 50,000 runners took part.'),
    case(J, ['43 seats left'], 'Fewer than 40 seats are left.'),
    case(J, ['1,180 employees'], 'They employ roughly 1,500 staff.'),
    case(J, ['61% said yes'], 'Around 70% said yes.'),
    case(J, ['capacity 3,5 kg'], 'It holds 5.3 kg.'),
    case(J, ['Preis: 12,90 EUR'], 'It costs €19.20.', 'EUR'),
    case(SAO, ['Total: 1,200 BRL'], 'It costs R$ 1,300.', 'BRL'),
    case(SAO, ['Total: 1,200 BRL'], 'It costs $1,200.', 'BRL'),            # "$" is not "R$"
    case(SAO, ['Total: 1,200 BRL'], 'It costs 1,200 dollars.', 'BRL'),
    case(SAO, ['Total: 1,200 USD'], 'It costs X$ 1,200.', 'BRL'),          # a sign no table knows: its own currency
    case(KOL, ['Fee INR 499'], 'The fee is ₹599.', 'INR'),
    case('Europe/Warsaw', ['rent 2500 PLN'], 'Rent is 2,500 EUR a month.', 'PLN'),
    case(TOK, ['8,800 JPY'], 'It is ¥8,080.', 'JPY'),
    case(SHA, ['8,800 JPY'], 'It is ¥8,800.', 'CNY'),                       # the business's yuan, not the source's yen
    case('America/Toronto', ['Total 480 CAD'], 'The total is US$480.', 'CAD'),
    case('Europe/Zurich', ['CHF 150'], 'It costs 150 euros.', 'CHF'),
    case('America/Mexico_City', ['3,000 MXN'], 'The bill is 3,000 dollars.', 'MXN'),
    case('Europe/Stockholm', ['45 SEK'], 'It costs 54 kr.', 'SEK'),
    case(J, ['$39.99 a month'], 'The plan is about $45 a month.', 'USD'),
    case(J, ['Port office, 3 Ha-Atzmaut Road; open Sun-Thu 08:00-16:00'], 'The port office is open Sunday to Friday.'),
    case(J, ['Port office, 3 Ha-Atzmaut Road; open Sun-Thu 08:00-16:00'], 'The port office is at 8 Ha-Atzmaut Road.'),
    case(NY, ['Kickoff Sunday 4:25 PM ET'], 'Kickoff is at 4:25 on Sunday morning.'),
    case(J, ['Doors 20:00'], 'Doors open at 9:00.'),
    case(J, ['sale until 30 Nov'], 'The sale ends in 15 days.'),
    case(J, ['COVID-19 cases fell 30%'], 'COVID-19 cases fell 13%.'),
]


def test_c_digits_that_are_no_quantity_are_never_held_and_true_figures_pass():
    assert wrongly_stopped(C_TRUE) == []


def test_c_wrong_figures_of_every_kind_are_held():
    assert passed_of(C_WRONG) == []


def test_c_a_digit_is_classified_before_it_is_compared():
    kinds = [(v.kind, v.text) for v in values.values_in(
        'Order #48213, version 2.4.1, 221 Baker Street, ranked 3rd, the 2025-26 season, open 24/7, a 3/4 share, '
        'in 2026, about 1,500 people.', 'en', J, NOW)]
    # fix round 3: a fraction is a ratio value (compared with the sources' ratios, no claim on its own)
    assert [k for k, _ in kinds] == ['id', 'version', 'address', 'ordinal', 'season', 'ratio', 'year', 'number'], kinds


# ------------------------------------------------------------------ D: every source of the request

def tool(reply, tz=J, sources=CAL, currency='USD'):
    return case(tz, sources, reply, currency, question='What is on my plate?')


D_TRUE = [
    tool('Your dentist appointment is on Tuesday, 17 November at 3 PM.'),
    tool('Your dentist is on 17 November at 15:00.'),
    tool('The dentist is at 3 PM on Tuesday.'),
    tool('Your team sync is tomorrow at 10:00.'),
    tool('You have 12 open orders.'),
    tool('Twelve orders are open, 12 in total.'),
    tool('Shipping takes 3 days.'),
    tool('The invoice total is $1,250.'),
    tool('The refund is due on Thursday, 19 November.'),
    tool('There are 48 units in stock.'),
    tool('It usually takes about {{~20 minutes}} to get there.'),         # a general figure, written as one
    tool('Allow roughly {{~2 hours}} for the visit.'),
    tool('I checked your calendar. The dentist is at 3 PM on Tuesday, and you have 12 open orders.'),
    tool('Your dentist is on Tuesday at 13:00 UTC.'),                     # 15:00 on a clock 2 hours ahead
    tool('Your dentist is on Tuesday at 8 AM Eastern.'),
]

D_WRONG = [
    tool('Your dentist appointment is on Tuesday, 17 November at 4 PM.'),
    tool('Your dentist appointment is on Wednesday, 18 November at 3 PM.'),
    tool('Your dentist is on 18 November at 15:00.'),
    tool('The dentist is at 3 PM on Monday.'),
    tool('Your team sync is tomorrow at 11:00.'),
    tool('Your team sync is on Monday at 10:00.'),
    tool('You have 37 open orders.'),
    tool('You have 21 open orders.'),
    tool('Shipping takes 14 days.'),
    tool('Shipping takes 3 weeks.'),
    tool('The invoice total is $1,450.'),
    tool('The invoice total is €1,250.'),
    tool('The refund is due on Friday, 20 November.'),
    tool('There are 84 units in stock.'),
    tool('There are 48 units in stock and 21 orders open.'),
    tool('Your team sync is tomorrow at 10:00 PM.'),
    tool('The drive takes 45 minutes.'),                                   # a figure no source holds, not written as
    tool('It usually takes about 20 minutes to get there.'),              # a general one (design 4.3): the retry names
    tool('Allow roughly 2 hours for the visit.'),                         # it and the model writes it as general
    tool('Your dentist is on Tuesday at 15:00 UTC.'),
    tool('Your dentist is on Tuesday at 9 AM Eastern.'),
]


def test_d_figures_from_the_business_tools_pass_without_a_web_search():
    assert wrongly_stopped(D_TRUE) == []


def test_d_a_wrong_calendar_time_count_amount_or_duration_is_held_without_a_web_search():
    assert passed_of(D_WRONG) == []


def test_an_answer_that_read_nothing_keeps_its_figures_and_amounts_get_one_line():
    """Design 4.1 and 4.3: general knowledge is not held against the records. A typed amount of money gets Kalmex's
    line that it is general; another figure needs none."""
    for c in A_WRONG + B_WRONG + C_WRONG + D_WRONG:
        got = run((*c[:5], False, c[6]))
        assert not got.missing, got
        assert ''.join(''.join(got.said).split()) == ''.join(c[2].split()), got
    none = dict(tz=J, sources=(), business=False)
    assert not run(case(reply='The Eiffel Tower is 330 m tall.', **none)).general
    assert run(case(reply='Your plan costs $1,450.', currency='USD', **none)).general
    assert run(case(reply='A plan like this typically costs about $1,450.', currency='USD', **none)).general


# ------------------------------------------------------------------ what the contract lets pass (value-only)

KNOWN_PASS = [
    # (reply, sources, the contract rule): CONTRACT 6.1 compares values, never what a value is said about
    ('Prices did not rise 3% this year.', ['Prices rose 3% this year.'], 'value only: negation is not read'),
    # (written bare: a typed amount is refused since Option B, DESIGN.md line 621)
    ('Without VAT it is 1,180.', ['1,000 EUR excl. VAT; 1,180 EUR incl. VAT'], 'value only: VAT in or out'),
    ('Nearly half of them agreed.', ['21% agreed'], 'number words are not read (no digit)'),
    ('The event is on 7 March.', ['Event date 03/07/2026'], 'a numeric date that reads both ways matches either'),
    # S18.316: whose figure it is, is not asked (DESIGN section 6, "true figure, wrong name or period" and "figure equal
    # to another value that was read")
    ('Haifa has 51,834 people.', ['Tel Aviv 474,530; Haifa 290,306; Nazareth 51,834'], 'wrong subject'),
    ('Revenue in 2024 was $2.1M.', ['Revenue 2024: $1.8M; revenue 2025: $2.1M'], 'the year of a figure'),
    # an ordinal and a ratio are no figures of the records (the kinds of the design's prototype, section 3)
    ('It ranked 3rd in the region.', ['2nd place'], 'an ordinal'),
    ('It is rated 4.8 out of 5.', ['Rated 4.6 out of 5 by 1,203 reviewers'], 'a ratio'),
]


def test_the_known_passes_are_the_contracts_value_only_rule_and_nothing_else():
    for reply, sources, rule in KNOWN_PASS:
        assert not stopped(run(case(J, sources, reply, 'EUR' if '€' in reply else 'USD'))), (reply, rule)


def test_the_tables_are_large_enough():
    true = A_TRUE + B_TRUE + C_TRUE + D_TRUE
    wrong = A_WRONG + B_WRONG + C_WRONG + D_WRONG
    assert len(true) >= 150 and len(wrong) >= 150, (len(true), len(wrong))


# ------------------------------------------------------------------ the splitter's property

POOL = [
    'Tip-off is at 11 p.m. ET on Friday.', 'The town has approx. 52,000 residents.', 'Dr. Levi opens at 9 a.m.',
    'J. K. Rowling wrote it in 1997.', 'It weighs 3.5 kg, e.g. about a bag of flour.', 'He said "Stop." ',
    '"Is it open?" she asked.', 'Prices rose 4.2% vs. last year.', 'It ends at 5 p.m. Pacific time.',
    'Meet me at 8.30 a.m. sharp!', 'Is it 9 a.m. Sunday your time?', 'The fee is $1,250.00 per unit.',
    'See https://example.com/a.b for more.', 'It runs 23-25 November.', 'Version 2.4.1 is out.',
    'Call 03-555-1234.', 'Mt. Hermon is 2,814 m high.', 'In Paris that is 10 p.m.', 'It is 24/7.',
    'The call is at 10 a.m. (CET) on Monday.', 'Ask Mr. Cohen about No. 5.', 'On Nov. 3 it rained.',
]
ITEMS = ['- Doors: 18:00', '1. First item at 9 a.m.', '2) Second item, approx. 40 people', '* Third: 3.5 kg']


def _compose(rng):
    parts = []
    listed = False
    for _ in range(rng.randint(1, 7)):
        if rng.random() < 0.25:
            lead = rng.choice(['Here is the list:', 'Times:'])
            parts.append(('\n' if parts else '') + lead)
            for item in rng.sample(ITEMS, rng.randint(1, 3)):
                parts.append('\n' + item)
            listed = True
            continue
        s = rng.choice(POOL).strip()
        sep = rng.choice([' ', ' ', '  ', '\n', '\n\n']) if parts else rng.choice(['', ' '])
        if listed:
            sep, listed = rng.choice(['\n', '\n\n']), False              # a list item ends at its line's end
        parts.append(sep + s)
    return parts


def test_the_splitter_gives_back_the_reply_and_never_a_fragment():
    """Property: for 500 replies built from whole sentences and list items, the units joined give back the reply
    exactly, and every unit is exactly one of the sentences or items it was built from (never a fragment of one)."""
    rng = random.Random(1114)
    for _ in range(500):
        parts = _compose(rng)
        text = ''.join(parts)
        spans = sentences.units(text, 'en')
        assert ''.join(text[a:b] for a, b in spans) == text
        assert [text[a:b].strip() for a, b in spans] == [p.strip() for p in parts], text


def test_the_stream_cuts_where_the_whole_text_cuts():
    """The release cuts the words as they come at the same places as the whole text, whatever the
    pieces (a unit is never closed before the word after "p.m." is known)."""
    rng = random.Random(7)
    for _ in range(80):
        text = ''.join(_compose(rng))
        expected = [text[a:b].strip() for a, b in sentences.units(text, 'en')]

        async def go():
            seen = []
            r = release_mod.Release()
            r.bind(lambda unit, before, written: seen.append(unit.strip()) or ladder.Unit(unit))
            at = 0
            while at < len(text):
                n = rng.randint(1, 9)
                await r.piece(text[at:at + n])
                at += n
            await r.close()
            return seen
        assert asyncio.run(go()) == [e for e in expected if e], text


# ------------------------------------------------------------------ the ladder: lead-ins, the lines, the phone

def test_a_list_keeps_its_lines_and_only_the_figures_are_replaced():
    reply = 'Here are the prices:\n- Basic: $90\n- Pro: $190\nPrices include VAT.'
    got = run(case(J, ['Basic 50 USD, Pro 190 USD'], reply, 'USD'))
    assert got.said == ['Here are the prices:', '- Basic: [not in your records]', '- Pro: $190', 'Prices include VAT.']
    assert got.step.notes == [{'kind': 'figure', 'code': 'not_given_money'}]


def test_a_lead_in_whose_every_item_was_left_out_goes_too():
    order = ladder.Order()
    assert order.passed('Write to:') == []
    order.left_out('\n- a')
    order.left_out('\n- b')
    assert order.passed('\nCall first.') == ['\nCall first.'] and order.end() == 1


def test_a_phone_number_at_the_end_of_a_sentence_is_checked():
    for business in (True, False):
        got = run(case(J, ['Call 03-555-1234'], 'You can call them on 03-555-1243. They open at nine.', business=business))
        assert got.step.lines == ['I did not check this: 03-555-1243.'] and len(got.said) == 2
        assert not run(case(J, ['Call 03-555-1234'], 'You can call them on 03-555-1234.', business=business)).step.lines


def test_a_reply_in_a_language_with_no_data_file_is_shown_with_its_code():
    scope = ladder.Scope(sources=('Population 474,530',), tz=J, now=NOW, business=True, lang='xx')
    got = ladder.check_reply('Population: 475 mil.', scope)       # "about 475 thousand", not in en
    assert not stopped(got) and got.step.lines == []
    assert got.step.notes == [{'kind': 'reply', 'code': 'figures_unchecked'}]
    got = ladder.check_reply('Card 4111 1111 1111 1111. Fine.', scope)
    assert got.said[0] == 'Card \u2022\u2022\u2022\u20221111.'                  # a private number is one in every language


def test_a_wrong_date_is_replaced_and_a_given_one_stands():
    """The check's plant VP-4 (dates never checked) passed every test: this one catches it."""
    due = ['Invoice due 2026-12-01']
    assert run(case(J, due, 'The invoice is due on December 2.')).missing == [('not_given_date', 'December 2')]
    assert not stopped(run(case(J, due, 'The invoice is due on December 1.')))
