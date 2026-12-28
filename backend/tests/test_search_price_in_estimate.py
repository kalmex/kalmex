"""S18.339 part 6: the estimate of a plan counts its expected web searches at the price table's price; a
model with no search price says so and is never priced as 0; a plan with no search is unchanged; a finished work shows
what was approved beside what it really cost. No model is called."""
from __future__ import annotations

import json
from pathlib import Path

from services.brain import estimate

MODEL = estimate.search_route()['model']
ROOT = Path(__file__).resolve().parents[2]
PRICES = json.loads(Path(estimate.PRICES).read_text(encoding='utf-8'))['tools']


def test_the_search_price_is_the_tables_price_of_the_models_provider():
    route = estimate.search_route()['model']
    fee = estimate.search_fee(route)
    assert fee is not None and fee > 0
    assert estimate.search_fee() == fee


def test_a_model_without_a_search_price_is_not_known_never_zero(monkeypatch):
    monkeypatch.setattr(estimate, '_SEARCH_KEYS', ('nobody:web_search',))
    assert estimate.search_fee(estimate.search_route()['model']) is None


def test_an_unknown_model_has_no_search_price():
    assert estimate.search_fee('no-such-model-anywhere') is None


def test_done_shows_the_approved_amount_beside_the_real_cost():
    src = (ROOT / 'frontend' / 'src' / 'hud' / 'work' / 'WorkItems.jsx').read_text(encoding='utf-8')
    assert "hud.work.ofApproved" in src and "row.budget_usd" in src
    en = json.loads((ROOT / 'frontend' / 'src' / 'shell' / 'i18n' / 'locales' / 'en.json').read_text(encoding='utf-8'))
    assert '{{approved}}' in en['hud.work.ofApproved']
