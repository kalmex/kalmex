"""Read-only metrics. Failed reads never become numbers, including zero."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from services.supabase_client import get_supabase
from services import workspace_settings

# id: table (or the guarded function LIST, or a registry item WORK), timestamp column, period, equality filters, sum column
LIST = 'kalmex_list_workspaces'
# the deck's work counts read the registry's one read of work: work.items `total` by its
# state group (stores.json work.items `states`), with the person's own client, as the Work window counts it
WORK = 'work.items'
SOURCES = {
    'chats.today': ('kalmex_chat_directory', 'started_at', 'day', {}, None),
    'chats.this_week': ('kalmex_chat_directory', 'started_at', 'week', {}, None),
    'messages.today': ('kalmex_chat_turns', 'created_at', 'day', {}, None),
    'messages.this_week': ('kalmex_chat_turns', 'created_at', 'week', {}, None),
    'ai.cost.today': ('kalmex_usage_ledger', 'settled_at', 'day', {'status': ('settled', 'expired')}, 'cost_usd'),
    'ai.calls.today': ('kalmex_usage_ledger', 'reserved_at', 'day', {}, None),
    'team.members': (LIST, None, None, {}, None),
    'business.current': (LIST, None, None, {}, None),
    'jobs.waiting': (WORK, None, None, {'state': 'waiting'}, None),
    'jobs.working': (WORK, None, None, {'state': 'working'}, None),
    'jobs.failed': (WORK, None, None, {'state': 'failed'}, None),
    'jobs.finished': (WORK, None, None, {'state': 'finished'}, None),
    'connections.connected': ('kalmex_connections', None, None, {'status': 'connected'}, None),
}
UNCONNECTED = ('ig.followers.daily',)
EXTERNAL = ('calendar.count',)


def catalog():
    from services.registry.look import registry

    stores = registry()
    # the planned lines first, the real items over them: a line of `open` that names an item (it has no `tables`)
    # never takes that item's record away
    records = {entry['item']: entry for entry in stores['open'] if 'item' in entry}
    records.update(stores['items'])
    by_table = {table: key for key, entry in records.items() for table in entry.get('tables', [])}

    metrics = []
    for key in (*SOURCES, *UNCONNECTED, *EXTERNAL):
        table, _, _, filters, _ = SOURCES.get(key, (None, None, None, {}, None))
        record = WORK if table == WORK else by_table.get(table)
        entry = records.get(record, {})
        states = entry['states'].get(filters.get('state'), []) if record == WORK else []
        metrics.append({'id': key, 'source': key.split('.')[0], 'record': record,
                        'live': bool(entry.get('live')), 'states': states})
    return metrics


def bounds(now, zone, period, week_start=0):
    start = now.astimezone(ZoneInfo(zone)).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'week':
        start -= timedelta(days=(start.weekday() - week_start) % 7)
    end = start + timedelta(days=7 if period == 'week' else 1)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def membership(client, metric, workspace):
    """The team's size and the business itself, from the person's own list of businesses: the guarded function the
    business switcher calls. The person's own token cannot read workspace_members or workspaces (the hosted database
    grants the signed-in role no SELECT on them: FACTS-READ-FIX), so the tables are never read here. The list holds
    each business the person belongs to with its member count; a business that is not on it is not counted."""
    rows = [r for r in client.rpc(LIST, {}).execute().data or [] if str(r.get('id')) == str(workspace)]
    if len(rows) != 1:
        raise ValueError('not a business of the person')
    if metric == 'business.current':
        return 1
    value = rows[0].get('member_count')
    if type(value) is not int or value < 1:
        raise ValueError('invalid count')
    return value


def _sees_business_totals() -> bool:
    """The person of this request is an owner or an admin of its business: they read its usage as totals. Anyone
    else reads the ledger rows its read rule lets them read (their own work and the business's shared work)."""
    from services.tenancy import current_workspace
    ctx = current_workspace()
    return ctx is not None and ctx.role in ('owner', 'admin')


def read(metric, workspace, *, now=None):
    if metric not in SOURCES and metric not in UNCONNECTED and metric not in EXTERNAL:
        raise KeyError('unknown_metric')
    now = now or datetime.now(timezone.utc)
    result = {'id': metric, 'as_of': now.isoformat(), 'source': metric.split('.')[0]}
    if metric in UNCONNECTED:
        return dict(result, state='not_connected', offered=False)
    if metric in EXTERNAL:
        return external(metric, workspace, result, now)
    table, timestamp, period, filters, summed = SOURCES[metric]
    try:
        client = get_supabase()
        if metric == 'connections.connected':
            from services import private_account_access
            from services.registry import reads
            from services.tenancy import current_workspace

            ctx = current_workspace()
            same = ctx is not None and ctx.workspace_id == workspace
            role = ctx.role if same else None
            rows = reads.connections_accounts(client, workspace, 'screen', role=role,
                                              person_id=ctx.person_id if same else None)
            if private_account_access.hidden_reason(role) and not rows:
                return dict(result, state='not_available')
            return dict(result, state='value', value=sum(row['status'] == 'connected' for row in rows))
        start = end = None
        if period:
            settings = workspace_settings.from_row(workspace, workspace_settings._read(workspace))
            start, end = bounds(now, settings.timezone, period, {'monday': 0, 'friday': 4, 'saturday': 5, 'sunday': 6}[settings.week_start])
            result.update(start=start.isoformat(), end=end.isoformat())
        if table == LIST:
            return dict(result, state='value', value=membership(client, metric, workspace))
        if table == WORK:
            from services.registry import reads
            got = reads.work_items(client, workspace, 'total', filter=filters)
            if not got.get('recorded') or type(got.get('count')) is not int:
                raise ValueError('invalid count')
            return dict(result, state='value', value=got['count'])
        if table in ('kalmex_chat_directory', 'kalmex_chat_turns'):
            rpc = 'kalmex_week_metric_count' if period == 'week' else 'kalmex_metric_count'
            value = client.rpc(rpc, {
                'p_user': workspace, 'p_metric': metric,
            }).execute().data
            if type(value) is not int or value < 0:
                raise ValueError('invalid count')
            return dict(result, state='value', value=value)
        if table == 'kalmex_usage_ledger' and _sees_business_totals():
            # an owner or an admin: the business's own total, every charge counted, also the charges of a member's
            # private chat, which the ledger's read rule never shows them one by one (kalmex_usage_totals)
            got = client.rpc('kalmex_usage_totals', {'p_user': workspace, 'p_from': start.isoformat(),
                                                      'p_to': end.isoformat()}).execute().data
            if not isinstance(got, dict) or (summed and got.get('cost_usd') is None) \
                    or (not summed and type(got.get('calls')) is not int):
                raise ValueError('invalid total')
            return dict(result, state='value', value=str(Decimal(str(got['cost_usd']))) if summed else got['calls'])
        query =client.table(table).select(summed or 'id', count='exact').eq('user_id', workspace)
        for key, value in filters.items():
            query = query.in_(key, list(value)) if isinstance(value, tuple) else query.eq(key, value)
        if period:
            query = query.gte(timestamp, start.isoformat()).lt(timestamp, end.isoformat())
        if summed:
            # Refuse incomplete results rather than reporting a truncated total.
            response = query.range(0, 9999).execute()
            if response.count is None or response.count != len(response.data):
                raise ValueError('incomplete metric')
            value = str(sum((Decimal(str(r[summed])) for r in response.data), Decimal(0)))
        else:
            response = query.limit(1).execute()
            if response.count is None:
                raise ValueError('missing count')
            value = response.count
        return dict(result, state='value', value=value)
    except Exception:
        return dict(result, state='source_failing')


def external(metric, workspace, result, now):
    from services.connectors import use
    from services.connectors.base import NotConnected, ConnectionNeedsReconnect
    from services.connectors.google import endpoints, _client
    from services.private_account_access import require_owner
    service = 'calendar'
    try:                                # the one door, for the run's author (fix 2: no author, no read)
        require_owner(workspace, 'calendar')
    except PermissionError:
        return dict(result, state='not_available')
    try:
        row = use.pick(workspace, 'google', service)
        result['source'] = 'google'
        token = use.access_token(workspace, row, service=service)
        with _client() as client:
            def get(url, params=None):
                nonlocal token
                response = client.get(url, params=params, headers={'Authorization': 'Bearer ' + token})
                if response.status_code == 401:
                    token = use.unauthorized(workspace, row, token, service)
                    response = client.get(url, params=params, headers={'Authorization': 'Bearer ' + token})
                if response.status_code in (401, 403):
                    from services.connectors.google import refusal
                    reason = refusal(response.status_code, response.json())
                    if response.status_code == 401:
                        use.refused(workspace, row, 'unauthorized', 'Metric source refused access', service)
                    if reason == 'scope_missing':      # this service's permission only, never the whole account
                        use.service_refused(workspace, row, 'scope_missing', 'a permission Kalmex needs was not given',
                                            service, token)
                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict):
                    raise ValueError('invalid source')
                return body
            # Today's events of the person's own calendar: what the Calendar permission allows. The list of
            # calendars needs a permission Kalmex does not ask for, and one refused read there marked the whole
            # Calendar connection as lost.
            settings = workspace_settings.from_row(workspace, workspace_settings._read(workspace))
            start, end = bounds(now, settings.timezone, 'today')
            url = endpoints().calendar + '/calendars/primary/events'
            extra = {'timeMin': start.isoformat(), 'timeMax': end.isoformat(), 'singleEvents': 'true'}
            result.update(start=start.isoformat(), end=end.isoformat())
            items, pages, page = [], set(), None
            while True:
                params = {'maxResults': 100, **extra}
                if page:
                    params['pageToken'] = page
                body = get(url, params)
                items.extend(body.get('items', []))
                page = body.get('nextPageToken')
                if not page:
                    break
                if page in pages or len(items) > 10000:
                    raise ValueError('incomplete source')
                pages.add(page)
            return dict(result, state='value', value=sum(1 for e in items if e.get('status') != 'cancelled'))
    except PermissionError:
        return dict(result, state='not_available')
    except NotConnected:
        return dict(result, state='not_connected')
    except ConnectionNeedsReconnect:
        return dict(result, state='connection_expired')
    except Exception:
        return dict(result, state='source_failing')
