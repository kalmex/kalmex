"""A tool that reads and needs no setting: the public holidays of a country, from a free public service.

Copy this file to backend/custom_tools, restart, and ask: Which public holidays are in Germany in May 2027?
"""
from services.agent.custom_tools import Tool, ToolError


async def run(args, ctx):
    answer = await ctx.http.get(f'https://date.nager.at/api/v3/PublicHolidays/{args["year"]}/{args["country"]}')
    if answer.status_code in (204, 404):
        return {'found': False, 'country': args['country']}     # the service does not know this country
    if answer.status_code != 200:
        raise ToolError(f'the holiday service answered {answer.status_code}')
    return {'found': True, 'holidays': [
        {'date': day['date'], 'name': day['name'], 'whole_country': day['global']} for day in answer.json()]}


TOOL = Tool(
    name='public_holidays',
    label='public holidays',
    description=(
        'The public holidays of one country in one year, each with its date, its name and whether the whole country has '
        'it. Use it when the person asks about holidays or whether a day is a working day. found is false for a country '
        'the service does not know: say so.'
    ),
    input_schema={
        'type': 'object',
        'properties': {
            'country': {'type': 'string', 'description': 'The two capital letters of the country, such as DE or US.'},
            'year': {'type': 'integer', 'description': 'The year in four digits.'},
        },
        'required': ['country', 'year'],
    },
    does='reads',
    run=run,
    example='Which public holidays are in Germany in May 2027?',
)
