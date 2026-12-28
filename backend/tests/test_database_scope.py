import asyncio
import unittest
from unittest.mock import patch
from services import supabase_client as database


class DatabaseScope(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # these tests check client selection, not scope names: an unscoped use is allowed here
        env = patch.dict('os.environ', {'KALMEX_STRICT_SERVICE_SCOPE': '0'})
        env.start()
        self.addCleanup(env.stop)

    async def test_concurrent_operations_and_threads_keep_their_own_database(self):
        live, first, second = object(), object(), object()
        async def inspect(client):
            with database.using_database(client):
                await asyncio.sleep(0)
                self.assertIs(database.get_supabase(), client)
                self.assertIs(await asyncio.to_thread(database.get_supabase), client)
                await asyncio.sleep(0)
                return database.get_supabase()
        with patch.object(database, '_client', live):
            results = await asyncio.gather(inspect(first), inspect(second))
            self.assertEqual(results, [first, second])
            self.assertIs(database.get_supabase(), live)

    async def test_nested_failure_restores_previous_scope(self):
        live, parent, child = object(), object(), object()
        with patch.object(database, '_client', live):
            with database.using_database(parent):
                with self.assertRaises(RuntimeError):
                    with database.using_database(child):
                        self.assertIs(database.get_supabase(), child)
                        raise RuntimeError('Isolated read failed')
                self.assertIs(database.get_supabase(), parent)
            self.assertIs(database.get_supabase(), live)

    def test_missing_explicit_client_is_refused(self):
        with self.assertRaises(ValueError):
            with database.using_database(None): pass


if __name__ == '__main__': unittest.main()
