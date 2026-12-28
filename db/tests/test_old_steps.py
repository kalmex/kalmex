"""db/tools/old_steps.json says of every change the archive leaves out exactly what its file says."""
import pytest

from db.tools import old_steps

pytestmark = pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')


def test_the_list_of_old_steps_is_what_the_files_say():
    made = old_steps.make()
    assert len(made) > 200 and made == old_steps.listed()


def test_a_copy_without_the_files_reads_the_same_from_the_list(monkeypatch):
    names = sorted(old_steps.listed())
    from_files = [old_steps.functions(old_steps.MIGRATIONS / name) for name in names]
    order = old_steps.every_change()
    monkeypatch.setattr(old_steps, 'MIGRATIONS', old_steps.ROOT / 'supabase' / 'not-here')
    assert [old_steps.functions(old_steps.MIGRATIONS / name) for name in names] == from_files
    assert [p.name for p in old_steps.every_change()] == names and set(names) <= {p.name for p in order}
