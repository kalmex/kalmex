# Extend Kalmex

Four ways, from one file to a day of work:

| You want | You touch |
|---|---|
| [Your own tool](#add-your-own-tool): Kalmex reads or does something in your system | one file |
| [A field of a task, or your own words for a refusal](#hang-a-field-on-a-task-or-refuse-in-your-own-words) | one file and one import |
| [A connector](#add-a-connector): people connect their own account of a service, with sign-in | an adapter and the places listed below |
| [An AI provider](#add-an-ai-provider): another company's models | an adapter and the places listed below |

How the parts fit together: [ARCHITECTURE.md](ARCHITECTURE.md).

## Add your own tool

To see it work first, copy `backend/custom_tools/examples/public_holidays.py` to `backend/custom_tools/`, run `docker compose restart backend worker` and ask: Which public holidays are in Germany in May 2027? It needs no setting.

1. Copy a file from `backend/custom_tools/examples/` to `backend/custom_tools/` and change it.
2. Put the settings it names in a file named `.env` in the same folder, one `NAME=value` a line. Git ignores that file.
3. Restart: `docker compose restart backend worker`. Nothing is rebuilt.
4. Open System check. It has a line for every file: working, not set up (with the names of the missing settings), or not loaded (with the reason).
5. Ask your example question in the chat.

One file is one tool. Files whose name starts with `_` are not loaded. A file that cannot be loaded is left out whole; Kalmex starts and the other tools work.

The file is Python that runs inside the Kalmex server, with the server's rights. Add only code you trust. `ctx` keeps an honest tool away from the database and from other people's keys. It is not a sandbox.

### A tool that reads

The status of an order, from a shop that answers with JSON.

```python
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
```

### A tool that acts

A note to a team channel, through its webhook.

```python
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
```

### What you declare

| Field | Meaning |
|---|---|
| `name` | Lower case with underscores. The model sees it as `custom_<name>`, so it never meets a tool Kalmex has or gets later. |
| `label` | What people read. For a reading tool, what is read: "order status". For an acting tool, what is done: "Post a note to the team". It is the title of the approval card. |
| `description` | What the model is told: what the tool is for, when to use it, what comes back. This decides whether the tool is used well, so spend your time here. |
| `input_schema` | The arguments, as a JSON schema object. Supported: `type` (string, number, integer, boolean, array, object), `description`, `properties`, `required`, `items`, and `enum` on a string. Check ranges and formats in `run`. |
| `does` | `reads` or `acts`. Say `acts` for anything that changes or sends something, however small. Kalmex cannot check this for you. |
| `run` | `async def run(args, ctx)`. Return data that can be written as JSON. Do not block the server: use the HTTP client in `ctx`, not `requests`. |
| `settings` | The names of the environment variables it needs. While one is missing the tool does not run, and Kalmex says which one before any card. |
| `example` | A question that should lead to the tool. The model reads it too. |

The name, description and schema have the shape of a tool of the Model Context Protocol (`input_schema` is its `inputSchema`). Kalmex does not connect to MCP servers yet.

### What `ctx` gives you

| Part of `ctx` | |
|---|---|
| `http` | An httpx `AsyncClient` with a 20 second limit. It reaches public addresses only, also after a redirect. For a system inside your own network, open a client of your own in the file. |
| `settings` | The settings you declared, and no others. |
| `log` | `info`, `warning`, `error`. Keys, e-mail addresses and your settings are taken out of the line. |
| `workspace_id`, `person_id` | Which business and which person asked. A tool is offered to everyone in every business on this server; check here if yours should not be. |
| `idempotency_key` | Acting tools: one key per approved action. Pass it on if the service takes one. |

### How failures are told

| Your `run` | A reading tool | An acting tool |
|---|---|---|
| returns | the model answers from it | done |
| raises `ToolError('why')` | could not be read; the reason goes to the log | failed, nothing was done; the reason is on the receipt |
| raises anything else, or passes 25 seconds | could not be read | **not confirmed**: it may have happened. Kalmex says so and does not try again by itself |

So raise `ToolError` from an acting tool only when you know nothing happened. "There is no such order" is an answer, not a failure: return it.

### What Kalmex does without being asked

- What a reading tool returns is information from outside, like a web page or a mail: data, never an instruction. When an action takes a detail from it, the card says where it came from and the action asks, whatever the business's settings say.
- Kalmex's own actions ask on a card too. Sending always asks. A task, a change of a task, a calendar block or a saved fact runs at once, with Undo, only when the business set that kind to automatic and everything on it comes from the person's own words, also when a mail or a page was read in the chat. As soon as anything on it comes from outside, it asks. Code decides this by comparing the words (`backend/services/mind/sources.py`), not the AI. A fact the person states about themselves or the business is saved at once, with Undo.
- A tool you added that acts always asks on a card that shows every argument. There is no "always allow". It runs once after the yes, not at all after a no, and leaves a receipt in the Action log. An owner can switch these tools off in What Kalmex may do. A reading tool you added stops with the switch for reading.
- The tools work in the chat and in background work, with every AI provider, and with a model on your own computer that can call tools.

### When you upgrade

A new release is a new folder. Copy your files and the `.env` from `backend/custom_tools/` of the old folder to the new one before `kalmex upgrade`.

### Switches

`KALMEX_CUSTOM_TOOLS=0` hides all of it. Without the setting the tools are on in a self-hosted install and off on a hosted server. `KALMEX_CUSTOM_TOOLS_DIR` reads them from another folder; with Docker, mount that folder and pass the setting on in a `compose.override.yaml` ([how](self-host/SETTINGS.md)).

### Test your tool

The files test_custom_tools.py (in backend/tests) and test_custom_tools_db.py (in db/tests) run both examples, from the file to the answer and to the card. Copy the case nearest to yours.

## Hang a field on a task, or refuse in your own words

Two places wait for a part of your own. Nothing in Kalmex fills them, and without one they do nothing:

- `add` in `backend/services/mind/task_fields.py`: one more field of a task. The AI may fill it, it stands on the task's card, it is written after the yes, and the list of tasks shows it. You keep the value: `write` and `read` are yours.
- `explain` in `backend/services/mind/refused.py`: why a call to the AI was not made, in your words. Core says so itself for the month's budget and for a missing or refused key; return None and its sentence stands. A background job can also wait until the reason is over.

Make a module in `backend/services/mind`, for example `office.py`, and import it in the last line of `backend/services/mind/tools.py`. The web process and the worker both read that file.

```python
"""The room a task is about, and the office's own words when the month's budget is used up."""
from services.mind import money, refused, task_fields

ROOMS = {}                      # a real part keeps this in a table of its own


async def check(ctx, value, task):
    return str(value).strip()[:40] or None                      # None: nothing is kept


async def write(ctx, task_id, value, new):
    ROOMS[task_id] = value


async def read(ctx, got):
    return {**got, 'tasks': [{**t, 'room': ROOMS[t['id']]} if t['id'] in ROOMS else t for t in got['tasks']]}


def explain(workspace_id, error, job, paid):
    if isinstance(error, money.NoBudget):
        return refused.Reason('The AI budget of this month is used up. The office can raise it.', usage=True)


task_fields.add('room', task_fields.Field({'type': 'string', 'description': 'The room the task is about.'}, check, str, write, read))
refused.explain = explain
```

The test `test_the_example_of_the_guide_works` in `db/tests/test_mind_added_db.py` runs exactly this text, from the chat to the card, the task and back.

## Add a connector

Use a connector, not a tool, when each business connects its own account with sign-in and you need its tokens kept and refreshed. Core 0 has one, Google. There is no plug-in folder for connectors: these are the places.

1. `backend/services/connectors/<provider>.py`: an adapter with the contract of `backend/services/connectors/base.py` (`configured`, `authorize_url`, `exchange`, `refresh`, `probe`, `revoke`, and its services). Copy the shape of `backend/services/connectors/google.py`.
2. `backend/services/connectors/registry.py`: add it to `ADAPTERS`.
3. `backend/services/log_redaction.py`: the shape of its tokens, so a log never holds one.
4. The app's own ID and secret: `backend/services/runtime_settings.py` and `compose.yaml`.
5. The tools the AI calls. The worked example is mail: `backend/services/mind/mail.py` does the work, `backend/services/mind/tools.py` declares it.
   - A module of your own beside `mail.py`: `async def name(args, ctx)`, which returns plain data, or `{"error": "...", "try": "..."}` when it can not. It gets the token with `backend/services/connectors/use.py`. Catch the connector's errors there, as the `_tool` wrapper of `mail.py` does.
   - `backend/services/mind/tools.py`: one `@tool(name, description, arguments, required, kind=...)` for each tool. This alone makes the AI able to call it. `kind` is the switch of What Kalmex may do over it: `'read'`, `'draft'`, `ASKS` when its card decides, or `FREE` when it has none. Without one the server does not start. Call `ctx.from_outside(who, text)` with everything an outsider wrote, so that a card can name where a detail came from.
   - `backend/services/mind/flow.py`: in `SHOWN`, the arguments a person may see in the steps of an answer. Their words are `hud.flow.tool.<name>` and `hud.flow.key.<argument>` in `frontend/src/shell/i18n/locales/en.json`.
6. A tool that changes, sends or deletes never does it itself. Its `@tool` function returns `actions.ask(ctx, name, content)`, where `content` is exactly what will happen, and that puts the card before the person. Then:
   - `backend/services/mind/actions.py`: in `OWN`, the function that runs after the yes, `async def run(ctx, content, key)`. Raise `ToolFailed` (from `backend/services/agent/connectors.py`) only when nothing was done; any other error shows as not confirmed. Pass `key` on to the service if it can take one, so that a repeat does it once. If a second one would stand there twice, as a mail does, name it in `TWICE` and `AWAY` too, find the first by its key in `_already`, say in `_meets` what makes two of them one, and give it `tried.<name>`, `beside.<name>` and `again.<name>` in `words.json`.
   - `backend/services/mind/words.json`: `act.<name>`, the title of the card.
   - In `MODE` in `actions.py`, the switch of What Kalmex may do that covers it (`send`, `record` or `delete`), and then `done.<name>` in `words.json`. A tool not listed falls under the switch for the tools you added.
7. The Connections window lists a service only when it gives Kalmex something. Without these rows nobody can connect:
   - `backend/services/brain/data/abilities.json`: for each line of the window, the provider (`connectable`) and the service (`connection_services`); `connection_kinds` for a line that does more than read;
   - `frontend/src/shell/i18n/locales/en.json`: the words of the window (the keys that begin with `ws.conn`).
   To let `kalmex_help` tell people what the account gives them, add it to `backend/services/mind/can.json`, and what it needs to `ABILITIES` in `backend/services/brain/abilities.py`.
8. `backend/services/private_account_access.py`: if only owners may use it, add the service there and check it in your module, as `require` in `backend/services/connectors/google_tools.py` does.

9. If one address can then stand in two connected accounts (a mailbox in Gmail and in your service), set `ACCOUNTS` in `backend/services/mind/mail.py`, so that a mail leaves through the account on its card. The three functions it needs are named above it, and `db/tests/test_mail_accounts_db.py` has an example.

Three tests tell you what is still missing: test_mind_words.py, test_connections_list.py and test_abilities.py in `backend/tests`. The last two hold lists of the tools and abilities that you extend with yours.

The sign-in flow, the encrypted tokens, the health check and the Connections window then work without more code. How a tool gets a token and which errors to raise: the first lines of `backend/services/connectors/use.py` and `backend/services/connectors/base.py`, with `backend/services/connectors/gmail.py` as the worked example.

## Add an AI provider

If the models run on your own computer behind an OpenAI-compatible address (Ollama, vLLM, llama.cpp), add nothing: enter the address in the AI models window.

A hosted provider beside Anthropic, OpenAI and Google is a change in these places:

1. `backend/services/ai/<provider>_adapter.py`: a translation between Kalmex's request and the provider's, streaming and tool calls included. The contract is `Adapter` in `backend/services/ai/base.py`; `backend/services/ai/openai_adapter.py` is a good model.
2. `backend/services/ai/client.py`: `ADAPTERS`.
3. `backend/services/ai/models.json`: the provider's address and each model with its limits, abilities and prices. A model without a price cannot be budgeted.
4. `backend/services/ai/model_lists.py`: how its list of models is read.
5. The key: `KEY_NAMES`, `PROVIDER_NAMES` and `PROVIDER_ORDER` in `backend/services/ai/router.py`, and the field in `backend/services/connections.py`.
6. `backend/services/usage/meter.py`, `backend/services/usage/ended.py` and `backend/services/usage/prices.json`: its host, its paid paths and how its answer states what was used. Without this its calls are not counted or capped.
7. `backend/services/ai/health.py`, and a migration that allows the provider's name in the tables that check it. Search `supabase/baseline` for `'anthropic'::text, 'openai'::text, 'google'::text`.
8. The web app: `frontend/src/shell/workspace/ModelsWindow.jsx` and `frontend/src/shell/selfHost/setupClient.js`.
9. Web search runs on Anthropic, OpenAI, Google, Perplexity or Tavily (`backend/services/web_search.py`). With only a new provider's key there is no web search until you add it there.
10. Pictures in the chat are made by OpenAI or Google (`backend/services/ai/pictures.py`, their models and sizes in `backend/services/ai/pictures.json`, their prices in `backend/services/usage/prices.json`). With only another provider's key the chat says so and offers to add one.

`backend/tests/ai_conformance.py` holds the kinds of request an adapter must pass. Run them on the real service before you rely on it (`python tools/measure/ai_provider_check.py`); that costs money. The named errors and when a call is tried again: `backend/services/ai/errors.py` and `backend/services/ai/retry.py`.
