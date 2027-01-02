"""How many actions carried a saved fact on."""

from __future__ import annotations


def copies(client, workspace_id, ids):
    """Count only durable completed actions attributed to this caller."""
    result = client.rpc('kalmex_fact_copy_counts', {
        'p_user': workspace_id, 'p_facts': ids,
    }).execute().data
    return {key: int(result[key]) for key in ('sent', 'saved')}
