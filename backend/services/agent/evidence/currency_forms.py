"""Standard currency names and English noun forms for the amount reader."""
from __future__ import annotations

import json
import unicodedata
from functools import lru_cache

from services.agent.evidence.lexicon import DATA, words


@lru_cache(maxsize=1)
def standard() -> dict:
    path = DATA / 'currency_forms_en.json'
    return json.loads(path.read_text(encoding='utf-8'))['currencies']


@lru_cache(maxsize=8)
def noun_rules(lang: str) -> dict:
    return words(lang).get('currency_nouns', {})


def fold_letters(text: str, lang: str) -> str:
    folds = noun_rules(lang).get('letter_folds', {})
    return ''.join(folds.get(char, char) for char in unicodedata.normalize('NFD', text)
                   if unicodedata.category(char) != 'Mn')


def noun_forms(name: str, lang: str, *, pluralize: bool = True) -> set[str]:
    """Include both the complete name and its final noun in each applicable form."""
    rules = noun_rules(lang)
    original = name.lower()
    head, qualifier, tail = original.partition(' (')
    prefix, space, noun = head.rpartition(' ')
    nouns = {noun}
    if pluralize:
        irregular = rules.get('irregular_plurals', {}).get(fold_letters(noun, lang))
        if irregular:
            nouns.update(irregular)
        else:
            for rule in rules.get('plural_endings', ()):
                suffix = rule['suffix']
                if not noun.endswith(suffix):
                    continue
                stem = noun[:-len(suffix)] if suffix else noun
                if 'preceded_by' in rule and (not stem or stem[-1] not in rule['preceded_by']):
                    continue
                nouns.add(stem + rule['replace_with'])
                break
    for form in tuple(nouns):
        for rule in rules.get('possessive_endings', ()):
            if form.endswith(rule['suffix']):
                nouns.add(form + rule['append'])
                break
    full = {prefix + space + form for form in nouns}
    if qualifier:
        full.update(form + qualifier + tail for form in tuple(full))
    return nouns | full


def names(lang: str) -> dict[str, tuple]:
    """Pack aliases take precedence over ambiguous short names from the standard."""
    aliases = {}
    if lang == 'en':
        for code, row in standard().items():
            forms = noun_forms(row['one'], lang) | noun_forms(row['other'], lang, pluralize=False)
            for name in forms:
                aliases[name] = (*aliases.get(name, ()), code)
    for name, codes in words(lang).get('currency_names', {}).items():
        codes = tuple(codes) if isinstance(codes, list) else (codes,)
        for form in noun_forms(name, lang):
            aliases[form] = codes
    return aliases
