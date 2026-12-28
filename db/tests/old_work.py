"""Work that an earlier version of Kalmex left in the database, as its rows hold it."""


def work_prices(model: str = 'claude-opus-5-5', **rates) -> dict:
    """The price inputs a plan was approved with, as its row holds them."""
    m = 1_000_000
    each = {'claude-opus-5-5': (4.0, 20.0, 0.2, 5.0), 'claude-sonnet-5-5': (2.0, 10.0, 0.1, 2.5)}[model]
    return {'model': model, 'provisional': False, 'band': {'low': 0.8, 'high': 1.6}, 'auto_start_margin': 2.0,
            'tokens': {'prefix': 6500, 'output_per_round': 600, 'search': 1500, 'page': 6000, 'vision': 1600, 'closing_output': 4000,
                       'max_output': 4000, 'check_input': 3000, 'check_output': 3000, 'check_output_min': 1200,
                       'max_added_per_call': 16000},
            'rates': {**{k: v / m for k, v in zip(('in', 'out', 'cr', 'cw'), each)}, 'check_in': 2.0 / m, 'check_out': 10.0 / m,
                      **rates},
            'fees': {'search': 0.01}, 'search_price_known': True, 'typical': {'page': 750, 'page_limit': 5},
            'search_bound': {'kind': 'tool', 'call_input_tokens': 1_000_000, 'max_output': 2048, 'max_searches': 1,
                             'call_rates': {'in': 0.5 / m, 'out': 2.5 / m}}}
