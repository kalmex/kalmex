"""Read the stored context size and distinguish an oversized document."""


class WindowExceeded(ValueError):
    """Even the current exchange and required instructions exceed the provider window."""


def read(client, workspace_id, chat_id) -> dict:
    """One rights-checked read for the front call, chat head and registry."""
    from postgrest.exceptions import APIError

    try:
        result = client.rpc('kalmex_chat_context', {
            'p_user': str(workspace_id), 'p_chat': str(chat_id),
        }).execute().data
    except APIError as exc:
        if exc.code != 'PGRST202':
            raise
        return {}  # expansion has not landed
    return result if isinstance(result, dict) else {}
