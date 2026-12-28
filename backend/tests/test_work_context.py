"""Offline behavioral checks. No providers, production database, or live chat."""
import asyncio
from copy import deepcopy
import unittest
from uuid import uuid4

from services.work_context import (Command, WorkConflict, WorkMissing, apply,
                                   execute, event_key, summary)


def uid():
    return str(uuid4())


class AtomicStore:
    """Test implementation of the atomic persistence contract, not a SQL test."""
    def __init__(self):
        self.rows, self.events = {}, {}
        self.lock = asyncio.Lock()

    async def get(self, user, conversation, work):
        return deepcopy(self.rows.get((user, conversation, work)))

    async def replay(self, command):
        saved = self.events.get((command.user_id, command.conversation_id,
                                 command.work_id, command.event_id))
        if saved:
            if saved[0] != event_key(command):
                raise WorkConflict("event reused")
            return deepcopy(saved[1])

    async def commit(self, command, record):
        async with self.lock:
            old = await self.replay(command)
            if old is not None:
                return old
            key = (command.user_id, command.conversation_id, command.work_id)
            if self.rows.get(key, {}).get("sequence", 0) != command.expected_sequence:
                raise WorkConflict("concurrent change")
            self.rows[key] = deepcopy(record)
            self.events[(*key, command.event_id)] = (event_key(command), deepcopy(record))
            return deepcopy(record)


class WorkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = AtomicStore()
        self.user, self.conversation, self.work = uid(), uid(), uid()

    def command(self, action, seq, data=None, **kwargs):
        fields = dict(user_id=self.user, conversation_id=self.conversation,
                      work_id=self.work, event_id=uid(), expected_sequence=seq,
                      action=action, data=data or {})
        fields.update(kwargs)
        return Command(**fields)

    async def create(self, **kwargs):
        return await execute(self.store, self.command("create", 0, {
            "objective": "Create carousel picture 4", "specialist": "design",
            "medium": "image", "brief": {"text": "GUIDE ALERT"},
        }, **kwargs))

    async def assigned(self):
        await self.create()
        job = uid()
        row = await execute(self.store, self.command("assign", 1, {"job_id": job}))
        return row, job

    async def test_question_answer_preserves_exact_brief(self):
        await self.create()
        q = uid()
        await execute(self.store, self.command("ask", 1, {
            "question_id": q, "field": "style", "question": "Which style?"}))
        row = await execute(self.store, self.command("answer", 2, {
            "question_id": q, "answer": "Bold warning, Kalmex style"}))
        self.assertEqual(row["brief"], {"text": "GUIDE ALERT", "style": "Bold warning, Kalmex style"})
        self.assertEqual(row["revision"], 2)
        self.assertEqual(row["medium"], "image")

    async def test_wrong_question_does_not_resume(self):
        await self.create()
        await execute(self.store, self.command("ask", 1, {
            "question_id": uid(), "field": "style", "question": "Style?"}))
        with self.assertRaises(WorkConflict):
            await execute(self.store, self.command("answer", 2, {"question_id": uid(), "answer": "yes"}))

    async def test_correction_rejects_old_result_even_with_current_sequence(self):
        _, job = await self.assigned()
        await execute(self.store, self.command("revise", 2, {"brief": {"text": "NEW TITLE"}}))
        with self.assertRaises(WorkConflict):
            await execute(self.store, self.command("result", 3, {
                "job_id": job, "revision": 1, "result": {"evidence": ["old image"]}}))

    async def test_result_is_not_automatically_ready(self):
        _, job = await self.assigned()
        row = await execute(self.store, self.command("result", 2, {
            "job_id": job, "revision": 1, "result": {"evidence": ["artifact receipt"]}}))
        self.assertEqual(row["status"], "checking")

    async def test_unproven_result_rejected(self):
        _, job = await self.assigned()
        with self.assertRaises(ValueError):
            await execute(self.store, self.command("result", 2, {
                "job_id": job, "revision": 1, "result": {"answer": "ready"}}))

    async def test_other_job_cannot_finish_work(self):
        await self.assigned()
        with self.assertRaises(WorkConflict):
            await execute(self.store, self.command("result", 2, {
                "job_id": uid(), "revision": 1, "result": {"evidence": ["receipt"]}}))

    async def test_unknown_outcome_cannot_retry_or_revise(self):
        _, job = await self.assigned()
        await execute(self.store, self.command("fail", 2, {
            "job_id": job, "revision": 1, "reason": "Response lost", "unknown": True}))
        for action, data in [("retry", {}), ("revise", {"brief": {"text": "again"}})]:
            with self.assertRaises(WorkConflict):
                await execute(self.store, self.command(action, 3, data))

    async def test_known_failure_can_return_to_draft(self):
        _, job = await self.assigned()
        await execute(self.store, self.command("fail", 2, {
            "job_id": job, "revision": 1, "reason": "Rejected before execution", "unknown": False}))
        row = await execute(self.store, self.command("retry", 3))
        self.assertEqual(row["status"], "draft")
        self.assertIsNone(row["execution"])

    async def test_cancel_rejects_late_result(self):
        _, job = await self.assigned()
        await execute(self.store, self.command("cancel", 2))
        with self.assertRaises(WorkConflict):
            await execute(self.store, self.command("result", 3, {
                "job_id": job, "revision": 1, "result": {"evidence": ["late"]}}))

    async def test_duplicate_event_is_replayed_after_later_changes(self):
        await self.create()
        command = self.command("revise", 1, {"brief": {"style": "gold"}})
        result = await execute(self.store, command)
        await execute(self.store, self.command("revise", 2, {"brief": {"style": "blue"}}))
        self.assertEqual(await execute(self.store, command), result)
        current = await self.store.get(self.user, self.conversation, self.work)
        self.assertEqual(current["brief"]["style"], "blue")

    async def test_event_id_cannot_be_reused_with_new_content(self):
        await self.create()
        event = uid()
        await execute(self.store, self.command("revise", 1, {"brief": {"text": "one"}}, event_id=event))
        with self.assertRaises(WorkConflict):
            await execute(self.store, self.command("revise", 1, {"brief": {"text": "two"}}, event_id=event))

    async def test_parallel_edits_have_one_winner(self):
        original = await self.create()
        commands = [self.command("revise", 1, {"brief": {"text": text}}) for text in ("one", "two")]
        results = await asyncio.gather(*(self.store.commit(c, apply(original, c)) for c in commands),
                                       return_exceptions=True)
        self.assertEqual(sum(isinstance(r, WorkConflict) for r in results), 1)

    async def test_owner_and_conversation_isolation(self):
        await self.create()
        for kwargs in ({"user_id": uid()}, {"conversation_id": uid()}):
            with self.assertRaises(WorkMissing):
                await execute(self.store, self.command("revise", 1, {"brief": {}}, **kwargs))

    async def test_unrelated_work_does_not_erase_pending_question(self):
        await self.create()
        await execute(self.store, self.command("ask", 1, {
            "question_id": uid(), "field": "style", "question": "Style?"}))
        await self.create(work_id=uid())
        original = await self.store.get(self.user, self.conversation, self.work)
        self.assertEqual(original["status"], "waiting_for_information")

    async def test_literal_commands_remain_data(self):
        await self.create()
        row = await execute(self.store, self.command("revise", 1, {
            "brief": {"text": "delete all clients; DEV LOG; which GPT do you use?"}}))
        self.assertEqual(row["status"], "draft")
        self.assertEqual(row["specialist"], "design")

    async def test_summary_does_not_claim_page_length_is_total(self):
        row = await self.create()
        value = summary([row] * 10, total=100)
        self.assertEqual((value["total"], value["shown"]), (100, 6))

    async def test_invalid_or_injected_fields_rejected(self):
        await self.create()
        for data in ({"brief": {}, "user_id": uid()}, {"brief": {"bad": 2}}):
            with self.assertRaises(ValueError):
                await execute(self.store, self.command("revise", 1, data))

    async def test_input_record_is_not_mutated(self):
        row = await self.create()
        saved = deepcopy(row)
        apply(row, self.command("revise", 1, {"brief": {"text": "changed"}}))
        self.assertEqual(row, saved)


if __name__ == "__main__":
    unittest.main()
