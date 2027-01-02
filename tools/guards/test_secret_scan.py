import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.guards import secret_scan


class AssignmentScanTests(unittest.TestCase):
    VALUE = 'abcdefghijkl' + 'mnopqrstuvwx1234'

    def scan(self, name, contents):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / name).write_text(contents, encoding='utf-8')
            with patch.object(secret_scan, 'ROOT', Path(root)):
                return secret_scan.pattern_scan([name])

    def test_an_unpacked_archive_is_read_and_an_empty_folder_is_no_pass(self):
        with tempfile.TemporaryDirectory() as root, patch.object(secret_scan, 'ROOT', Path(root)), \
                patch.object(secret_scan, 'gitleaks_bin', lambda: (None, 'not here')), \
                patch.dict(os.environ, {'KALMEX_GITLEAKS': '', 'KALMEX_REQUIRE_GITLEAKS': ''}), \
                contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(io.StringIO()) as problem:
            self.assertEqual(secret_scan.main([]), 2)
            self.assertIn('found no file to read', problem.getvalue())
            (Path(root) / 'backend').mkdir()
            (Path(root) / 'backend' / 'planted.py').write_text(f'API_KEY = "{self.VALUE}"', encoding='utf-8')
            self.assertEqual(secret_scan.main([]), 1)
            self.assertIn('backend/planted.py:1 secret assignment', said.getvalue())

    def test_python_assignment(self):
        self.assertEqual(self.scan('plant.py', f'API_KEY = "{self.VALUE}"'),
                         ['plant.py:1 secret assignment'])

    def test_env_assignment_with_dotted_value(self):
        jwt = 'eyJhbGci' + 'OiJIUzI1NiJ9.' + 'a' * 24
        self.assertEqual(self.scan('.env.plant.example', f'SUPABASE_SERVICE_ROLE_KEY={jwt}'),
                         ['.env.plant.example:1 secret assignment'])

    def test_known_key_in_sql_comment(self):
        key = 'sk-' + 'ant-' + 'x' * 40
        self.assertIn('plant.sql:1 Anthropic key', self.scan('plant.sql', f'-- pasted {key}'))

    def test_json_password(self):
        value = 'Zx9' * 8
        self.assertEqual(self.scan('plant.json', f'{{"password": "{value}"}}'),
                         ['plant.json:1 secret assignment'])

    def test_sql_prose(self):
        self.assertEqual(self.scan('prose.sql', '-- token: kalmex_request_routing_add pre-wrote routing.work'), [])

    def test_hash_comment_prose(self):
        self.assertEqual(self.scan('prose.py', '# the secret: keep_workspace_ids_private_always'), [])

    def assert_shell_assignment(self, command, line=1):
        for name in ('plant.sh', 'plant.bash'):
            with self.subTest(name=name):
                self.assertEqual(self.scan(name, command), [f'{name}:{line} secret assignment'])

    def test_shell_assignment_at_line_start(self):
        self.assert_shell_assignment(f'API_KEY={self.VALUE}')

    def test_shell_assignment_after_another_assignment(self):
        self.assert_shell_assignment(f'FOO=1 API_KEY={self.VALUE} ./run.sh')

    def test_shell_export_assignments(self):
        self.assert_shell_assignment(f'export API_KEY={self.VALUE}')
        self.assert_shell_assignment(f'export OTHER API_KEY="{self.VALUE}"')
        self.assert_shell_assignment(f'FOO=1 export API_KEY={self.VALUE}')
        self.assert_shell_assignment(f'export "API_KEY={self.VALUE}"')

    def test_shell_env_assignment(self):
        self.assert_shell_assignment(f'env A=1 API_KEY={self.VALUE} cmd')
        self.assert_shell_assignment(f"env 'API-KEY={self.VALUE}' cmd")

    def test_shell_declare_assignment(self):
        self.assert_shell_assignment(f"declare -x OTHER API_KEY='{self.VALUE}'")

    def test_shell_assignment_after_and(self):
        self.assert_shell_assignment(f'cd x && API_KEY={self.VALUE} ./run')

    def test_shell_assignment_between_semicolons(self):
        self.assert_shell_assignment(f'cd x; API_KEY={self.VALUE} ; ./run')

    def test_shell_assignment_after_or(self):
        self.assert_shell_assignment(f'cd x || API_KEY={self.VALUE} ./run')

    def test_shell_assignment_after_pipe(self):
        self.assert_shell_assignment(f'printf input | API_KEY={self.VALUE} ./run')

    def test_shell_assignment_after_continuation(self):
        self.assert_shell_assignment(f'FOO="two words" \\\n  API_KEY={self.VALUE} ./run', line=2)

    def test_shell_comment_prose(self):
        self.assertEqual(self.scan('prose.sh', '# token: some_function_name'), [])
        self.assertEqual(self.scan('prose.sh', f'echo done # ; API_KEY={self.VALUE}'), [])

    def test_known_key_in_shell_comment(self):
        key = 'sk-' + 'ant-' + 'x' * 40
        self.assertIn('plant.sh:1 Anthropic key', self.scan('plant.sh', f'# pasted {key}'))

    def test_shell_prose_in_command_arguments(self):
        self.assertEqual(self.scan('prose.sh', f'printf %s "note; API_KEY={self.VALUE}"'), [])
        self.assertEqual(self.scan('prose.sh', f'printf %s "API_KEY={self.VALUE}"'), [])
        self.assertEqual(self.scan('prose.sh', f'printf %s API_KEY={self.VALUE}'), [])
        self.assertEqual(self.scan('prose.sh', f'printf %s $(date) API_KEY={self.VALUE}'), [])

    def test_shell_heredoc_prose(self):
        script = f"cat <<'NOTE'\nAPI_KEY={self.VALUE}\nNOTE\nAPI_KEY={self.VALUE} cmd"
        self.assert_shell_assignment(script, line=4)

    def test_shell_heredoc_command_substitution(self):
        script = (f'check() {{ test -n "$API_KEY" && printf active; }}\n'
                  f'cat <<TEXT\n$(API_KEY={self.VALUE} check)\nTEXT')
        self.assert_shell_assignment(script, line=3)

    def test_shell_heredoc_bash(self):
        self.assert_shell_assignment(f'bash <<EOF\nAPI_KEY={self.VALUE} ./run\nEOF', line=2)

    def test_shell_heredoc_quoted_sh_stdin(self):
        self.assert_shell_assignment(f"sh -s <<'EOF'\nAPI_KEY={self.VALUE} ./run\nEOF", line=2)

    def test_shell_heredoc_tab_indented_bash(self):
        self.assert_shell_assignment(f'bash <<-EOF\n\tAPI_KEY={self.VALUE} ./run\n\tEOF', line=2)

    def test_shell_heredoc_zsh_with_leading_stdin_redirect(self):
        self.assert_shell_assignment(f'0<<EOF /bin/zsh\nAPI_KEY={self.VALUE} ./run\nEOF', line=2)

    def test_shell_heredoc_shell_via_env(self):
        self.assert_shell_assignment(f'env TRACE=1 bash <<EOF\nAPI_KEY={self.VALUE} ./run\nEOF', line=2)

    def assert_shell_heredoc_assignment(self, opener):
        self.assert_shell_assignment(f'{opener}\nAPI_KEY={self.VALUE}\nEOF\n', line=2)

    def test_shell_heredoc_command_wrapper(self):
        self.assert_shell_heredoc_assignment('command bash <<EOF')

    def test_shell_heredoc_builtin_wrapper(self):
        self.assert_shell_heredoc_assignment('builtin source /dev/stdin <<EOF')

    def test_shell_heredoc_env_wrapper_with_options(self):
        self.assert_shell_heredoc_assignment('env bash -s <<EOF')
        self.assert_shell_heredoc_assignment('env -i -u TRACE -- TRACE=1 bash -s <<EOF')
        self.assert_shell_heredoc_assignment('env -iu TRACE bash -s <<EOF')

    def test_shell_heredoc_env_split_string_short(self):
        self.assert_shell_heredoc_assignment("env -S 'bash -s' <<EOF")

    def test_shell_heredoc_env_split_string_long(self):
        self.assert_shell_heredoc_assignment("env --split-string='sh -s' <<EOF")
        self.assert_shell_heredoc_assignment("env --split-string 'sh -s' <<EOF")

    def test_shell_inline_env_split_string(self):
        self.assert_shell_assignment(f'''env -S "bash -c 'API_KEY={self.VALUE} cmd'"''')

    def test_shell_heredoc_env_split_string_cat_is_prose(self):
        script = f"env -S 'cat' <<EOF\nAPI_KEY={self.VALUE}\nEOF\n"
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_env_split_string_reuses_wrapper_rules(self):
        self.assert_shell_heredoc_assignment("env -iS'nice -n 4 /bin/bash' 3<<EOF /dev/fd/3")
        self.assert_shell_heredoc_assignment("env -S 'TRACE=1 sh' -s <<EOF")
        self.assert_shell_heredoc_assignment(r"env -S 'sh\_-s # script follows' <<EOF")
        self.assert_shell_assignment(f"""env -S 'API_KEY={self.VALUE} cat'""")
        self.assert_shell_assignment(rf'''env -S "sh -c \"API_KEY={self.VALUE} :\""''')

    def test_shell_env_split_string_inline_prose_and_invalid_usage(self):
        for opener in (
            f'''env -S "bash -c 'printf %s API_KEY={self.VALUE}'"''',
            '''env -S "bash -c 'printf ok'"''',
            '''env -S "bash -s '"''',
            "env -u -S cat",
        ):
            with self.subTest(opener=opener):
                script = f'{opener} <<EOF\nAPI_KEY={self.VALUE}\nEOF\n'
                self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_exec_wrapper(self):
        self.assert_shell_heredoc_assignment('exec sh <<EOF')
        self.assert_shell_heredoc_assignment('exec -a shell sh <<EOF')

    def test_shell_heredoc_nohup_wrapper(self):
        self.assert_shell_heredoc_assignment('nohup bash <<EOF')

    def test_shell_heredoc_sudo_wrapper(self):
        self.assert_shell_heredoc_assignment('sudo --user nobody -g nobody TRACE=1 bash <<EOF')

    def test_shell_heredoc_time_wrapper(self):
        self.assert_shell_heredoc_assignment('time -p bash <<EOF')

    def test_shell_heredoc_nice_wrapper(self):
        self.assert_shell_heredoc_assignment('nice -n 4 bash <<EOF')

    def test_shell_heredoc_combined_wrappers(self):
        self.assert_shell_heredoc_assignment('command -p env --unset=TRACE nice --adjustment=4 /bin/bash <<EOF')

    def test_shell_heredoc_script_descriptor(self):
        self.assert_shell_heredoc_assignment('bash 3<<EOF /dev/fd/3')

    def test_shell_heredoc_descriptor_duplicated_to_stdin(self):
        self.assert_shell_heredoc_assignment('bash 3<<EOF <&3')

    def test_shell_heredoc_descriptor_opened_by_exec(self):
        self.assert_shell_heredoc_assignment('exec 3<<EOF; bash <&3')

    def test_shell_heredoc_descriptor_used_after_delimiter(self):
        script = f'exec 3<<EOF\nAPI_KEY={self.VALUE}\nEOF\nbash <&3\n'
        self.assert_shell_assignment(script, line=2)

    def test_shell_heredoc_descriptor_path_duplicated_to_stdin(self):
        self.assert_shell_heredoc_assignment('bash 3<<EOF </dev/fd/3')

    def test_shell_heredoc_descriptor_duplication_keeps_original_input(self):
        self.assert_shell_heredoc_assignment('bash 3<<EOF 4<&3 3</dev/null <&4')

    def test_shell_heredoc_overwritten_stdin_is_prose(self):
        script = f'bash <<EOF </dev/null\nAPI_KEY={self.VALUE}\nEOF\n'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_wrong_descriptor_is_prose(self):
        script = f'bash 3<<EOF /dev/fd/4\nAPI_KEY={self.VALUE}\nEOF\n'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_descriptor_opened_in_subshell_is_not_inherited_by_parent(self):
        script = f'(exec 3<<EOF)\nAPI_KEY={self.VALUE}\nEOF\nbash <&3\n'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_wrapped_cat_is_prose(self):
        script = f'command env -i cat 3<<EOF <&3 >notes.txt\nAPI_KEY={self.VALUE}\nEOF\n'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_command_lookup_is_prose(self):
        script = f'command -v bash <<EOF\nAPI_KEY={self.VALUE}\nEOF\n'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_source_stdin(self):
        self.assert_shell_assignment(f'source /dev/stdin <<EOF\nAPI_KEY={self.VALUE} ./run\nEOF', line=2)

    def test_shell_heredoc_eval(self):
        script = ("eval '. /dev/stdin' <<'EOF'\n"
                  f'API_KEY={self.VALUE}\n'
                  'test -n "$API_KEY" && printf executed\n'
                  'EOF\n')
        self.assert_shell_assignment(script, line=2)
        git = shutil.which('git')
        git_bash = Path(git).resolve().parents[1] / 'bin' / 'bash.exe' if git and os.name == 'nt' else None
        bash = str(git_bash) if git_bash and git_bash.is_file() else shutil.which('bash')
        if not bash:
            self.skipTest('Bash is needed to verify eval executes the fixture')
        env = {key: value for key, value in os.environ.items() if key not in ('API_KEY', 'BASH_ENV', 'ENV')}
        result = subprocess.run([bash, '--noprofile', '--norc', '-s'], input=script, text=True,
                                capture_output=True, timeout=10, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'executed')

    def test_shell_heredoc_backtick_substitution(self):
        self.assert_shell_assignment(f'cat <<EOF\n`API_KEY={self.VALUE} ./run`\nEOF', line=2)

    def test_shell_heredoc_cat_prose(self):
        script = f'cat > notes.txt <<EOF\n# token: some_function_name\nAPI_KEY={self.VALUE}\nEOF'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_literal_substitution(self):
        for opener, body in (("cat <<'EOF'", '$('), ('cat <<EOF', r'\$(')):
            with self.subTest(opener=opener):
                script = f'{opener}\n{body}API_KEY={self.VALUE} ./run)\nEOF'
                self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_shell_script_operand(self):
        script = f'bash ./reader <<EOF\nAPI_KEY={self.VALUE}\nEOF'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_non_stdin_descriptor(self):
        script = f'bash 3<<EOF\nAPI_KEY={self.VALUE}\nEOF'
        self.assertEqual(self.scan('prose.sh', script), [])

    def test_shell_heredoc_known_key(self):
        key = 'gh' + 'p_' + 'x' * 36
        for opener in ("cat <<'EOF'", 'cat <<EOF', 'bash <<EOF'):
            with self.subTest(opener=opener):
                self.assertEqual(self.scan('plant.sh', f'{opener}\n# pasted {key}\nEOF'),
                                 ['plant.sh:2 GitHub token'])

    def test_shell_heredocs_on_one_line_keep_their_commands(self):
        script = f'cat <<FIRST; bash <<SECOND\nAPI_KEY={self.VALUE}\nFIRST\nAPI_KEY={self.VALUE}\nSECOND'
        self.assert_shell_assignment(script, line=4)

    def test_shell_heredoc_nested_shell(self):
        script = f"bash <<'OUTER'\nsh <<'INNER'\nAPI_KEY={self.VALUE} ./run\nINNER\nOUTER"
        self.assert_shell_assignment(script, line=3)

    def test_assignments_follow_file_syntax_and_keep_line_numbers(self):
        for path, assignment in [
            ('app.py', f'API_KEY: str = "{self.VALUE}"'),
            ('app.ts', f'const settings = {{api_key: "{self.VALUE}"}}'),
            ('app.yaml', f'  - api-key: "{self.VALUE}"'),
            ('app.toml', f'settings = {{ "api-key" = "{self.VALUE}" }}'),
            ('app.sql', f"SET LOCAL app.api_key TO '{self.VALUE}';"),
            ('app.sql', f"SELECT pg_catalog.set_config('app.api_key', '{self.VALUE}', false);"),
        ]:
            with self.subTest(path=path, assignment=assignment):
                self.assertEqual(self.scan(path, '\n' + assignment), [f'{path}:2 secret assignment'])

    def test_prose_and_comments_do_not_assign(self):
        for path, contents in [
            ('notes.md', f'API_KEY = "{self.VALUE}"'),
            ('app.py', f'"""\nAPI_KEY = "{self.VALUE}"\n"""'),
            ('app.js', f'/*\nAPI_KEY = "{self.VALUE}"\n*/'),
            ('app.json', r'{"note": "the \"password\": \"' + self.VALUE + r'\""}'),
            ('app.json', '{"invalid_token": "refusal.code.invalid_token"}'),
            ('app.yaml', f'description: |\n  token: {self.VALUE}'),
            ('app.yaml', f'- |\n  token: {self.VALUE}'),
            ('app.toml', f'description = """\napi_key = "{self.VALUE}"\n"""'),
            ('app.sql', f"/* SET app.api_key TO '{self.VALUE}'; */"),
            ('app.sql', f"/* /* nested */ SET app.api_key TO '{self.VALUE}'; */"),
            ('app.sql', f"SELECT $note$ SET app.api_key TO '{self.VALUE}'; $note$;"),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.scan(path, contents), [])

    def test_assignments_after_yaml_block_text_and_inside_sql_routines(self):
        yaml = f'- description: |\n    token: {self.VALUE}\n  api_key: "{self.VALUE}"'
        sql = f"DO $block$\nBEGIN\n  SET app.api_key TO '{self.VALUE}';\nEND;\n$block$;"
        self.assertEqual(self.scan('app.yaml', yaml), ['app.yaml:3 secret assignment'])
        self.assertEqual(self.scan('app.sql', sql), ['app.sql:3 secret assignment'])
