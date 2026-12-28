"""One compare-and-save home for mutations of shared owner settings.

Callbacks change only their own fields on a fresh deep copy. A concurrent save
causes a bounded reread, never replacement with an earlier whole record.
"""
from copy import deepcopy
from services.supabase_client import get_supabase


def compare_save(client, user, previous, changed):
    """Keep large JSON comparisons in a POST, never in a request URL.

    The database performs the comparison and write together. Missing installation
    is an error, never permission to overwrite a concurrent owner's changes.
    """
    return client.rpc('compare_kalmex_owner_settings', {
        'p_user': user, 'p_previous': previous, 'p_changed': changed,
    }).execute().data is True


def mutate(user, operation, *, client=None, require_existing=False):
    if not isinstance(user,str) or not user.strip() or len(user)>128:
        raise ValueError('The settings owner is required')
    client=client or get_supabase()
    for _ in range(5):
        rows=client.table('user_settings').select('autonomy_levels').eq('user_id',user).limit(1).execute().data
        if not rows and require_existing:
            raise RuntimeError('Owner settings unavailable')
        raw=rows[0].get('autonomy_levels') if rows else None
        if raw is not None and not isinstance(raw,dict):
            raise ValueError('Owner settings need review before changing them')
        old=raw or {}
        changed=deepcopy(old)
        value=operation(changed)
        if not rows:
            try:
                written=client.table('user_settings').insert({'user_id':user,'autonomy_levels':changed}).execute()
            except Exception as exc:
                if '23505' not in str(exc) and 'duplicate' not in str(exc).lower():
                    raise
                continue
        else:
            if compare_save(client,user,raw,changed):
                return value
            continue
        if written.data:
            return value
    raise RuntimeError('Owner settings changed repeatedly. Reload before saving.')
