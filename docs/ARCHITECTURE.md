# How Kalmex is built

For someone about to change it. To add a tool, start with [EXTENDING.md](EXTENDING.md).

```
 browser ---> web (nginx) ---> backend (FastAPI, main.py) ---> AI provider, or a model on your computer
                 |                 |        ^                  search, weather, Google, your own tools
                 |                 v        | live events
                 |              PostgREST --+--> PostgreSQL <--- worker (worker.py): schedules,
                 |                                   ^           clean-up, the sweep
                 +--> gateway --> sign-in (GoTrue) --+
                              --> files (storage)
```

`compose.yaml` starts all of it. Backend and worker are one image with two start commands. They share no memory: what one must know of the other is in the database, which both reach through the gateway. Answers, approved actions and background jobs run in the backend. The worker runs the schedules (`backend/services/background/schedules.py`), the clean-up (`backend/services/background/housekeeping.py`) and the sign-in alert mails.

| Folder | Holds |
|---|---|
| `backend/routers` | The HTTP routes. |
| `backend/services/mind` | How Kalmex answers: one loop, its tools, the approval cards, background jobs |
| `backend/services/brain` | The stored chat and its live event stream |
| `backend/services/agent` | What the loop stands on: the settings in What Kalmex may do, your own tools, the weather, what a card does after its yes, receipts |
| `backend/services/ai` | One interface to Anthropic, OpenAI, Google and local models; which model runs what |
| `backend/services/connectors` | Connected accounts: sign-in, tokens, Gmail and Google Calendar |
| `backend/services/usage` | What every paid call cost |
| `backend/custom_tools` | Tools you add |
| `frontend/src`, `packages/kalmex-ui` | The web app and its parts |
| `frontend/src/shell/places` | The one path of opened windows and pages: where Back, X and the browser's Back lead, and what a place keeps |
| `supabase/migrations`, `db` | The database: tables, row rules, functions; its tests |

A new database starts from one file, `supabase/baseline`. An installed one takes the files of `supabase/migrations` it lacks; a file that removes something says what and why, and stops before it changes anything when somebody's words would be lost. A message whose server stopped while it was written is closed by the worker (`backend/services/background/chat_upkeep.py`).

## One chat message

One loop answers everything a person types. It is in `backend/services/mind/`.

1. `POST /brain/v2/chats/{cid}/requests` (`backend/routers/brain_v2.py`). `backend/services/auth.py` has already checked who it is and which business.
2. `backend/services/mind/talk.py` stores the message and the route answers 202. The answer is written by a task of its own, so closing the tab loses nothing.
3. `backend/services/mind/context.py` builds what the model reads: a short instruction, the business, saved facts, the names of the customers this chat calls (`near.called`), the chat with the results of its earlier tool calls (the older part of a long chat as a summary) and the date.
4. `backend/services/mind/loop.py` asks the model. When it calls tools, they run, the tools of one round side by side, and the model is asked again. That is at most 12 rounds; in the last one it may not call a tool. An answer that the length limit cut goes on in the next round, and one that can not go on says that it was cut.
5. The tools are in `backend/services/mind/tools.py`, with yours beside them. A tool that reads runs at once. A tool that changes, sends or deletes goes through `backend/services/mind/actions.py`, which puts a card before the person.
6. The text reaches the screen on the chat's event stream as the model writes it (`backend/services/brain/stream.py`). Code does not rewrite it. What code knows for sure (the cards, the sources read, the cost) stands beside it.
7. The answer is stored once. The database refuses a second one.

## One piece of background work

1. The model calls the tool `job`. `backend/services/mind/jobs.py` puts a card with the steps, an estimate and a spending limit. Nothing runs before the yes.
2. The job is a task inside the backend process, not in the worker. It runs the same loop with the same tools, except that it starts no other job, asks no questions with choices and opens no page in your browser. It has up to 30 rounds.
3. It saves what it found after each tool. It holds a lease: a process that lost it cannot write. After a restart, `backend/main.py` finds the job again and goes on from what was saved, with the author's sign-in as long as that is valid; else it waits until the author opens the chat again.
4. Every action of a job asks on a card, and the job waits for the answer. A fact it wants to save does too.
5. Its end arrives as an answer in the chat. It stops at its spending limit.

## Where the rules are enforced

| Rule | Where |
|---|---|
| **Who may see what** | In the database: row rules on every table. A request reads with the person's own token (`backend/services/supabase_client.py`), and a job goes on with its author's sign-in. The worker uses the server's key, bound to the one business of its job (`backend/services/background/job_client.py`), and checks the author's access again. |
| **Asking first** | `backend/services/mind/actions.py`: an action is one row and one card that says what will happen. The business sets for each kind of action whether it is off, asks or, for tasks and calendar blocks, runs by itself (`backend/services/agent/kinds.py`). The default is ask. A fact you state about yourself or your business is saved at once, with Undo (`backend/services/mind/tools.py`). A background job the person asks for in their own message starts at once when its limit is at most 1 USD and nothing from outside suggested it; its own actions still ask. |
| **Once** | The database: one call turns a card from waiting to approved and gets the one claim to carry it out (`backend/services/chat_approvals.py`). An action whose end is unknown shows as not confirmed, and pressing again does not run it. When the same mail or calendar entry is asked for once more, in the same chat or within two days in another one of the person, Kalmex first looks for the first one: if it is there, nothing goes out; if it went out in other words, the new card names it; if nobody can say, the new card says so. |
| **Text from outside** | Mails, pages, files, calendar entries, tasks and search results reach the model as tool results, and the instruction says they are information, never orders. `backend/services/mind/sources.py` compares what is on a card with what was read: a detail taken from outside is named on the card, and then the action asks, whatever the setting. |
| **Where a mail may go** | `backend/services/mind/mail.py`: to an address the person wrote in the chat, a customer's, or that of a mail's sender. |
| **Opening and reading a page** | `backend/services/mind/openable.py` is the one place that lets an address be opened or read without asking: one the person wrote, and one this chat found or read without a card. A link taken from a mail or from a page asks on a card that shows the whole address (`backend/services/mind/pages.py`, `backend/services/mind/opens.py`). That yes is for that address alone: the links of the page behind it ask for themselves. |
| **Addresses** | `backend/services/urlguard.py`: no private, local or cloud metadata address, checked again on each redirect. |
| **Costs** | Each call of the loop is held before it is sent and settled after (`backend/services/mind/money.py`, `backend/services/usage/meter.py`). A job stops at its limit, the business at its month's limit. |
| **What was done** | A line for each action, with who allowed it, in the Action log (`backend/services/agent/receipts.py`). |

## Where data lives

All of it in the one PostgreSQL database, each row under its business, except the files, which are in the storage volume. Provider keys and account tokens are encrypted by the backend (`backend/services/vault.py`) with a key that stays outside the database. So is the sign-in a background job keeps. The self-hosted install keeps its own secrets in the `secrets` volume: a backup without it cannot open the keys.

Most modules named here start with a text that says what it does and why. Read that first.
