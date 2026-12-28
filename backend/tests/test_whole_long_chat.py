"""Whole-chat model history through the normal record reader."""
from types import SimpleNamespace

import pytest

from services.brain.record import DbRecord


class PagedChat:
    def __init__(self, count, hidden=()):
        self.rows = [
            dict(id=str(i), seq=i, message=f"message {i}", state="done", routing={"tainted": False})
            for i in range(1, count + 1)
        ]
        self.rows[0]["message"] = "Opening detail " + "x" * 12000
        self.hidden = set(hidden)
        self.calls = []

    def rpc(self, name, params):
        assert name == "kalmex_chat_rows_for_model"
        self.calls.append(params)
        start = params["p_after_seq"]
        end = params["p_before_seq"]
        limit = params["p_limit"]
        candidates = [row for row in self.rows if (start is None or row["seq"] > start)
                      and (end is None or row["seq"] < end)]
        page = candidates[-limit:] if start is None else candidates[:limit]
        rows, gap = [], 0
        for row in page:
            if row["seq"] in self.hidden:
                gap += 1
            else:
                rows.append({**row, "hidden_before": gap})
                gap = 0
        data = {
            "rows": rows, "hidden_after": gap,
            "next_after": page[-1]["seq"] if start is not None and len(page) == limit else None,
        }
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


@pytest.mark.parametrize("count", [41, 120, 400])
def test_whole_chat_record_keeps_its_first_request(count):
    client = PagedChat(count)
    rows = DbRecord(client, "workspace", "chat").chat_rows()
    assert [row["seq"] for row in rows] == list(range(1, count + 1))
    assert rows[0]["message"] == client.rows[0]["message"]


def test_entire_hidden_page_does_not_end_read_or_erase_gap():
    client = PagedChat(401, hidden=range(1, 201))
    rows = DbRecord(client, "workspace", "chat").chat_rows()
    assert rows[0]["seq"] == 201
    assert rows[0]["hidden_before"] == 200
    assert rows[-1]["seq"] == 401
