"""Private sources at the search boundary and contextual numbers at the forget boundary."""
from services.agent import search_privacy as privacy
from services.agent.tool_context import ToolContext
from services.stated_facts.forget_scan import Anchors, Quote, Scan


NUMBERS = [
    ('Gate code', '41', 'Use gate code 41.', 'Invoice for 41 EUR.'),
    ('Gate code', '41', 'Gate code is 41', '41'),
    ('Gate code', '41', '41 is the gate code', 'Gate code 42'),
    ('Locker pin', '005', 'Locker PIN: 005', 'Box 005'),
    ('Table', '7 for Dana', 'Dana has table 7', 'Invoice 7'),
    ('Table', '7 for Dana', 'Reserved table 7 for Dana', 'Dana ordered 7 chairs'),
    ('Bay', '8', 'Bay 8', 'Bay 80'),
    ('Room', '123', 'ROOM #123', 'Pay 123.50'),
    ('Safe combination', '19', 'Safe combination 19', 'Combination of 19 colors'),
    ('Door code', '2', 'The door code is 2', 'The gate code is 2'),
    ('Seat', '9', 'Seat 9 is taken', 'Seat 19'),
    ('Warehouse section', '31', 'Warehouse section 31', 'Warehouse section 32 costs 31 EUR'),
]

SEARCH = [
    ('read_document', 'Please call Dana tomorrow', 'dana', 'supplier quotes'),
    ('read_email', 'Please call Dana tomorrow', 'D-A-N-A', 'delivery costs'),
    ('read_document', 'We met Jean-Luc yesterday', 'jean luc', 'weather in London'),
    ('read_email', 'I spoke to NORA about shipping', 'nora shipping costs', 'shipping costs'),
    ('read_document', 'We sell NimbusGear internally', 'nimbusgear', 'gear suppliers'),
    ('read_email', 'Deliver to 24 Cedar Lane', '24 cedar lane', 'housing prices'),
    ('read_document', 'Use access code XY-974', 'XY 974', 'access systems'),
    ('read_email', 'The price was 1250 USD', '1250', '1251'),
    ('recall', 'Our contact is Renata', 'renata', 'contact information'),
    ('read_email', 'I work with Eleonora', 'eleonora', 'eleonora'),
    ('read_document', 'Our customer is Dana', 'DANA', 'Dana'),
    ('read_document', 'We ship to Rosewood', 'rosewood', 'rosewood'),
    ('read_email', 'We buy from Microsoft', 'microsoft', 'Microsoft'),
    ('read_document', 'Our product is FlameBolt', 'flame-bolt', 'flame bolt'),
    ('read_email', 'Ask Charlotte for help', 'charlotte', 'help center'),
    ('read_document', 'I called Ana Maria today', 'ANA-MARIA', 'ana maria'),
    ('read_email', 'The gate code is 41', '41', '41'),
    ('read_document', 'Please reach out to Patel', 'PATEL', 'patel'),
]


def cases():
    for label, value, stop, allow in NUMBERS:
        scan = Scan(Anchors.of([f'{label}: {value}', Quote(value)]))
        scan.feed([{'id': 'stop', 'kalmex': [stop]}, {'id': 'allow', 'message': allow}])
        hidden = dict(scan.proposals())
        for key, text in [('stop', stop), ('allow', allow)]:
            yield 'forget', label + ' ' + value, text, key, 'stop' if key in hidden else 'allow'
    for reader, source, stop, allow in SEARCH:
        for key, query in [('stop', stop), ('allow', allow)]:
            typed = key == 'allow' and allow.casefold() == stop.casefold().replace('-', ' ')
            ctx = ToolContext('business', 'person', 'chat', question=allow if typed else 'find suppliers')
            privacy.record(ctx, reader, {'body': source})
            sent, held = privacy.sanitize(ctx, query)
            yield reader, source, query, key, 'stop' if held else 'allow' if sent == query else 'changed'


def test_sixty():
    rows = list(cases())
    assert len(rows) == 60
    assert not [row for row in rows if row[-1] != row[-2]]


def test_contextual_number_with_linking_words_and_own_line():
    scan = Scan(Anchors.of(['The gate code is 41', Quote('41')]))
    text = 'Read: Gate code 41'
    scan.feed([{'id': 'title', 'answer': text, 'own': [[0, len(text)]]},
               {'id': 'total', 'answer': 'We checked the gate code. Invoice 41 EUR.'},
               {'id': 'change', 'answer': 'Gate code is 410.'}])
    assert scan.proposals() == [('title', 'R3')]


def test_context_is_local_and_does_not_grant_permission():
    ctx = ToolContext('a', 'one', 'chat', question='Find a vendor')
    privacy.context(ctx, 'Customer is Anneka', ['We met Brinda'], [{'name': 'GlintCore'}])
    for query in ('Anneka', 'Brinda', 'Glint-Core'):
        assert privacy.sanitize(ctx, query)[1]
        other = ToolContext('b', 'two', 'other')
        assert privacy.sanitize(other, query) == (query, None)
    ctx.question = 'Find a vendor for Brinda'
    assert privacy.sanitize(ctx, 'brinda') == ('brinda', None)
    ctx.private_search.request_is_person = False
    assert privacy.sanitize(ctx, 'brinda')[1]


def test_saved_research_distinguishes_sources_from_answer():
    ctx = ToolContext('a', 'one', 'chat', question='Look up tenders')
    privacy.record(ctx, 'research_history', {'items': [{
        'answer': 'Call Marinda. One gate tender is open.',
        'sources': {'results': [{'title': 'Tender notices', 'snippet': 'Open tender for solar panels'}]},
    }]})
    assert privacy.sanitize(ctx, 'tender one') == ('tender one', None)
    assert privacy.sanitize(ctx, 'Marinda')[1]
