from tests.guard_commands import command


def test_plain_pytest_functions_are_not_an_import_pass(tmp_path):
    path = tmp_path / 'test_fixture.py'
    path.write_text('def test_real(monkeypatch):\n    assert False\n', encoding='utf-8')
    assert command(path, 'python') == ['python','-m','pytest','-q',str(path)]


def test_named_tests_use_discovery_even_with_a_script_runner(tmp_path):
    path = tmp_path / 'test_script.py'
    path.write_text('def test_real():\n    assert True\nif __name__ == "__main__":\n    test_real()\n', encoding='utf-8')
    assert command(path, 'python') == ['python','-m','pytest','-q',str(path)]


def test_pytest_word_in_comment_does_not_change_script(tmp_path):
    path = tmp_path / 'test_script.py'
    path.write_text('# import pytest\nassert True\n', encoding='utf-8')
    assert command(path, 'python') == ['python',str(path)]
