"""The models of a work item (its own column kalmex_work_items.models, S10 - MODEL-SELECTOR-M3-FIX), for the tests that
build an item by hand: Kalmex's rated picks of the catalogue, as the leased delegate stamps them when nothing is set.
The planner and the engine run only on an item's own models."""
WORK_MODELS = {
    'jobs': {'model': 'claude-opus-5-5', 'effort': 'high', 'layer': 'kalmex'},
    'search': {'model': 'claude-sonnet-5-5', 'layer': 'kalmex'},
    'pictures': {'model': 'claude-sonnet-5-5', 'layer': 'kalmex'},
}
