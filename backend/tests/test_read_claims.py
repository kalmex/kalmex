"""Turn evidence, from the scripted chat to its saved answer and origin record."""
import pytest

from services.agent.evidence import ladder, origins
from tests.chat_provider_fakes import tool

URL = 'https://netray.co/chart'
SEARCH = {'results': [{'title': 'Chart', 'url': URL, 'snippet': 'Medium: 15 %'}]}
PAGE = {'url': URL, 'title': 'Chart', 'content': '1,250 pieces, 15 % and 1 inch. Classes f, m, c, v.'}
CLAIM = 'The chart appears on netray.co.'
NOTE = f"I did not open {URL}, so I could not verify this."


def search():
    return tool('web_search', {'query': 'ISO 2768'})


def test_file_and_record():
    scope = ladder.Scope(reads=(origins.Read('r1', 'file', 'Height 15 mm'), origins.Read('r2', 'row', '1,250')))
    unit = ladder.read_unit('{{~15 mm}}, {{~1250}}, {{~15%}}.', scope)
    assert unit.names == ('15%',) and unit.read_ids == ('r1', 'r2')


def test_opening_another_path_does_not_back_a_claim():
    scope = ladder.Scope(opened_pages=('https://netray.co/about',), sources=(URL,),
                         reads=(origins.Read('r1', 'Chart', '', {'url': URL}),))
    claim = f'{URL} lists the classes.'
    assert ladder.read_unit(claim, scope).text == claim and ladder.lines_under(claim, scope) == [NOTE]


MERIDIAN = 'Budget 18,400 USD, 3 prototypes, deadline 12 March.'


@pytest.mark.parametrize('question,said,line,names', [
    (MERIDIAN, (), 'Each gets about {{~$6,100}}.', ()),                                    # a rounded share
    ('Which amounts did I mention?', (MERIDIAN,), 'I worked out {{~$6,100}}.', ()),        # from an earlier message
    ('If I give 15% off a 260 USD order?', (), 'The discount is {{~$39}}.', ()),
    ('I sell a cake for 120 shekels and it costs me 45.', (), 'You make {{~75 shekels}}.', ()),
    ('How many door screws?', (), 'That is {{~6 in all}}.', ()),
    (MERIDIAN, (), 'A lab test costs {{~$2,750}}.', ('$2,750',)),                          # from nothing given
    ('How should I ground the door?', (), 'Use {{~10 AWG}}.', ('10 AWG',)),
])
def test_only_a_figure_nobody_worked_out_is_general_knowledge(question, said, line, names):
    assert ladder.read_unit(line, ladder.Scope(question=question, said=said)).names == names
