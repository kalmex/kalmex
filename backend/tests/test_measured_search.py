"""Exercise both models through the offline HTTP transport. No key or external request."""
import asyncio
import json

import pytest


def test_paired_search(tmp_path):
    from tools.measure_search import run
    from services.brain import estimate
    output = tmp_path / 'paired.jsonl'
    asyncio.run(run(output))
    rows = [json.loads(line) for line in output.read_text(encoding='utf-8').splitlines()]
    assert len(rows) == len({row['question'] for row in rows}) == 20
    for row in rows:
        assert row['fake'] and len(row['results']) == 2
        for model, result in row['results'].items():
            assert model in result['answer']
            assert result['seconds'] >= 0 and result['searches'] == 1
            assert result['usd'] > estimate.search_fee(model)
    with pytest.raises(FileExistsError):
        asyncio.run(run(output))
