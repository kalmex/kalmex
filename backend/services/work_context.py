"""Versioned assignment decisions. No model calls, IO, or phrase-based routing.

The coordinator supplies an interpreted command. This module validates its target
and lifecycle; it does not decide what a user's sentence means or grant authority.
Work revisions change with the brief. Sequence numbers change on every event.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from typing import Protocol
from uuid import UUID


class WorkConflict(ValueError):
    pass


class WorkMissing(LookupError):
    pass


def canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identity(value: str) -> str:
    return str(UUID(value))


def required(value: object, name: str, limit: int = 8000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be nonempty text of at most {limit} characters")
    return value.strip()


def exact_fields(values: object) -> dict:
    if not isinstance(values, dict) or len(values) > 40:
        raise ValueError("Brief must be an object with at most 40 fields")
    for key, value in values.items():
        required(key, "brief field", 80)
        # Keep original text verbatim, including intentional whitespace/case.
        if not isinstance(value, str) or len(value) > 12000:
            raise ValueError("Brief values must be text of at most 12000 characters")
    return deepcopy(values)


def question_field(value):
    field=required(value,'field',80)
    if field.startswith('_owner_') or field in {'preparation_plan','preparation_evidence','dependency_evidence'}:
        raise ValueError('Questions cannot replace trusted work evidence or owner records')
    return field


@dataclass(frozen=True)
class Command:
    user_id: str
    conversation_id: str
    work_id: str
    event_id: str
    expected_sequence: int
    action: str
    data: dict

    def request(self) -> dict:
        if type(self.expected_sequence) is not int or self.expected_sequence < 0:
            raise ValueError("Expected sequence must be a nonnegative integer")
        if not isinstance(self.data, dict):
            raise ValueError("Command data must be an object")
        value = dict(user_id=identity(self.user_id),
                     conversation_id=identity(self.conversation_id),
                     work_id=identity(self.work_id), event_id=identity(self.event_id),
                     expected_sequence=self.expected_sequence,
                     action=self.action, data=self.data)
        if len(canonical(value).encode("utf-8")) > 65536:
            raise ValueError("Command exceeds 64 KiB")
        return value


def apply(current: dict | None, command: Command) -> dict:
    """Return a new record; never mutate the caller's record or input command."""
    req = command.request()
    action, data = command.action, command.data
    allowed = {
        "create": {"objective", "specialist", "medium", "brief"},
        "revise": {"brief"}, "ask": {"question_id", "field", "question"},
        "answer": {"question_id", "answer"}, "assign": {"job_id"},
        "result": {"job_id", "revision", "result"},
        "fail": {"job_id", "revision", "reason", "unknown"},
        "retry": set(), "cancel": set(),
        "accept": {"job_id", "revision", "checks"},
        "reject": {"job_id", "revision", "reason"},
        "correct": {"job_id", "revision", "checks"},
        "worker_ask": {"job_id", "revision", "question_id", "field", "question"},
    }
    supplied=set(data)-({'checks'} if action=='reject' else set())
    if action not in allowed or supplied != allowed[action]:
        raise ValueError("Unknown action or unexpected/missing command fields")
    if current is None:
        if action != "create" or command.expected_sequence != 0:
            raise WorkMissing("No work matched this conversation")
        return dict(user_id=req["user_id"], conversation_id=req["conversation_id"],
                    work_id=req["work_id"], sequence=1, revision=1, status="draft",
                    objective=required(data["objective"], "objective"),
                    specialist=required(data["specialist"], "specialist", 80),
                    medium=required(data["medium"], "medium", 80),
                    brief=exact_fields(data["brief"]), question=None,
                    execution=None, result=None, failure=None)
    for name in ("user_id", "conversation_id", "work_id"):
        if current[name] != req[name]:
            raise WorkMissing("No work matched this conversation")
    if current["sequence"] != command.expected_sequence:
        raise WorkConflict("Work changed; reload it before applying this decision")
    if action == "create":
        raise WorkConflict("Work already exists")
    row = deepcopy(current)
    if row["status"] == "cancelled":
        raise WorkConflict("Cancelled work cannot be changed")
    if action == "revise":
        if row["status"] == "outcome_unknown":
            raise WorkConflict("Reconcile the unknown external outcome first")
        row["brief"].update(exact_fields(data["brief"]))
        row.update(revision=row["revision"] + 1, status="draft", question=None,
                   execution=None, result=None, failure=None)
        # Previous candidates remain in immutable work events. Keeping full
        # rejected images/reviews here would grow every later owner revision.
        row.pop('corrections', None)
    elif action in {"ask", "worker_ask"}:
        if action == "worker_ask":
            matching_execution(row, data, "assigned")
        elif row["status"] != "draft":
            raise WorkConflict("Only an unassigned draft can collect details")
        row.update(status="waiting_for_information", question={
            "id": identity(data["question_id"]),
            "field": question_field(data["field"]),
            "text": required(data["question"], "question"),
            "revision": row["revision"],
        })
    elif action == "answer":
        question = row["question"]
        if (row["status"] != "waiting_for_information" or not question
                or question["id"] != identity(data["question_id"])
                or question["revision"] != row["revision"]):
            raise WorkConflict("The answer does not match the current question")
        required(data["answer"], "answer", 12000)
        destination = question_field(question["field"])
        answer = data["answer"]
        if destination == 'lead_id' and row['brief'].get('purpose') == 'email_draft':
            # Older saved recipient questions asked for a person but were bound
            # to a UUID field. Preserve a human name as a name, then let the
            # canonical writer resolve it exactly within this owner's records.
            # This grants no identity and never guesses from a partial match.
            try:
                answer = identity(answer.strip())
            except (ValueError, TypeError, AttributeError):
                import re
                if not 2 <= len(answer.strip()) <= 160 or any(ord(c) < 32 for c in answer) or re.fullmatch(r'[0-9a-fA-F-]{16,}', answer.strip()):
                    raise ValueError('Answer with the customer full name or a valid recorded identity')
                destination = 'recipient_name'
                row['brief'].pop('lead_id', None)
        row["brief"][destination] = answer
        row.update(revision=row["revision"] + 1, status="draft", question=None,
                   execution=None, result=None, failure=None)
        row.pop('corrections', None)
    elif action == "assign":
        if row["status"] != "draft":
            raise WorkConflict("Only a complete draft can be assigned")
        row.update(status="assigned", execution={"job_id": identity(data["job_id"]),
                                                 "revision": row["revision"]})
    elif action in {"result", "fail"}:
        execution = row["execution"]
        if (row["status"] != "assigned" or not execution
                or execution["job_id"] != identity(data["job_id"])
                or type(data["revision"]) is not int
                or data["revision"] != row["revision"]):
            raise WorkConflict("Result belongs to a different or superseded assignment")
        if action == "result":
            result = data["result"]
            if not isinstance(result, dict) or not result.get("evidence"):
                raise ValueError("A result requires evidence")
            # A receipt is only a candidate. Domain checks must accept it later.
            row.update(status="checking", result=deepcopy(result))
        else:
            if type(data["unknown"]) is not bool:
                raise ValueError("Unknown outcome must be a boolean")
            row.update(status="outcome_unknown" if data["unknown"] else "failed",
                       failure=required(data["reason"], "failure reason"))
    elif action == "retry":
        if row["status"] != "failed":
            raise WorkConflict("Only a known failed attempt can return to draft")
        row.update(status="draft", execution=None, failure=None)
    elif action == "correct":
        matching_execution(row, data, "checking")
        checks = data['checks']
        if (not isinstance(checks, dict) or checks.get('passed') is not False
                or not checks.get('evidence') or not checks.get('reason')):
            raise ValueError('Correction requires a known rejected result and review evidence')
        history = row.get('corrections', [])
        if any(item['revision'] == row['revision'] for item in history):
            raise WorkConflict('Only one automatic correction is allowed per accepted revision')
        row['corrections'] = [*history, {'revision':row['revision'],
            'candidate':deepcopy(row['result']), 'checks':deepcopy(checks)}]
        row.update(status='assigned', result=None, failure=None)
    elif action in {"accept", "reject"}:
        matching_execution(row, data, "checking")
        if action == "accept":
            checks = data["checks"]
            if (not isinstance(checks, dict) or checks.get("passed") is not True
                    or not checks.get("evidence")):
                raise ValueError("Acceptance requires successful checks and evidence")
            row["result"]["checks"] = deepcopy(checks)
            row["status"] = "ready"
        else:
            if 'checks' in data:
                if not isinstance(data['checks'],dict) or data['checks'].get('passed') is not False:
                    raise ValueError('Rejection checks must describe a failed review')
                row['result']['checks']=deepcopy(data['checks'])
            row.update(status="failed", failure=required(data["reason"], "rejection reason"))
    elif action == "cancel":
        row.update(status="cancelled", question=None)
    row["sequence"] += 1
    return row


def matching_execution(row: dict, data: dict, status: str) -> None:
    execution = row.get("execution") or {}
    if (row["status"] != status or execution.get("job_id") != identity(data["job_id"])
            or type(data["revision"]) is not int or data["revision"] != row["revision"]):
        raise WorkConflict("Decision belongs to a different or superseded assignment")


class Store(Protocol):
    async def get(self, user_id: str, conversation_id: str, work_id: str) -> dict | None: ...
    async def replay(self, command: Command) -> dict | None: ...
    async def commit(self, command: Command, record: dict) -> dict: ...


async def execute(store: Store, command: Command) -> dict:
    """Replay exact deliveries before checking stale sequence; commit must be atomic."""
    command.request()
    replay = await store.replay(command)
    if replay is not None:
        return replay
    current = await store.get(command.user_id, command.conversation_id, command.work_id)
    return await store.commit(command, apply(current, command))


def summary(records: list[dict], *, total: int, limit: int = 6) -> dict:
    """Bounded context; caller supplies the authoritative count, not page length."""
    if total < len(records) or limit < 1:
        raise ValueError("Invalid summary count or limit")
    items = [{"work_id": r["work_id"], "specialist": r["specialist"],
              "objective": r["objective"][:240], "status": r["status"],
              "revision": r["revision"], "question": r["question"]}
             for r in records[:min(limit, 20)]]
    return {"total": total, "shown": len(items), "items": items}


def event_key(command: Command) -> str:
    return hashlib.sha256(canonical(command.request()).encode("utf-8")).hexdigest()
