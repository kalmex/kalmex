"""An amount is written on the server as the web app writes it, for every kind of amount (services/locale_format.py format_money,
frontend/src/lib/format.js formatMoneyByKind)."""
import json
import subprocess
from decimal import Decimal
from pathlib import Path

from services import locale_format

DATA = Path(__file__).with_name('data')
ROOT = Path(__file__).resolve().parents[2]


def test_every_kind_of_amount_is_written_the_same_on_the_server_and_on_the_page():
    costs = json.loads((DATA / 'figures_cost_parity.json').read_text(encoding='utf-8'))
    cases = json.loads((DATA / 'money_shown_parity.json').read_text(encoding='utf-8'))
    assert len(costs['values']) == 200
    cases += [['cost', 'USD', v, shown] for v, shown in zip(costs['values'], costs['screen'])]
    node = """
import { readFileSync } from 'node:fs'
import { formatMoneyByKind } from './frontend/src/lib/format.js'
const rows = JSON.parse(readFileSync(0, 'utf8'))
process.stdout.write(JSON.stringify(rows.map(([kind, code, amount]) => formatMoneyByKind(kind, amount, code))))
"""
    result = subprocess.run(['node', '--input-type=module', '-e', node], cwd=ROOT, check=True,
                            input=json.dumps(cases), capture_output=True, encoding='utf-8', timeout=30)
    page = json.loads(result.stdout)
    assert len(page) == len(cases)
    for (kind, code, amount, shown), browser in zip(cases, page):
        server = locale_format.format_money(kind, Decimal(str(amount)), code)
        assert (server, browser) == (shown, shown), (kind, code, amount)


def test_the_most_a_job_may_spend_is_rounded_up_to_the_cent():
    """Never below what was allowed: 0.823716 is $0.83. An amount already in cents stays."""
    cases = {0.823716: '$0.83', 0.83: '$0.83', 0.8300001: '$0.84', 0.82: '$0.82', 2.675: '$2.68', 0.001: '$0.01',
             1: '$1.00', 0: '$0.00', 1234.5: '$1,234.50', 1234.501: '$1,234.51'}
    for value, want in cases.items():
        assert locale_format.format_money('approval', value, 'USD') == want, value
