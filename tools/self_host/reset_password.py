"""Give an account of this installation a new password. Runs in the backend container for `kalmex reset-password`.

In a terminal (`docker exec -it <container> kalmex-password`, the command the page shows: it works in every folder) it shows the
account and asks for the new password itself. Else it reads {"email", "password"} from standard input, so neither shows in a
process list or a shell history, and prints one line of the message catalog, which the command on the computer repeats. Whoever can
run this already controls the computer and its database; it exists for an owner who forgot the password where no mail goes out.
"""
import getpass
import hashlib
import json
import os
import sys

import httpx
import psycopg

from tools.self_host import restore_messages as messages


def reset(email, password, *, env=os.environ, http=httpx):
    email = email.strip().lower()
    with psycopg.connect(env['KALMEX_DATABASE_URL'], autocommit=True) as conn:
        row = conn.execute('select id::text from auth.users where lower(email) = %s', (email,)).fetchone()
        if row is None:
            return messages.PASSWORD_NO_ACCOUNT
        key = env['SUPABASE_SERVICE_ROLE_KEY']
        # the sign-in service sets it, so its own rules and its way of storing a password hold
        answer = http.put(f"{env['SUPABASE_URL'].rstrip('/')}/auth/v1/admin/users/{row[0]}", timeout=30,
                          headers={'apikey': key, 'Authorization': f'Bearer {key}'},
                          json={'password': password, 'ban_duration': 'none'})
        if answer.status_code in (400, 422):
            return messages.PASSWORD_REFUSED
        if answer.status_code != 200:
            return messages.PASSWORD_FAILED
        conn.execute('delete from auth.sessions where user_id = %s', (row[0],))
        conn.execute('delete from auth.one_time_tokens where user_id = %s', (row[0],))
        # the wrong tries that led here no longer pause the sign-in
        conn.execute('update kalmex_private.password_attempts set attempts = 0 where account_hash = %s',
                     (hashlib.sha256(email.encode()).hexdigest(),))
        return messages.PASSWORD_CHANGED


def accounts(*, env=os.environ) -> list:
    """The emails of this installation, oldest first. Shown only in a terminal of the computer that runs Kalmex."""
    with psycopg.connect(env['KALMEX_DATABASE_URL'], autocommit=True) as conn:
        return [row[0] for row in conn.execute(
            "select email from auth.users where coalesce(email, '') <> '' and deleted_at is null order by created_at")]


def which(emails, ask=input, say=print) -> str:
    """The account the password is for. One account needs no question; of several one is chosen by its number."""
    if len(emails) == 1:
        say(f'Account: {emails[0]}')
        return emails[0]
    for number, email in enumerate(emails, 1):
        say(f'{number}. {email}')
    while True:
        given = ask(f'Which account? Type its number (1 to {len(emails)}): ').strip()
        if given.isascii() and given.isdigit() and 1 <= int(given) <= len(emails):
            return emails[int(given) - 1]
        if given.lower() in {email.lower() for email in emails}:
            return given


def asked(emails, change, *, ask=input, hidden=getpass.getpass, say=print) -> bool:
    """The conversation in the terminal. A typing slip is told at once and asked again; nothing starts from the beginning."""
    if not emails:
        say('This Kalmex has no account yet. Create one on its page.')
        return False
    email = which(emails, ask, say)
    while True:
        password = hidden('New password (it does not show as you type): ')
        if not password:
            continue
        if password != hidden('The same password again: '):
            say(messages.PASSWORDS_DIFFER)
            continue
        line = change(email, password)
        say(line)
        if line != messages.PASSWORD_REFUSED:
            return line == messages.PASSWORD_CHANGED


if __name__ == '__main__':
    try:
        if sys.stdin.isatty():
            sys.exit(0 if asked(accounts(), reset) else 1)
    except (EOFError, KeyboardInterrupt):
        sys.exit(1)
    except Exception:  # noqa: BLE001 - its text can hold the connection address
        messages.emit(messages.PASSWORD_FAILED)
        sys.exit(1)
    try:
        given = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        messages.emit(reset(given['email'], given['password']))
    except Exception:      # its text can hold the connection address
        messages.emit(messages.PASSWORD_FAILED)
