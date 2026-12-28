"""A tool that reads: the status of an order, from a shop that answers with JSON.

Copy this file to backend/custom_tools, set ORDERS_URL in backend/custom_tools/.env, restart.
"""
from urllib.parse import quote

from services.agent.custom_tools import Tool, ToolError


async def run(args, ctx):
    answer = await ctx.http.get(f'{ctx.settings["ORDERS_URL"]}/orders/{quote(args["order"], safe="")}')
    if answer.status_code == 404:
        return {'found': False, 'order': args['order']}         # an answer, not a failure: the person is told
    if answer.status_code != 200:
        raise ToolError(f'the shop answered {answer.status_code}')
    return {'found': True, 'order': answer.json()}


TOOL = Tool(
    name='order_status',
    label='order status',
    description=(
        'The status of one order of the web shop: what was ordered, whether it was sent and when it arrives. '
        'Use it when the person asks about an order and gives its number. found is false when there is no such order.'
    ),
    input_schema={
        'type': 'object',
        'properties': {'order': {'type': 'string', 'description': 'The order number, as the person wrote it.'}},
        'required': ['order'],
    },
    does='reads',
    run=run,
    settings=('ORDERS_URL',),
    example='Where is order A-1042?',
)
