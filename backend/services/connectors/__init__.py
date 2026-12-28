"""The connection framework: connect, check, reconnect and disconnect any
outside account per business. Several accounts of one service per business, each its own connection.

    base.py      the adapter contract and the errors callers see
    google.py    the Google adapter (OAuth 2.0 web server flow with PKCE; Gmail, Calendar, Drive)
    registry.py  the providers a business can connect
    store.py     the connection rows and their tokens: tokens only in S08's vault, written with the row in one
                 database transaction (migrations 20261026180000 and 20261026180100)
    flow.py      start, complete (the person's own request), disconnect (the provider's revoke, then the vault)
    use.py       a valid access token, one refresh at a time, check at use
    health.py    the health check and the job kind `connection_health` (S11's worker)
    chat.py      what the chat says when a connection needs reconnecting

The routes: backend/routers/connections.py. The screens: frontend/src/shell/workspace/ConnectionsWindow.jsx.
New behaviour for a business is behind the feature flag `connections` (flow.FLAG): new connections and
the readers' use of them.
"""
