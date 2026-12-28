"""Publish environment and public configuration from one installation state."""
import json
import os
import shlex
from urllib.parse import quote, urlunsplit

CONFIGS = ('backend', 'db', 'auth', 'rest', 'storage')


def database_url(user, password):
    return urlunsplit(('postgresql', f'{user}:{quote(password, safe="")}@db:5432', '/postgres', '', ''))


def write_config(output, contents, mode=0o600):
    pending = output.with_name('.' + output.name + '.tmp')
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(contents)
        pending.chmod(mode)
        stream.flush()
        os.fsync(stream.fileno())
    pending.replace(output)
    if os.name != 'nt':
        fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish_configuration(root, public, state):
    """Only initial installation and locked restore replay publish configuration."""
    public.mkdir(parents=True, exist_ok=True)
    password = state['password']
    common = {'SUPABASE_URL': 'http://gateway:8000', 'SUPABASE_ANON_KEY': state['anon'],
              'SUPABASE_SERVICE_ROLE_KEY': state['service'], 'SUPABASE_JWT_SECRET': state['jwt'],
              'KALMEX_VAULT_KEY': state['vault'], 'ADMIN_TOKEN': state['admin'],
              'KALMEX_SELF_HOST': '1', 'KALMEX_SELF_HOSTED_LOCAL_MODELS': '1',
              # The backend refuses to start without a name for the admin-token operator (security_rules.py).
              'KALMEX_OPERATOR_ID': 'installation-owner',
              'KALMEX_DATABASE_URL': database_url('postgres', password)}
    groups = {
        'backend': common,
        'db': {'POSTGRES_PASSWORD': password, 'JWT_SECRET': state['jwt']},
        'auth': {'GOTRUE_DB_DATABASE_URL': database_url('supabase_auth_admin', password),
                 'GOTRUE_JWT_SECRET': state['jwt']},
        'rest': {'PGRST_DB_URI': database_url('authenticator', password), 'PGRST_JWT_SECRET': state['jwt']},
        'storage': {'DATABASE_URL': database_url('supabase_storage_admin', password),
                    'PGRST_JWT_SECRET': state['jwt'], 'ANON_KEY': state['anon'], 'SERVICE_KEY': state['service']},
    }
    for name, values in groups.items():
        output = root / (name + '.env')
        write_config(output, ''.join(f"export {key}={shlex.quote(value)}\n" for key, value in values.items()))
    write_config(public / 'runtime-config.js', 'window.KALMEX_SELF_HOST = ' + json.dumps({'anonKey': state['anon']}) + ';\n',
                 mode=0o644)
