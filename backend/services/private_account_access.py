"""A business's connected private accounts (mailbox, calendars, drafts, files) belong to one workspace and are read
for its owners only.

require_owner(workspace_id, account, person_id=None) is the one door to every private account (the Google tools'
door, connectors/google_tools.allowed, the metrics reader and any future one): it judges the run's author, the
person the running context carries (every run carries its author: services/tenancy.run_as_author, entered by the
auth gate for a request, by the engine for a piece of work, by the worker and background_run for a job and a
repeated request; S23 - CONNECTIONS-LIST fix 2), with that person's role in the business read now
(services/tenancy.author_role_now, the one reader). A run with no author is refused, never taken for the
owner; staff seats (admin, member) never read the owner's mailbox, calendars, drafts or files.
"""

import logging

logger = logging.getLogger(__name__)

# the services of a connection whose tools read for the workspace's owners only (every Google service: mail and its
# reply drafts, calendar, drive); the Connections window says so to admins and members (registry.providers: serves)
OWNER_ONLY_SERVICES = frozenset({'mail', 'drafts', 'calendar', 'drive'})


def serves(role) -> bool:
    """Whether the owner-only services read for a person of this role. No role is no author: refused. The one rule
    for the door below and the Connections window."""
    return role == 'owner'


# the one fixed answer for everyone who may not see which accounts are connected (the window, the chat, the abilities
# block, the system check): the same whether or not an account exists, so it tells nothing
OWNER_ONLY = 'owner_only'


def sees_own(role) -> bool:
    """Whether a person who is not an owner sees the accounts they connected themselves: whoever may connect an account
    (an admin). Owners see every account (`serves`); no other role sees one."""
    from services.auth import ROLES
    return role in ROLES and ROLES.index(role) >= ROLES.index('admin')


def hidden_reason(role) -> str | None:
    """`owner_only` for every role but an owner, whatever the business holds; None for an owner. One answer for
    "you may not see this", never "there is nothing" and never "it is broken"."""
    return None if serves(role) else OWNER_ONLY


def is_owner(workspace_id: str, person_id: str | None) -> bool:
    """The person is an owner of the business now (no person: no)."""
    if not workspace_id or not person_id:
        return False
    from services.tenancy import author_role_now
    return serves(author_role_now(str(workspace_id), str(person_id)))


def require_owner(workspace_id: str, account: str, person_id: str | None = None) -> None:
    """Pass only for a run whose author is an owner of this business now. The author is the running context's person
    (every run carries its author: services/tenancy.run_as_author; a person's request carries the asker). A caller may
    name the person its tool context is for (`person_id`); a name that is not the run's author is refused, so the
    door never judges anyone but the person the run is for."""
    from services.tenancy import current_workspace
    ctx = current_workspace()
    author = ctx.person_id if ctx is not None and ctx.workspace_id == str(workspace_id) else None
    if person_id is not None and str(person_id) != str(author or ''):
        raise PermissionError(f'The connected {account} is available only to its owner.')
    if not is_owner(workspace_id, author):
        raise PermissionError(f'The connected {account} is available only to its owner.')
