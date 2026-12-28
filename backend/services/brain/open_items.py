"""Quiet, caller-scoped delivery after the reply has already reached the screen."""
import asyncio

# the reply is already on the screen, so nobody waits for this; a claim that is cut off here would hide its items for a day
DELIVERY_SECONDS = 2.0


async def delivery(client, workspace_id, chat_id, request_id, mode):
    def read():
        return client.rpc('kalmex_open_item_claim', {
            'p_user': workspace_id, 'p_chat': chat_id, 'p_request': request_id, 'p_mode': mode,
        }).execute().data

    try:
        return await asyncio.wait_for(asyncio.to_thread(read), timeout=DELIVERY_SECONDS)
    except Exception:
        return {'items': [], 'more': 0}
