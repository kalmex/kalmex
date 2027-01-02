"""The same figure in other words, and another one: how the scan of a forget holds a figure of a stored sentence against the forgotten fact
(services/stated_facts/forget_scan.py `_same`, with services/agent/evidence/values.py `given`). A figure that is the fact's own in another
form is found; one that only looks like it is not.

What is left out here on purpose: a figure read on another clock than UTC, and one that is only about or at most the fact's ("about 20",
"in 3 days"), which the scan never calls the fact's own.
"""
from __future__ import annotations

from datetime import date

import pytest

from services.agent.evidence import values


@pytest.fixture(autouse=True)
def on_one_day(monkeypatch):
    """A date without its year is the nearest one: the tables were written for November 2026."""
    monkeypatch.setattr(values, '_today', lambda tz, now: date(2026, 11, 14))
    for kept in (values._read, values._read_source, values._sources):
        kept.cache_clear()
    yield
    for kept in (values._read, values._read_source, values._sources):
        kept.cache_clear()


def figures(fact, stored):
    """{the figure as it is written in the stored sentence: whether the fact says it}"""
    held = values.sources_of((fact,), 'en', values.UTC, None)
    return {v.text: values.given(v, held) for v in values.values_in(stored, 'en')
            if v.kind not in values._FREE_KINDS and not v.relative and not v.bound}


# what the person had Kalmex remember -> stored sentences that say the same
SAME = {
    'Celtics at Knicks, Friday Nov 20, tip-off 7:30 PM ET; start: 2026-11-21T00:30:00Z': [
        'Tip-off is 7:30 p.m. ET on Friday.',
        'That is 4:30 p.m. Pacific on Friday, November 20.',
        'It starts at 12:30 a.m. UTC on Saturday, 21 November.',
        'The game is at 7:30 p.m. (ET) on Friday.',
        'Tip-off: 1:30 a.m. Paris time on Saturday.',
        'In London that is 12:30 AM on Saturday.',
        'In Berlin that is 1:30 AM on Saturday.',
        'In Tokyo it is 9:30 AM on Saturday.',
        'That is 11:30 AM on Saturday in Sydney.',
        'In Adelaide that is 11:00 AM on Saturday.',
        'In New York it is 7:30 PM on Friday.',
        'That is 06:00 in India on Saturday.',
        'That is 06:15 in Kathmandu on Saturday.',
        'That is 21:30 in Brazil on Friday.',
        'Tip-off is 02:30 Israel time on 21 November.',
        'That is 12:30 AM UK time on Saturday.',
        'Tip-off is 00:30 UTC on 21 November.',
        'Tip-off is 00:30 GMT on Saturday.',
        'Tip-off is 6:30 PM Central on Friday.',
        'Tip-off is 5:30 PM Mountain Time on Friday.',
        'Tip-off is 19:30 Eastern, 00:30 UTC.',
        'Tip-off is 2026-11-21T00:30:00Z.',
        'Tip-off is 2026-11-21T02:30:00+02:00.',
        'Tip-off is at 01:30 GMT+1 on Saturday.',
        'Tip-off is at 1:30 AM Europe/Paris time on Saturday.',
        'It is a game of the 2026-27 season.',
    ],
    'Population 51,834 (2025)': [
        'The town has approx. 52,000 residents.',
        'It has ca. 52,000 residents.',
    ],
    'Dr. Levi: Mondays 09:00 to 13:00': [
        'Dr. Levi sees patients from 9:00 a.m. on Mondays.',
    ],
    'Opens 08:00': [
        'The shop, i.e. the one on Main St., opens at 8 a.m.',
    ],
    'first published 1997': [
        'J. K. Rowling first published it in 1997.',
    ],
    'from $1,195 per unit': [
        'Prices start at approx. $1,200 per unit.',
    ],
    'Check-in 15:00; check-out 11:00': [
        'Check-in is from 3 p.m. Check-out is by 11 a.m.',
    ],
    'Meeting 15:00 to 17:00': [
        'The meeting ends at 5 p.m. Bring your laptop.',
        'It ends at 5 p.m. sharp.',
    ],
    'Lot size 3.5 dunams': [
        'The lot is 3.5 dunams, e.g. enough for a small orchard.',
    ],
    'Tour starts 10:00, lasts 90 minutes': [
        'The tour starts at 10 a.m. and lasts 90 min. It is in English.',
    ],
    'Fee 120 EUR': [
        'He said "The fee is 120 euros." That is per person.',
        '"Is it 120 euros?" she asked. Yes, it is.',
    ],
    'Store hours 10:00 to 21:00 ET': [
        'The store closes at 9 p.m. Eastern time.',
        'It opens at 10 a.m. ET. It closes at 9 p.m. ET.',
    ],
    'Weighs 4.25 kg': [
        'It weighs 4.25 kg. That is light.',
    ],
    'Mt. Hermon summit 2,814 m': [
        'Mt. Hermon rises to 2,814 m.',
    ],
    'vs. last year: 12% more': [
        'Sales are 12% higher vs. last year.',
    ],
    'Fig. 3: 40 units': [
        'As Fig. 3 shows, 40 units were sold.',
    ],
    'Talk at 18:30 GMT': [
        'The talk is at 6.30 p.m. UK time.',
    ],
    'Ticket 45 USD': [
        'A ticket costs $45, i.e. about the same as last year.',
    ],
    'Launch: 2026-11-25T23:30:00Z': [
        'It launches at 23:30 UTC on Wednesday 25 November.',
        'It launches at 6:30 PM Eastern on Wednesday, November 25.',
        'In Tokyo that is 8:30 AM on Thursday.',
    ],
    'Webinar 2026-03-29T09:00:00Z': [
        'The webinar starts at 5:00 AM Eastern.',
    ],
    'Sunday March 8 2026, 18:00 UTC': [
        'It starts at 2:00 PM Eastern.',
    ],
    'Saturday March 7 2026, 18:00 UTC': [
        'It starts at 1:00 PM Eastern.',
    ],
    'Call 2026-11-20T16:00:00Z': [
        'The call is at 10:00 CST.',
    ],
    'Call 2026-11-20T04:30:00Z': [
        'The call is at 10:00 IST.',
    ],
    'Friday: tip-off 7:30 PM ET, doors 6:00 PM ET': [
        'Tip-off is 7:30 PM ET on Friday. Doors open at 6:00 PM.',
    ],
    'Train Mon 16 Nov 06:15': [
        'The train leaves at 06:15 on Monday.',
    ],
    'Results at 12:00 ET': [
        'The vote closes at midday Eastern.',
    ],
    'Doors close 00:00': [
        'Doors close at midnight.',
    ],
    'Season opener: Nov 20': [
        'The 2026 season opener is on November 20.',
    ],
    'valid until 31 Dec 2027': [
        'The pass is valid through 2027.',
    ],
    'established 1985': [
        'They have operated since 1985.',
    ],
    'In 2024 the shop opened a second branch.': [
        'In 2024 it opened a second branch.',
    ],
    'Sales 2025: 1,200 units': [
        'In 2025 they sold 1,200 units.',
    ],
    'Festival 2-6 Dec 2026': [
        'It runs from 2 to 6 December.',
        'The festival runs from December 2 to December 6.',
    ],
    'Fair Dec 3-5, 2026': [
        'The fair is on 4 December.',
    ],
    'Conference runs November 23 to 25': [
        'It runs 23-25 November.',
        'It runs between 23 and 25 November.',
    ],
    'Deadline 2026-11-27': [
        'The deadline is Friday, 27 November.',
    ],
    '31/12/2026': [
        'It closes on December 31st.',
    ],
    'Registration: 16.11.2026': [
        'Registration opens Monday, November 16.',
    ],
    'Gate B22 boarding 18:40': [
        'Gate B22 opens at 18:40.',
    ],
    'Use code SAVE10': [
        'Use code SAVE10 at checkout.',
    ],
    'A4 paper': [
        'Print it on A4 paper.',
    ],
    'order 48213 shipped': [
        'Your order #48213 has shipped.',
    ],
    'Flight 815 dep 09:05': [
        'Flight 815 departs at 9:05.',
    ],
    'Room 412, floor 4': [
        'Your room is 412 on floor 4.',
    ],
    'Beverly Hills, CA 90210': [
        'The ZIP code is 90210.',
    ],
    'Invoice no. 20931': [
        'Invoice no. 20931 is paid.',
    ],
    'Release 4.10 notes': [
        'Version 4.10 fixed it.',
    ],
    '18 Rothschild Blvd': [
        'The office is at 18 Rothschild Boulevard.',
    ],
    '221 Baker Street, London': [
        'The museum is at 221 Baker Street.',
    ],
    'placed 14th out of 40': [
        'It finished 14th of 40 teams.',
    ],
    'Phone 03-555-7788': [
        'Call 03-555-7788 to book.',
    ],
    'visitors: 2,412,000': [
        'About 2.4 million people visited.',
    ],
    '296 attendees': [
        'Nearly 300 people came.',
    ],
    '1,012 tickets sold': [
        'Just over 1,000 tickets were sold.',
    ],
    '41,250 runners': [
        'More than 40,000 runners took part.',
    ],
    '43 seats left': [
        'Fewer than 50 seats are left.',
    ],
    '1,180 employees': [
        'They employ roughly 1,200 staff.',
    ],
    '61% said yes': [
        'Around 60% said yes.',
    ],
    'Population 51,834': [
        'The town has approx. 52,000 people.',
    ],
    'capacity 3,5 kg': [
        'It holds 3.5 kg.',
    ],
    'Preis: 12,90 EUR': [
        'It costs €12.90.',
    ],
    'Total: 1,200 BRL': [
        'It costs R$ 1,200.',
        'It costs 1,200 reais.',
    ],
    'Fee INR 499': [
        'The fee is ₹499.',
    ],
    'rent 2500 PLN': [
        'Rent is 2,500 zł a month.',
    ],
    '8,800 JPY': [
        'It is ¥8,800.',
    ],
    'CHF 150': [
        'It costs 150 Swiss francs.',
    ],
    '3,000 MXN': [
        'The bill is 3,000 pesos.',
    ],
    '320 HKD': [
        'Pay HK$ 320 at the door.',
    ],
    '45 SEK': [
        'It costs 45 kr.',
    ],
    '$39.99 a month': [
        'The plan is about $40 a month.',
    ],
    'Port office, 3 Ha-Atzmaut Road; open Sun-Thu 08:00-16:00': [
        'The port office at 3 Ha-Atzmaut Road is open Sunday to Thursday from 8:00 to 16:00.',
    ],
    'Doors 20:00': [
        'Doors open at 8:00.',
    ],
    'iPhone 16 Pro, 256 GB, $1,099': [
        'The iPhone 16 Pro with 256 GB costs $1,099.',
    ],
    'COVID-19 cases fell 30%': [
        'COVID-19 cases fell 30%.',
    ],
    'Route 1 closed between km 12 and km 18': [
        'Route 1 is closed between km 12 and km 18.',
    ],
    'Rated 4.6 out of 5 by 1,203 reviewers': [
        'It is rated 4.6 out of 5 by over 1,200 reviewers.',
    ],
    'calendar: Dentist 2026-11-17 15:00; Team sync 2026-11-15 10:00; orders open: 12; invoice total USD 1,250; shipping 3 days; refund 2026-11-19; stock: 48 units': [
        'Your dentist appointment is on Tuesday, 17 November at 3 PM.',
        'Your dentist is on 17 November at 15:00.',
        'The dentist is at 3 PM on Tuesday.',
        'You have 12 open orders.',
        'Twelve orders are open, 12 in total.',
        'Shipping takes 3 days.',
        'The invoice total is $1,250.',
        'The refund is due on Thursday, 19 November.',
        'I checked your calendar. The dentist is at 3 PM on Tuesday, and you have 12 open orders.',
    ],
}

# the same facts -> stored sentences of which one figure is another
OTHER = {
    'Celtics at Knicks, Friday Nov 20, tip-off 7:30 PM ET; start: 2026-11-21T00:30:00Z': [
        'Tip-off is 2:30 a.m. ET.',
        'Tip-off is 7:30 p.m. PT.',
        'Tip-off is 12:30 a.m. Eastern.',
        'That is 3:30 p.m. Pacific on Friday, November 20.',
        'Tip-off: 2:30 a.m. Paris time on Saturday.',
        'The game is at 8:30 p.m. (ET) on Friday.',
        'In London that is 1:30 AM on Saturday.',
        'In Berlin that is 2:30 AM on Saturday.',
        'In Tokyo it is 8:30 AM on Saturday.',
        'That is 10:30 AM on Saturday in Sydney.',
        'In Adelaide that is 10:30 AM on Saturday.',
        'In New York it is 7:30 PM on Saturday.',
        'That is 05:30 in India on Saturday.',
        'That is 06:30 in Kathmandu on Saturday.',
        'Tip-off is 03:30 Israel time on 21 November.',
        'Tip-off is 02:30 Israel time on 20 November.',
        'That is 1:30 AM UK time on Saturday.',
        'Tip-off is 00:30 UTC on 20 November.',
        'Tip-off is 00:30 GMT on Friday.',
        'Tip-off is 7:30 PM Central on Friday.',
        'Tip-off is 2026-11-21T01:30:00Z.',
        'Tip-off is 2026-11-21T02:30:00+01:00.',
        'Tip-off is at 02:30 GMT+1 on Saturday.',
        'Tip-off is at 2:30 AM Europe/Paris time on Saturday.',
        'In Paris that is 2:30 AM.',
        'Tip-off is 5:30 PM Mountain Time on Saturday.',
        'That is 21:30 in Brazil on Saturday.',
        'In Tokyo it is 9:30 AM on Friday.',
        'Tip-off is at 3:30 AM Paris time.',
        'Tip-off is at 7:30 PM.',
        'It is a game of the 2024-25 season.',
    ],
    'Population 51,834 (2025)': [
        'The town has approx. 60,000 residents.',
        'It has ca. 45,000 residents.',
    ],
    'Dr. Levi: Mondays 09:00 to 13:00': [
        'Dr. Levi sees patients from 10:00 a.m. on Mondays.',
    ],
    'Opens 08:00': [
        'The shop, i.e. the one on Main St., opens at 9 a.m.',
    ],
    'from $1,195 per unit': [
        'Prices start at approx. $1,500 per unit.',
    ],
    'Check-in 15:00; check-out 11:00': [
        'Check-in is from 4 p.m.',
    ],
    'Meeting 15:00 to 17:00': [
        'It ends at 6 p.m. sharp.',
    ],
    'Store hours 10:00 to 21:00 ET': [
        'The store closes at 9 p.m. Pacific time.',
        'It opens at 11 a.m. ET.',
        'It opens at 10 a.m. CT.',
    ],
    'Weighs 4.25 kg': [
        'It weighs 4.75 kg.',
    ],
    'Fee 120 EUR': [
        'He said "The fee is 150 euros."',
        '"Is it 210 euros?" she asked.',
    ],
    'Talk at 18:30 GMT': [
        'The talk is at 7.30 p.m. UK time.',
    ],
    'Tour starts 10:00, lasts 90 minutes': [
        'The tour lasts 2 hrs.',
    ],
    'Mt. Hermon summit 2,814 m': [
        'Mt. Hermon rises to 2,184 m.',
    ],
    'vs. last year: 12% more': [
        'Sales are 21% higher vs. last year.',
    ],
    'Lot size 3.5 dunams': [
        'The lot is 5.3 dunams, e.g. enough for a small orchard.',
    ],
    'Fig. 3: 40 units': [
        'As Fig. 3 shows, 48 units were sold.',
    ],
    'Launch: 2026-11-25T23:30:00Z': [
        'It launches at 23:30 UTC on Thursday 26 November.',
        'It launches at 6:30 PM Eastern on Thursday, November 26.',
        'In Tokyo that is 8:30 AM on Wednesday.',
        'It launches at 6:30 PM on Thursday.',
        'It launches at 8:30 on Wednesday, 25 November.',
    ],
    'Board meeting 2026-12-03 14:00 Europe/London': [
        'The board meets at 10:00 AM on Thursday, December 3.',
        'The board meets at 9:00 AM on Friday, December 4.',
        'The board meets at 6 AM on Wednesday.',
        'The board meets at 1:00 AM on Thursday, 3 December.',
    ],
    'Webinar 2026-03-29T09:00:00Z': [
        'The webinar starts at 10:00 on 29 March.',
        'The webinar starts at 4:00 AM Eastern.',
    ],
    'Sunday March 8 2026, 18:00 UTC': [
        'It starts at 1:00 PM Eastern.',
    ],
    'Saturday March 7 2026, 18:00 UTC': [
        'It starts at 2:00 PM Eastern.',
    ],
    'Call 2026-11-20T02:00:00Z': [
        'The call is at 11:00 CST.',
    ],
    'Call 2026-11-20T16:00:00Z': [
        'The call is at 11:00 CST.',
    ],
    'Call 2026-11-20T04:30:00Z': [
        'The call is at 10:30 IST.',
    ],
    'Friday: tip-off 7:30 PM ET, doors 6:00 PM ET': [
        'Tip-off is 7:30 PM ET on Friday. Doors open at 6:30 PM.',
    ],
    'Train Mon 16 Nov 06:15': [
        'The train leaves at 06:15 on Tuesday.',
    ],
    'Results at 12:00 ET': [
        'The vote closes at midnight Eastern.',
    ],
    'Call at 10:00 CET on 2 December 2026': [
        'The call is at 10:00.',
    ],
    'Season opener: Nov 20': [
        'The 2025 season opener is on November 20.',
    ],
    'valid until 31 Dec 2027': [
        'The pass is valid through 2028.',
    ],
    'established 1985': [
        'They have operated since 1958.',
    ],
    'Sales 2025: 1,200 units': [
        'In 2023 they sold 1,200 units.',
    ],
    'Festival 2-6 Dec 2026': [
        'It runs from 2 to 9 December.',
        'The festival runs from December 1 to December 6.',
    ],
    'Fair Dec 3-5, 2026': [
        'The fair is on 7 December.',
    ],
    'Conference runs November 23 to 25': [
        'It runs 24-26 November.',
    ],
    'Deadline 2026-11-27': [
        'The deadline is Thursday, 27 November.',
    ],
    '31/12/2026': [
        'It closes on December 30th.',
    ],
    'Registration: 16.11.2026': [
        'Registration opens Monday, November 23.',
    ],
    'order 48213 shipped': [
        'Your order #48231 has shipped.',
    ],
    'Flight 815 dep 09:05': [
        'Flight 851 departs at 9:05.',
    ],
    'Gate B22 boarding 18:40': [
        'Gate B22 opens at 18:04.',
    ],
    'Room 412, floor 4': [
        'Your room is 421 on floor 4.',
    ],
    'In 2024 the shop opened a second branch.': [
        'In 2022 it opened a second branch.',
    ],
    '320 HKD': [
        'Pay HK$ 230 at the door.',
    ],
    'Beverly Hills, CA 90210': [
        'The ZIP code is 90201.',
    ],
    'Invoice no. 20931': [
        'Invoice no. 20913 is paid.',
    ],
    'Release 4.10 notes': [
        'Version 4.11 fixed it.',
    ],
    '18 Rothschild Blvd': [
        'The office is at 81 Rothschild Boulevard.',
    ],
    '221 Baker Street, London': [
        'The museum is at 21 Baker Street.',
    ],
    'visitors: 2,412,000': [
        'About 2.6 million people visited.',
    ],
    '296 attendees': [
        'Nearly 200 people came.',
    ],
    '306 attendees': [
        'Nearly 300 people came.',
    ],
    '1,012 tickets sold': [
        'Just over 2,000 tickets were sold.',
    ],
    '988 tickets sold': [
        'Just over 1,000 tickets were sold.',
    ],
    '41,250 runners': [
        'More than 50,000 runners took part.',
    ],
    '43 seats left': [
        'Fewer than 40 seats are left.',
    ],
    '1,180 employees': [
        'They employ roughly 1,500 staff.',
    ],
    '61% said yes': [
        'Around 70% said yes.',
    ],
    'capacity 3,5 kg': [
        'It holds 5.3 kg.',
    ],
    'Preis: 12,90 EUR': [
        'It costs €19.20.',
    ],
    'Total: 1,200 BRL': [
        'It costs R$ 1,300.',
        'It costs $1,200.',
        'It costs 1,200 dollars.',
    ],
    'Total: 1,200 USD': [
        'It costs X$ 1,200.',
    ],
    'Fee INR 499': [
        'The fee is ₹599.',
    ],
    'rent 2500 PLN': [
        'Rent is 2,500 EUR a month.',
    ],
    '8,800 JPY': [
        'It is ¥8,080.',
    ],
    'Total 480 CAD': [
        'The total is US$480.',
    ],
    'CHF 150': [
        'It costs 150 euros.',
    ],
    '3,000 MXN': [
        'The bill is 3,000 dollars.',
    ],
    '45 SEK': [
        'It costs 54 kr.',
    ],
    '$39.99 a month': [
        'The plan is about $45 a month.',
    ],
    'Port office, 3 Ha-Atzmaut Road; open Sun-Thu 08:00-16:00': [
        'The port office is open Sunday to Friday.',
        'The port office is at 8 Ha-Atzmaut Road.',
    ],
    'Kickoff Sunday 4:25 PM ET': [
        'Kickoff is at 4:25 on Sunday morning.',
    ],
    'Doors 20:00': [
        'Doors open at 9:00.',
    ],
    'sale until 30 Nov': [
        'The sale ends in 15 days.',
    ],
    'COVID-19 cases fell 30%': [
        'COVID-19 cases fell 13%.',
    ],
    'calendar: Dentist 2026-11-17 15:00; Team sync 2026-11-15 10:00; orders open: 12; invoice total USD 1,250; shipping 3 days; refund 2026-11-19; stock: 48 units': [
        'Your dentist appointment is on Tuesday, 17 November at 4 PM.',
        'Your dentist appointment is on Wednesday, 18 November at 3 PM.',
        'Your dentist is on 18 November at 15:00.',
        'The dentist is at 3 PM on Monday.',
        'Your team sync is on Monday at 10:00.',
        'You have 37 open orders.',
        'You have 21 open orders.',
        'Shipping takes 14 days.',
        'Shipping takes 3 weeks.',
        'The invoice total is $1,450.',
        'The invoice total is €1,250.',
        'The refund is due on Friday, 20 November.',
        'The drive takes 45 minutes.',
        'Allow roughly 2 hours for the visit.',
        'Your dentist is on Tuesday at 9 AM Eastern.',
    ],
}


@pytest.mark.parametrize('fact', SAME)
def test_a_figure_of_the_fact_is_found_in_another_form(fact):
    assert {stored: got for stored in SAME[fact] if not all((got := figures(fact, stored)).values())} == {}


@pytest.mark.parametrize('fact', OTHER)
def test_another_figure_is_not_the_facts(fact):
    assert [stored for stored in OTHER[fact] if all(figures(fact, stored).values())] == []


def test_the_tables_are_large_enough():
    assert sum(map(len, SAME.values())) >= 110 and sum(map(len, OTHER.values())) >= 130
