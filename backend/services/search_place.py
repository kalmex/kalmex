"""The model supplies spellings. Match whole names, never a substring of another town."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from services.agent import recipients
from services.locale_defaults import location_country

COUNTRIES = json.loads(Path(__file__).with_name('tavily_countries.json').read_text(encoding='utf-8'))


def words(text):
    folded = unicodedata.normalize('NFKD', text.casefold())
    return ' '.join(re.findall(r'[^\W_]+', ''.join(c for c in folded if not unicodedata.combining(c))))


def contains(text, name):
    return f' {words(name)} ' in f' {text} '


COUNTRY_NAMES = {code: words(name) for code, name in COUNTRIES.items()}


def town_name(value):
    return (isinstance(value, str) and 0 < len(value) <= 100 and any(c.isalpha() for c in value)
            and all(c.isalpha() or unicodedata.category(c).startswith('M') or c in " .'-\u2019" for c in value))


@dataclass(frozen=True)
class Place:
    town: str
    country: str
    aliases: tuple
    wider: str
    delivery: bool

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            return None
        town, country = data.get('town'), location_country(data.get('country'))
        aliases, wider = data.get('aliases', []), data.get('wider', '')
        if not (town_name(town) and country and isinstance(aliases, list) and len(aliases) <= 10
                and all(map(town_name, aliases)) and isinstance(wider, str) and len(wider) <= 1800):
            return None
        return cls(town.strip(), country, tuple(aliases), wider.strip(), data.get('delivery') is True)

    def use_maps(self, ctx):
        from services.agent.maps import _given
        messages = getattr(ctx, 'map_words', ())
        return not self.delivery and any(_given(name, messages, 120) for name in (self.town, *self.aliases))

    def queries(self, query):
        def located(text):
            return text if contains(words(text), self.town) else f'{text} {self.town}'
        first = located(query)
        second = located(self.wider or query)
        if words(first) == words(second):
            second += ' ' + COUNTRIES.get(self.country, self.country)
        return first, second

    def private(self, ctx, queries):
        names = (getattr(ctx, 'search_person', ''), getattr(getattr(ctx, 'business', None), 'name', ''))
        for query in queries:
            if recipients.EMAIL.search(query) or recipients.PHONE.search(query):
                return True
            if any(name and contains(words(query), name) for name in names):
                return True
        return False

    def matches(self, row):
        url = urlsplit(row['url'])
        host = (url.hostname or '').rstrip('.')
        title = row.get('title') or ''
        # Google grounding links are redirects. Their titles carry the original domain.
        if host == 'vertexaisearch.cloud.google.com' and '.' in title and ' ' not in title:
            host = title
        suffix = location_country(host.split('.')[-1])
        if suffix and suffix != self.country:
            return False
        text = words(f"{title} {row.get('snippet') or ''}")
        padded = f' {text} '
        mentioned = {code for code, name in COUNTRY_NAMES.items() if f' {name} ' in padded}
        here = self.country in mentioned
        if mentioned and not here:
            return False
        if self.delivery and (here or suffix == self.country):
            return True
        full = text + ' ' + words(host + ' ' + unquote(url.path))
        return any(contains(full, name) for name in (self.town, *self.aliases))
