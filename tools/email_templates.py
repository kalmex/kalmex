"""Write the mails the Auth server sends (deploy/self-host/mail, served by the gateway) from their one source,
backend/services/email_templates.py. Run it after a change there.

    python tools/email_templates.py            writes them
    python tools/email_templates.py --check    exits 1 when a file is not what the source gives
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from services.email_templates import FACTOR_PLACEHOLDER, FACTOR_WORDS, NOTIFICATIONS, TOKEN, UNKNOWN_FACTOR, _notice_html, lifetime_phrase, render, token_lifetime_seconds  # noqa: E402

HEAD = "<!-- Written by tools/email_templates.py from backend/services/email_templates.py; edit it there. -->\n"
FOLDER = ROOT / "deploy/self-host/mail"
AUTH_LINKS = {
    "confirm-signup": "/confirm?token_hash={{ .TokenHash }}&type=signup",
    "reset-password": "/reset/new?token_hash={{ .TokenHash }}&type=recovery",
    "magic-link": "/confirm?token_hash={{ .TokenHash }}&type=email",
}


def supabase_templates(logo="", seconds=None):
    return {name + ".html": HEAD + render(name, "{{ .SiteURL }}" + path, "{{ .SiteURL }}", address="{{ .Email }}", logo=logo, code=TOKEN if name == "confirm-signup" else "", lifetime=lifetime_phrase(seconds if seconds is not None else token_lifetime_seconds()))[2]
            for name, path in AUTH_LINKS.items()}


def _go_factor_words():
    """The same map as a Go template expression, for the Auth server to evaluate on its own FactorType."""
    out = ""
    for n, (kind, words) in enumerate(FACTOR_WORDS.items()):
        out += ("{{ if" if n == 0 else "{{ else if") + ' eq .FactorType "%s" }}%s' % (kind, words)
    return out + "{{ else }}" + UNKNOWN_FACTOR + "{{ end }}"


def notification_templates():
    return {name + ".html": HEAD + _notice_html(copy).replace(FACTOR_PLACEHOLDER, _go_factor_words())
            for name, copy in NOTIFICATIONS.items() if name != "email-changed"}


def main(argv) -> int:
    old = []
    for name, html in {**supabase_templates(), **notification_templates()}.items():
        if "--check" not in argv:
            (FOLDER / name).write_text(html, encoding="utf-8", newline="\n")
        elif not (FOLDER / name).is_file() or (FOLDER / name).read_text(encoding="utf-8") != html:
            old.append(name)
    print("The mails are current" if not old else "Write them again: " + ", ".join(old))
    return 1 if old else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
