"""The load tests (a machine of their own: `python tools/check.py --only flood`) run on the same throwaway stack as
the database tests: one PostgreSQL cluster, PostgREST and the auth stand-in (db/tests/conftest.py)."""
from db.tests.conftest import app_stack, cluster  # noqa: F401 - pytest fixtures
