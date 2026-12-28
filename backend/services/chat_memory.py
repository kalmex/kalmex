"""The chat list: each business's saved conversations, their titles, a search of their summaries,
deleting one, and the clean-up queue of the files a deleted chat stored. Original words remain the source of truth."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timezone
from uuid import UUID

from services.supabase_client import get_supabase, in_request


log = logging.getLogger(__name__)


def clean_id(value: str) -> str:
    return str(UUID(str(value)))


class ChatNotYours(ValueError):
    """Feature 3.1: a shared chat is read only for everyone but its author (routes answer 403)."""


def require_author(entry: dict) -> None:
    from services.auth import principal
    who = principal()
    if who is not None and str(entry.get('author_id') or '') != str(who.person_id):
        raise ChatNotYours('Only the author of this chat can change it')


def directory_entry(user_id: str, chat_id: str, client=None) -> dict:
    client = client or get_supabase()
    rows = (client.rpc("kalmex_chat_read", {"p_user": user_id, "p_chat": clean_id(chat_id)})
            .select("*").execute().data or [])
    if not rows:
        raise ValueError("Chat not found")
    return rows[0]


def rename_chat(user_id: str, chat_id: str, title: str, client=None) -> dict:
    title = " ".join((title or "").split())[:120]
    if not title:
        raise ValueError("Enter a title")
    client = client or get_supabase()
    require_author(directory_entry(user_id, chat_id, client))
    return client.rpc("kalmex_chat_rename", {
        "p_user": user_id, "p_chat": clean_id(chat_id), "p_title": title,
    }).execute().data


async def tick_workspace(user_id: str) -> dict:
    """Retry the durable cleanup queue for one business."""
    def sweep():
        db = get_supabase()
        cleaned = cleanup_blobs(user_id=user_id)
        overdue = db.rpc("kalmex_chat_erase_file_status", {"p_user": user_id}).execute().data
        if overdue:
            log.warning("Chat file cleanup retry threshold exceeded for workspace %s", user_id)
        return {"files_cleaned": cleaned}

    return await asyncio.to_thread(sweep)


async def erase_due(user_id: str) -> dict:
    """Each erase is its own database transaction so interrupted sweeps can resume."""
    def sweep():
        db = get_supabase()
        due = trash_operation(user_id, "erase_due", client=db) or []
        erased = 0
        for cid in due:
            try:
                result = trash_operation(user_id, "erase", cid, db)
                erased += int(result.get("outcome") == "erased")
            except Exception:
                log.warning("Chat erase will retry for workspace %s and chat %s", user_id, cid)
        return {"chats_erased": erased}

    return await asyncio.to_thread(sweep)


async def workspaces_with_work(ids: list[str]) -> set:
    def read():
        if in_request():
            raise RuntimeError("the waiting files are the clean-up job's, never a request's")
        db = get_supabase()
        rows = (db.table("kalmex_chat_blob_cleanup").select("user_id")
                .in_("user_id", ids).limit(5000).execute().data or [])
        return {str(row["user_id"]) for row in rows}

    return await asyncio.to_thread(read)


async def workspaces_with_due_chats(ids: list[str]) -> set:
    def read():
        # The dispatcher's demand probe across businesses, run in its service scope. A person's request must
        # never reach it: the signed-in role may not read this table, and a person has no business here.
        if in_request():
            raise RuntimeError("workspaces_with_due_chats is the dispatcher's, never a request's")
        db = get_supabase()
        rows = (db.table("kalmex_chat_trash").select("user_id").in_("user_id", ids)
                .is_("erased_at", "null").lte("erase_after", datetime.now(timezone.utc).isoformat())
                .limit(5000).execute().data or [])
        return {str(row["user_id"]) for row in rows}

    return await asyncio.to_thread(read)


# Feature 1.2: the cleanup removes a stored file only when its path lies in the queue row's own
# business folder: sources/<workspace>/... or email-images/<workspace>/... (the folders the storage
# rules give a business). Anything else (a path of another business, an artifact image under images/,
# which has no business folder yet) is never deleted: the queue row is dropped and the file kept.
_OWN_FOLDERS = ("sources", "email-images")


def in_own_folder(path: str, workspace: str) -> bool:
    parts = str(path or "").split("/")
    return (len(parts) >= 3 and parts[0] in _OWN_FOLDERS and parts[1] == str(workspace)
            and all(parts) and ".." not in parts)


def cleanup_blobs(*, user_id: str | None = None) -> int:
    # the names of waiting files are the server's only: no person's client reads this list
    if in_request():
        raise RuntimeError("the waiting files are the clean-up job's, never a request's")
    client = get_supabase()
    query = client.table("kalmex_chat_blob_cleanup").select("path,attempts,user_id")
    if user_id is not None:
        query = query.eq("user_id", user_id)
    rows = query.order("queued_at").limit(20).execute().data or []
    cleaned = 0
    for row in rows:
        if not in_own_folder(row["path"], row.get("user_id")):
            log.warning("Chat file cleanup: kept a file outside the business folder of its queue row")
            client.table("kalmex_chat_blob_cleanup").delete().eq("path", row["path"]).eq("user_id", row["user_id"]).execute()
            continue
        try:
            client.storage.from_("kalmex-work-private").remove([row["path"]])
            client.table("kalmex_chat_blob_cleanup").delete().eq("path", row["path"]).execute()
            cleaned += 1
        except Exception:
            client.table("kalmex_chat_blob_cleanup").update({"attempts": row["attempts"] + 1}).eq("path", row["path"]).execute()
            log.exception("Chat file cleanup failed")
    return cleaned


_DATE_ISO = re.compile(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b")
_DATE_DMY = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d\d|\d\d)\b")
_MONTHS = "january february march april may june july august september october november december".split()
_DATE_WORDS = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(_MONTHS) + r")\s+(20\d\d|\d\d)\b|"
    r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),?\s+(20\d\d|\d\d)\b", re.I,
)


def _year(value: str) -> int:
    n = int(value)
    return 2000 + n if n < 100 else n


def _day(text: str) -> tuple[date | None, str]:
    for pattern, converter in (
        (_DATE_ISO, lambda m: date(int(m[1]), int(m[2]), int(m[3]))),
        (_DATE_DMY, lambda m: date(_year(m[3]), int(m[2]), int(m[1]))),
        (_DATE_WORDS, lambda m: date(_year(m[3] or m[6]),
                                     _MONTHS.index((m[2] or m[4]).lower()) + 1,
                                     int(m[1] or m[5]))),
    ):
        match = pattern.search(text)
        if match:
            try:
                return converter(match), text[:match.start()] + " " + text[match.end():]
            except ValueError:
                pass
    return None, text


def search_summaries(user_id: str, query: str = "", *, day: str = "", limit: int = 20,
                     offset: int = 0, client=None) -> dict:
    client = client or get_supabase()
    found_day, cleaned = _day(query)
    selected = day or (found_day.isoformat() if found_day else "")
    terms = " ".join(w for w in re.findall(r"[\w]+", cleaned.casefold())
                     if w not in {"what", "when", "how", "did", "have", "has", "were", "was", "we", "i", "you", "do", "done", "doing", "happened", "worked", "work", "say", "said", "discuss", "discussed", "on", "in", "the", "a", "all", "every", "chat", "chats", "conversation", "conversations", "review", "analyze", "analyse", "analysis", "our", "my", "past", "previous", "older", "tell", "me", "about", "summary", "summaries", "history", "find", "search"})
    if not selected and not terms and query.strip() and not re.search(r"\b(all|every|past|previous|history)\b", query, re.I):
        return {"items": [], "has_more": False, "reason": "Name a date, subject, or all chats."}
    result = client.rpc("kalmex_chat_summaries_search", {"p_user": user_id, "p_query": terms,
                    "p_day": selected or None, "p_limit": max(1, min(50, int(limit))),
                    "p_offset": max(0, int(offset))}).execute().data or {}
    return {**result, "date_israel": selected or None, "subject": terms,
            "offset": max(0, int(offset)), "coverage": "partial" if result.get("has_more") else "complete",
            "note": "Summaries are finding aids. Read original messages for exact words or proof of completed work."}



# the trash functions by their whole names: the registry's writer search reads the functions a backend file spells,
# and a name joined at run time would reach every kalmex_chat_* function (it fails closed)
TRASH_FUNCTIONS = {
    "trash": "kalmex_chat_trash",
    "trash_list": "kalmex_chat_trash_list",
    "restore": "kalmex_chat_restore",
    "erase": "kalmex_chat_erase",
    "erase_due": "kalmex_chat_erase_due",
}


def trash_operation(user_id: str, operation: str, chat_id: str | None = None, client=None):
    client = client or get_supabase()
    function = TRASH_FUNCTIONS.get(operation)
    if function is None:
        raise ValueError("unknown trash operation")
    params = {"p_user": user_id}
    if chat_id is not None:
        params["p_chat"] = clean_id(chat_id)
    result = client.rpc(function, params).execute().data
    return result
