"""Local mail records. All queries use the signed-in chat and person."""
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from services import chat_pictures
from services.agent.connectors import ToolFailed

TABLE = 'kalmex_mail_drafts'
MAX_BYTES = 20 * 1024 * 1024


def _own(ctx, query):
    return query.eq('user_id', ctx.workspace_id).eq('author_id', ctx.person_id)


def _chat(ctx, query, draft_id):
    try:
        draft_id = str(UUID(str(draft_id)))
    except ValueError:                                      # a name a model made up
        raise ToolFailed('This draft is unavailable in this chat.') from None
    return _own(ctx, query).eq('conversation_id', ctx.conversation_id).eq('id', draft_id)


def get(ctx, draft_id):
    rows = _chat(ctx, ctx.client.table(TABLE).select('*'), draft_id).execute().data
    if not rows:
        raise ToolFailed('This draft is unavailable in this chat.')
    return rows[0]


def last_sender(ctx):
    rows = (_own(ctx, ctx.client.table(TABLE).select('last_sender')).not_.is_('used_at', 'null')
            .order('used_at', desc=True).limit(1).execute().data)
    return rows[0]['last_sender'] if rows else None


def filled(ctx, place, most=5):
    """What this person put into an open place of this name on their drafts before, the last one first (services/mind/open_places.py)."""
    rows = (_own(ctx, ctx.client.table(TABLE).select('filled:body->filled')).not_.is_('body->filled', 'null')
            .order('used_at', desc=True, nullsfirst=False).limit(50).execute().data)
    return list(dict.fromkeys(str(value) for row in rows if (value := (row['filled'] or {}).get(place))))[:most]


def write(ctx, body, old=None):
    table = ctx.client.table(TABLE)
    if not old:
        return table.insert({'user_id': ctx.workspace_id, 'author_id': ctx.person_id,
                             'conversation_id': ctx.conversation_id, 'body': body}).execute().data[0]
    query = _chat(ctx, table.update({'body': body, 'revision': old['revision'] + 1, 'saved': None}), old['id'])
    rows = (query.eq('revision', old['revision']).is_('sending', 'null').is_('saving', 'null')
            .execute().data)
    if not rows:
        raise ToolFailed('The draft changed, was sent or is in use.')
    return rows[0]


def claim(ctx, draft, field, key):
    # One approved revision can have several open cards. Only one may enter Gmail.
    query = _chat(ctx, ctx.client.table(TABLE).update({field: key}), draft['id'])
    query = query.eq('revision', draft['revision']).is_('saving', 'null').is_('sending', 'null')
    if field == 'saving':
        query = query.is_('saved', 'null')
    return bool(query.execute().data)


def finish(ctx, draft, field, key, result=None):
    values = {field: None}
    if result:
        values.update(last_sender=result['mailbox'], used_at=datetime.now(UTC).isoformat())
        if field == 'sending':
            values.update(sent=result, sending=key)
        else:
            values.update(saved=result)
    query = _chat(ctx, ctx.client.table(TABLE).update(values), draft['id'])
    if not query.eq(field, key).eq('revision', draft['revision']).execute().data:
        raise ToolFailed('The mail result could not be recorded.')


def note_saved(ctx, draft, saved):
    """What became of the saved draft in Gmail. Only while it is still this very draft."""
    query = _chat(ctx, ctx.client.table(TABLE).update({'saved': saved}), draft['id'])
    query.eq('revision', draft['revision']).is_('saving', 'null').is_('sending', 'null').execute()


def _file(ctx, ref):
    source = chat_pictures.one(ctx.client, ctx.workspace_id, ctx.conversation_id, ref)
    if source:
        return source['name'], source['mime'], chat_pictures.fetch(ctx.client, ctx.workspace_id, source)
    # A saved Kalmex document is text. Export its actual stored answer as UTF-8.
    rows = (ctx.client.table('kalmex_chat_results').select('title,answer').eq('user_id', ctx.workspace_id)
            .eq('conversation_id', ctx.conversation_id).eq('author_id', ctx.person_id)
            .eq('id', ref).execute().data)
    if not rows:
        raise ToolFailed('A file is unavailable in this chat.')
    return chat_pictures.clean_name(rows[0]['title']) + '.txt', 'text/plain', rows[0]['answer'].encode()


def attachments(ctx, refs):
    if not isinstance(refs, list):
        raise ToolFailed('Choose files from this chat.')
    manifest, parts, total = [], [], 0
    for item in refs:
        ref = str(UUID(item['id'] if isinstance(item, dict) else item))
        name, mime, data = _file(ctx, ref)
        total += len(data)
        if total > MAX_BYTES:
            raise ToolFailed('The attached files together exceed 20 MB.')
        if not name or not name.isprintable() or '/' in name or chr(92) in name:
            raise ToolFailed('Choose a file with a plain name.')
        # `print` tells whether the file is still the one that was shown. It is bound to the file's id, so it is not the name
        # the file is stored under: a card is read by everybody who reads the chat.
        manifest.append({'id': ref, 'name': name, 'size': len(data), 'mime': mime,
                         'print': sha256(ref.encode() + b':' + data).hexdigest()})
        parts.append((name, mime, data))
    return manifest, parts
