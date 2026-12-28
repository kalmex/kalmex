"""A tool that acts: post a note to a team channel through its incoming webhook.

Copy this file to backend/custom_tools, set TEAM_WEBHOOK_URL in backend/custom_tools/.env, restart.
Kalmex asks on a card before every call and calls run once after the yes.
"""
from services.agent.custom_tools import Tool, ToolError


async def run(args, ctx):
    answer = await ctx.http.post(
        ctx.settings['TEAM_WEBHOOK_URL'],
        json={'channel': args['channel'], 'text': args['text']},
        headers={'Idempotency-Key': ctx.idempotency_key},       # a service that honours it posts once, whatever happens
    )
    if 400 <= answer.status_code < 500:
        raise ToolError(f'the channel refused the note ({answer.status_code})')     # it was not posted
    answer.raise_for_status()                                   # anything else: Kalmex says "not confirmed"
    return {'posted_to': args['channel']}


TOOL = Tool(
    name='team_note',
    label='Post a note to the team',
    description=(
        'Post a short note to a channel of the team chat. Use it when the person asks to tell the team something. '
        'The person approves the channel and the text on a card first.'
    ),
    input_schema={
        'type': 'object',
        'properties': {
            'channel': {'type': 'string', 'enum': ['general', 'workshop', 'office']},
            'text': {'type': 'string', 'description': 'The note, ready to post.'},
        },
        'required': ['channel', 'text'],
    },
    does='acts',
    run=run,
    settings=('TEAM_WEBHOOK_URL',),
    example='Tell the shop floor channel that the delivery comes at 9.',
)
