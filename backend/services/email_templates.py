"""Shared transactional layout and English copy. Supabase HTML is generated from here."""
import os
import re
from html import escape
from urllib.parse import urlsplit

COPY = {
    "confirm-signup": dict(label="ONE LAST STEP", title="Confirm your email", reason="You used this address to sign up for Kalmex.", action="Confirm my address", detail="Confirm it to open your workspace."),
    "reset-password": dict(label="PASSWORD", title="Choose a new password", reason="A password reset was requested for your account.", action="Choose a new password", detail="Your current password stays the same until you choose a new one.\n\nThe link works once, for {lifetime}."),
    "magic-link": dict(label="SIGN IN", title="Sign in to Kalmex", reason="You asked for a link to sign in to Kalmex.", action="Sign in", detail="This link works once, for {lifetime}."),
    "invite": dict(label="INVITATION", title="You are invited to Kalmex", reason="You have been invited to create a Kalmex account.", action="Accept the invite", detail="Accept your invitation to get started."),
    "sign-in-alert": dict(label="SECURITY", title="New sign-in to your Kalmex account", reason="Your Kalmex account was signed in to from {what}.", action="This was not me", detail="Device: {label}\nPlace: {place}\nWhen: {when}\n\nIf this was not you, open the link below. It signs out every device of your account at once, puts your email address back if it was changed since, removes any two-step sign-in added since, and sends you an email to choose a new password.\n\nThe link works once, for 7 days.", safety="If this was you, there is nothing to do.", unknown_device="unknown", unknown_place="Unknown (the network address gives no country)", not_browser="An app or script, not a web browser", devices={"new_device": "a device that has not signed in to your account before", "no_app": "somewhere that is not the Kalmex app", "recovery_code": "a device that used one of your recovery codes"}, default_device="a new device"),
    "account": dict(label="YOUR ACCOUNT", action="Open Kalmex"),
    "shared": dict(safety="You did not ask for this? Then you can ignore this email.", account="This mail is about the Kalmex account {address}.", phishing="Kalmex never asks for your password or a code by e-mail.", fallback="Button not working?", fallback_link="Open the page here", code_lead="Or type this code on the Kalmex page:", brand="Kalmex", rights="Kalmex\u2122 \u00a9 2026 Reznikov Engineering. All rights reserved."),
}
AUTH_LINKS = {
    "confirm-signup": "/confirm?token_hash={{ .TokenHash }}&type=signup",
    "reset-password": "/reset/new?token_hash={{ .TokenHash }}&type=recovery",
    "magic-link": "/confirm?token_hash={{ .TokenHash }}&type=email",
    "invite": "/confirm?token_hash={{ .TokenHash }}&type=invite",
}

CID_HEAD, CID_BUTTON = "cid:kalmex-head", "cid:kalmex-button"      # the two pictures of an embedded mail

# The look of the sign-in pages: the ring with its light beams and waves (kalmex-head.png, transparent), the gold button
# with its glow (kalmex-button.png behind a live button) and the cyan to gold edge. Every gradient and picture has a solid
# colour from packages/kalmex-ui/src/tokens.css under it, because some mail programs show neither. No CSS variables in mail.
LAYOUT = '''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only"><title>{title}</title>
<style>
/* Gmail only (it turns the doctype into <u> before the body wrapper). Undoes a white-to-black text flip if Gmail ignores the
   light-only meta: screen and difference with black change nothing when no colour was flipped. */
u + .body .gm-s{{background:#000;mix-blend-mode:screen;}}
u + .body .gm-d{{background:#000;mix-blend-mode:difference;}}
</style></head>
<body class="body" bgcolor="#050b14" text="#ffffff" link="#1fd4ff" style="margin:0;padding:0;background-color:#050b14;background-image:linear-gradient(#050b14,#050b14);font-family:'Sora','Segoe UI',Helvetica,Arial,sans-serif;">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;opacity:0;">{preheader}{preheader_pad}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#050b14" style="background-color:#050b14;background-image:linear-gradient(#050b14,#050b14);"><tr><td align="center" style="padding:16px 10px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;">
<tr><td bgcolor="#1b6d92" style="padding:2px;border-radius:20px;background-color:#1b6d92;background-image:linear-gradient(135deg,#7fe6ff 0%,#1fd4ff 18%,#12405e 46%,#5b4526 62%,#ffb447 86%,#ffe7b8 100%);">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td align="center" bgcolor="#07111f" style="border-radius:18px;background-color:#07111f;background-image:radial-gradient(90% 46% at 50% 20%,#12395a 0%,rgba(10,32,54,.75) 45%,rgba(7,17,31,0) 100%),linear-gradient(180deg,#0a1c31 0%,#07111f 52%,#04090f 100%);padding:14px 0 30px;">
{header}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td align="center" style="padding:10px 32px 0;">
<p style="margin:0 0 12px;color:#1fd4ff;font-family:'Michroma','Segoe UI',Arial,sans-serif;font-size:11px;line-height:16px;letter-spacing:3px;">{label}</p>
<div class="gm-s"><div class="gm-d">
<h1 style="margin:0 0 14px;color:#ffffff;overflow-wrap:anywhere;font-size:30px;line-height:38px;font-weight:400;">{title}</h1>
</div></div>
{body}
{button}
{other}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td style="padding:30px 0 18px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td height="1" bgcolor="#17324a" style="height:1px;font-size:0;line-height:0;background-color:#17324a;background-image:linear-gradient(90deg,rgba(31,212,255,0),#1fd4ff 30%,#ffb447 70%,rgba(255,180,71,0));">&nbsp;</td></tr></table></td></tr></table>
<div class="gm-s"><div class="gm-d">
<p style="margin:0 0 10px;color:#ffffff;font-size:13px;line-height:20px;">{safety}</p>
<p style="margin:0 0 10px;color:#ffffff;font-size:13px;line-height:20px;overflow-wrap:anywhere;">{account}</p>
<p style="margin:0 0 10px;color:#ffffff;font-size:13px;line-height:20px;">{phishing}</p>
<p style="margin:0;color:#ffffff;font-size:12px;line-height:19px;">{rights}</p>
</div></div>
</td></tr></table></td></tr></table></td></tr></table></td></tr></table></body></html>
'''
IMAGE = '<img src="{logo}" width="100%" alt="{brand}" style="display:block;width:100%;max-width:600px;height:auto;border:0;color:#ffffff;">'
# A mail whose sender cannot attach pictures (the Auth server's notices have no site address either): the brand in text,
# so nothing is fetched and nothing is missing.
WORDMARK = '<div class="gm-s"><div class="gm-d"><p style="margin:18px 0 6px;color:#ffffff;font-family:\'Michroma\',\'Segoe UI\',Arial,sans-serif;font-size:22px;line-height:30px;letter-spacing:8px;"><font color="#ffffff">{brand_caps}</font></p></div></div>'
BUTTON = '''<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center"><tr><td align="center" valign="middle" height="104" style="width:340px;height:104px;background-image:url({glow});background-repeat:no-repeat;background-position:center;background-size:340px 104px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center"><tr><td bgcolor="#ffb447" style="padding:2px;border-radius:12px;background-color:#ffb447;background-image:linear-gradient(180deg,#f6d08a 0%,#ecc67c 30%,#d2a052 100%);">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr><td align="center" width="240" height="48" bgcolor="#120c03" style="width:240px;height:48px;border-radius:10px;background-color:#120c03;background-image:linear-gradient(180deg,#241906 0%,#120c03 100%);">
<div class="gm-s"><div class="gm-d"><a href="{link}" style="display:block;line-height:48px;color:#ffffff;font-size:17px;font-weight:700;text-decoration:none;"><font color="#ffffff">{action}</font></a></div></div>
</td></tr></table></td></tr></table>
</td></tr></table>'''
# What helps when the button does not work: a short code where the page asks for one, else a short link. Never the raw
# address: it carries the key and is two lines long.
CODE = '''<p style="margin:14px 0 12px;color:#1fd4ff;font-size:14px;line-height:21px;">{code_lead}</p>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center"><tr>{cells}</tr></table>'''
SHORT_LINK = '''<p style="margin:10px 0 0;color:#1fd4ff;font-size:14px;line-height:21px;">{fallback} <a href="{link}" style="color:#1fd4ff;text-decoration:underline;">{fallback_link}</a></p>'''
# Disable only if the hosted template engine rejects slice at parse time.
SIX_BOXES = True
TOKEN = "{{ .Token }}"
SINGLE = '''<td align="center" bgcolor="#0b2036" style="padding:11px 16px 11px 26px;background-color:#0b2036;background-image:linear-gradient(180deg,#0f2c48,#081728);border:1px solid #1d6f93;border-radius:10px;color:#ffffff;font-size:27px;line-height:34px;font-weight:600;letter-spacing:10px;overflow-wrap:anywhere;"><div class="gm-s"><div class="gm-d">{code}</div></div></td>'''
DIGIT = '''<td width="40" height="48" align="center" bgcolor="#0b2036" style="width:40px;height:48px;background-color:#0b2036;background-image:linear-gradient(180deg,#0f2c48,#081728);border:1px solid #1d6f93;border-radius:8px;color:#ffffff;font-size:22px;font-weight:600;"><div class="gm-s"><div class="gm-d">{digit}</div></div></td>'''
GAP = '<td width="{width}" style="font-size:0;line-height:0;">&nbsp;</td>'


def _code_cells(code):
    single = SINGLE.format(code=escape(code))
    if not SIX_BOXES:
        return single
    if code == TOKEN:
        # Go string slices use byte offsets. Supabase sends ASCII digits.
        digits = ["{{ slice .Token %d %d }}" % (i, i + 1) for i in range(6)]
    elif len(code) == 6 and code.isascii() and code.isdigit():
        digits = code
    else:
        return single
    cells = "".join((GAP.format(width=14 if i == 3 else 6) if i else "") + DIGIT.format(digit=digit)
                    for i, digit in enumerate(digits))
    if code == TOKEN:
        # A short token would abort execution if sliced before the length check.
        return "{{ if eq (len .Token) 6 }}" + cells + "{{ else }}" + single + "{{ end }}"
    return cells


GOTRUE_OTP_DEFAULT = 86400      # GoTrue's own default for GOTRUE_MAILER_OTP_EXP (seconds) when the setting is absent


def token_lifetime_seconds(compose_path=None):
    """How long a mailed link or code of the Auth server lives: GOTRUE_MAILER_OTP_EXP of the auth service in compose.yaml,
    read when the templates are generated (the one place the lifetime is set), else GoTrue's own default."""
    import json
    from pathlib import Path
    path = Path(compose_path) if compose_path else Path(__file__).resolve().parents[2] / "compose.yaml"
    try:
        env = json.loads(path.read_text(encoding="utf-8"))["services"]["auth"]["environment"]
        return int(env.get("GOTRUE_MAILER_OTP_EXP", GOTRUE_OTP_DEFAULT))
    except (OSError, ValueError, KeyError, TypeError):
        return GOTRUE_OTP_DEFAULT


def lifetime_phrase(seconds):
    """'24 hours', '1 hour', '30 minutes': whole hours when it is a whole number of hours, else minutes (rounded up)."""
    seconds = max(60, int(seconds))
    if seconds % 3600 == 0:
        n, unit = seconds // 3600, "hour"
    else:
        n, unit = -(-seconds // 60), "minute"
    return f"{n} {unit}{'' if n == 1 else 's'}"


def logo_address(base_url, override=None):
    url = (os.getenv("KALMEX_EMAIL_LOGO_URL", "") if override is None else override).strip()
    if not url:
        return base_url.rstrip("/") + "/email/kalmex-head.png"
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or any(c in url for c in '{}<> "')):
        raise ValueError("KALMEX_EMAIL_LOGO_URL must be a public HTTPS image URL")
    return url


def _paragraph(html, align):
    return ('<div class="gm-s"><div class="gm-d"><p style="margin:0 0 16px;color:#ffffff;font-size:16px;line-height:25px;text-align:'
            + align + ';overflow-wrap:anywhere;word-wrap:break-word;">' + html + '</p></div></div>\n')


_FIELD = re.compile(r"^([^:\n]{1,60}): (.+)$")
_NOTE = re.compile(r"^~ (.+)$")      # a line "~ text" is small print under the field above it (the raw client string)


def _body_blocks(reason, detail, align):
    """The reason, then the detail: a first block made only of "Label: value" lines becomes a card with cyan field
    labels; every other block is a paragraph. White text sits in the Gmail blend wrappers."""
    out = [_paragraph(escape(reason, quote=True).replace("\n", "<br>"), align)] if reason else []
    for i, chunk in enumerate(detail.split("\n\n") if detail else []):
        lines = chunk.split("\n")
        pairs = [_FIELD.match(line) or _NOTE.match(line) for line in lines]
        if i == 0 and all(pairs) and not _NOTE.match(lines[0]):
            rows = "".join(
                ('<p style="margin:-6px 0 10px;color:#1fd4ff;font-size:12px;line-height:17px;overflow-wrap:anywhere;word-break:break-all;">' + escape(m.group(1), quote=True) + '</p>')
                if _NOTE.match(line) else
                ('<p style="margin:0 0 2px;color:#1fd4ff;font-size:11px;line-height:16px;letter-spacing:2px;">' + escape(m.group(1).upper(), quote=True)
                 + '</p><div class="gm-s"><div class="gm-d"><p style="margin:0 0 10px;color:#ffffff;font-size:16px;line-height:24px;">'
                 + escape(m.group(2), quote=True) + '</p></div></div>')
                for line, m in zip(lines, pairs))
            out.append('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 16px;"><tr>'
                       '<td bgcolor="#0b2036" style="padding:14px 16px 4px;border:1px solid #1d6f93;border-radius:12px;background-color:#0b2036;'
                       'background-image:linear-gradient(180deg,#0f2c48,#081728);text-align:left;">' + rows + '</td></tr></table>\n')
        else:
            out.append(_paragraph(escape(chunk, quote=True).replace("\n", "<br>"), align))
    return "".join(out)


PAD = "&zwnj;&nbsp;" * 60      # keeps the mail program's list preview from running on into the mail's own text


def render(kind, link, base_url, *, address, logo=None, code="", embed=False, **values):
    """Return subject, plain text and HTML. Interpolate text before escaping it once.
    embed=True: the pictures are the CID parts the mailer attaches (services/mailer.py), so the mail fetches nothing."""
    copy = COPY[kind]
    values.setdefault("lifetime", lifetime_phrase(token_lifetime_seconds()))
    values["address"] = address            # the account the mail is about (for the Auth server's templates: its own placeholder)
    fields = {key: copy.get(key, COPY["shared"].get(key, "")).format(**values)
              for key in ("title", "reason", "detail", "action", "safety", "fallback", "fallback_link", "code_lead", "label", "brand", "rights", "account", "phishing")}
    if kind == "account":
        fields.update(title=values["title"], reason=values["text"], detail="")
    subject = copy["subject"].format(**values) if "subject" in copy else fields["title"]
    parts = [fields[k] for k in ("label", "title", "reason", "detail") if fields[k]]
    parts.append(f'{fields["action"]}:\n{link}')
    if code:
        parts.append(f'{fields["code_lead"]}\n{code}')
    text = "\n\n".join([*parts, fields["safety"], fields["account"], fields["phishing"], fields["rights"]]).replace("\n~ ", "\n  ")
    safe = {key: escape(value, quote=True).replace("\n", "<br>") for key, value in fields.items()}
    safe.update(preheader=safe["safety"], preheader_pad=PAD)
    long = len(fields["reason"] + fields["detail"]) > 160      # long text reads from the side, in paragraphs
    head = logo_address(base_url, logo)
    logo_src, glow_src = (CID_HEAD, CID_BUTTON) if embed else (head, head.rsplit("/", 1)[0] + "/kalmex-button.png")
    safe.update(link=escape(link, quote=True), logo=escape(logo_src, quote=True), glow=escape(glow_src, quote=True),
                body=_body_blocks(fields["reason"], fields["detail"], "left" if long else "center"),
                align="left" if long else "center")
    safe["header"] = IMAGE.format(**safe)
    safe["button"] = BUTTON.format(**safe)
    safe["other"] = CODE.format(cells=_code_cells(code), **safe) if code else SHORT_LINK.format(**safe)
    return subject, text, LAYOUT.format(**safe)


def supabase_templates(logo="", seconds=None):
    return {name + ".html": "<!-- Generated by tools/email_templates.py; edit services/email_templates.py. -->\n" + render(name, "{{ .SiteURL }}" + path, "{{ .SiteURL }}", address="{{ .Email }}", logo=logo, code=TOKEN if name == "confirm-signup" else "", lifetime=lifetime_phrase(seconds if seconds is not None else token_lifetime_seconds()))[2]
            for name, path in AUTH_LINKS.items()}


# Notices of a changed sign-in protection. GoTrue (Supabase Auth v2.181.0 and later) sends all but the changed address,
# which the backend sends itself because only it can offer the way back. Its data for these mails has
# only Email, OldEmail and FactorType (no SiteURL, no time, no person, no business), so they carry no picture, no button,
# no time and no word about who to ask: colours inline, text only. The backend's own copy of the removed notice (a removal
# GoTrue does not see) has all of that: the time on the business clock, the "This was not me" button, the role line.
NOTICE = "If this was not you, reset your password right away."
FACTOR_WORDS = {"totp": "an authenticator app", "phone": "text message codes", "webauthn": "a security key or passkey"}
UNKNOWN_FACTOR = "a two-step method"      # a value of the closed enum GoTrue may add later: never shown raw
FACTOR_PLACEHOLDER = "{{ .FactorWords }}"


def factor_words(types):
    """'totp' or 'totp,phone' (the database's list) in words: every kind through the code map, an unknown value as a generic method."""
    kinds = [t.strip().lower() for t in str(types or "").split(",") if t.strip()]
    words = list(dict.fromkeys(FACTOR_WORDS.get(k, UNKNOWN_FACTOR) for k in kinds)) or [FACTOR_WORDS["totp"]]
    return " and ".join(words)


def _go_factor_words():
    """The same map as a Go template expression, for the Auth server to evaluate on its own FactorType."""
    out = ""
    for n, (kind, words) in enumerate(FACTOR_WORDS.items()):
        out += ("{{ if" if n == 0 else "{{ else if") + ' eq .FactorType "%s" }}%s' % (kind, words)
    return out + "{{ else }}" + UNKNOWN_FACTOR + "{{ end }}"


NOTIFICATIONS = {
    "password-changed": dict(
        subject="Your Kalmex password was changed", title="Your password was changed",
        reason="The password of your Kalmex account {{ .Email }} was changed. This happened just before this message was sent.",
        detail=NOTICE),
    "email-changed": dict(
        subject="Your Kalmex e-mail address was changed", title="Your e-mail address was changed",
        reason="The e-mail address of your Kalmex account was changed from {{ .OldEmail }} to {{ .Email }}.",
        detail=NOTICE),
    "mfa-enrolled": dict(
        subject="Two-step verification was added to your Kalmex account", title="Two-step verification added",
        reason="Two-step verification with " + FACTOR_PLACEHOLDER + " was added to your Kalmex account {{ .Email }}. This happened just before this message was sent.",
        detail="If this was not you, reset your password and remove the method you do not know."),
    "mfa-unenrolled": dict(
        subject="Two-step verification was removed from your Kalmex account", title="Two-step verification removed",
        reason="Two-step verification with " + FACTOR_PLACEHOLDER + " was removed from your Kalmex account {{ .Email }}. This happened just before this message was sent.",
        detail="If this was not you, reset your password and turn two-step verification on again."),
}
# What the backend's copy of the removed notice says after the time, by who reads it (services/account_security.py decides).
REMOVED_OWNER = "If this was not you, press the button now. It signs out every device of your account, removes any two-step method added since, and sends you an e-mail to choose a new password."
CHANGED_UNDO = "If this was not you, press the button now. It puts this address back, signs out every device of your account, and sends you an e-mail here to choose a new password.\n\nThe button works once, for 7 days."
REMOVED_MEMBER = REMOVED_OWNER + "\n\nThen tell your business owner{owner}."
REMOVED_BY_NOT_ME = "This was done by the \u201cThis was not me\u201d link you used. Choose a new password with the e-mail that was sent to you."
REMOVED_PLAIN = "If this was not you, reset your password and turn two-step verification on again."


def _notice_html(copy, fill=None, embed=False, *, detail=None, when="", button_link=None, address=None):
    """A security notice through the ONE layout (LAYOUT): header, title, the notice's sentences, a button when it has one.
    fill: the values for the Go placeholders (None keeps them, for the Auth server to fill). embed: the header is the CID
    picture (mails the backend sends); else the brand in text (the Auth server's notices have no site address to fetch
    from). when: a WHEN card on the business clock. button_link: the "This was not me" button."""
    def put(text):
        for key, value in (fill or {}).items():
            text = text.replace("{{ ." + key + " }}", value)
        return text
    shared = COPY["shared"]
    alert = COPY["sign-in-alert"]
    body = put(copy["detail"] if detail is None else detail)
    if when:
        body = "When: " + when + "\n\n" + body
    fields = dict(title=copy["title"], reason=put(copy["reason"]), detail=body, label=alert["label"],
                  safety=alert["safety"], brand=shared["brand"], rights=shared["rights"], phishing=shared["phishing"],
                  account=shared["account"].format(address=address or "{{ .Email }}"), action=alert["action"],
                  fallback=shared["fallback"], fallback_link=shared["fallback_link"])
    safe = {key: escape(value, quote=True) for key, value in fields.items()}
    safe.update(logo=CID_HEAD, glow=CID_BUTTON, brand_caps=escape(shared["brand"].upper()), body=_body_blocks(fields["reason"], fields["detail"], "left"),
                preheader=safe["safety"], preheader_pad=PAD, link=escape(button_link or "", quote=True), button="", other="")
    if button_link:
        safe["button"] = BUTTON.format(**safe)
        safe["other"] = SHORT_LINK.format(**safe)
    safe["header"] = (IMAGE if embed else WORDMARK).format(**safe)
    html = LAYOUT.format(**safe)
    return html.replace(FACTOR_PLACEHOLDER, _go_factor_words()) if fill is None else html


def notification_subjects():
    return {name: copy["subject"] for name, copy in NOTIFICATIONS.items()}


def notification_templates():
    return {name + ".html": "<!-- Generated by tools/email_templates.py; edit services/email_templates.py. -->\n" + _notice_html(copy)
            for name, copy in NOTIFICATIONS.items() if name != "email-changed"}


def notification_message(name, **values):
    """The notices the backend sends: a changed address, and the changes GoTrue does not see (a removal done by a database function), with
    what only the backend knows: when (the business clock), not_me_link (the existing "This was not me" road), role
    ('owner' or another) and owner_name, or the_not_me_link_was_used. Returns subject, plain text and HTML (the header is an
    embedded picture); the Go placeholders are filled here from the one source above."""
    copy = NOTIFICATIONS[name]
    address = values.get("email", "")
    fill = {"Email": address, "OldEmail": values.get("old_email", ""), "FactorType": values.get("factor_type", ""),
            "FactorWords": factor_words(values.get("factor_type"))}
    when, link = values.get("when", ""), values.get("not_me_link")
    detail = CHANGED_UNDO if name == "email-changed" and link else None
    if name == "mfa-unenrolled":
        if link:
            owner = values.get("owner_name")
            detail = REMOVED_OWNER if values.get("role") in (None, "owner") else REMOVED_MEMBER.format(owner=", " + owner if owner else "")
        elif values.get("not_me_used"):
            detail = REMOVED_BY_NOT_ME
        else:
            detail = REMOVED_PLAIN
    html = _notice_html(copy, fill, embed=True, detail=detail, when=when, button_link=link, address=address)
    shared, alert = COPY["shared"], COPY["sign-in-alert"]
    reason, body = copy["reason"], copy["detail"] if detail is None else detail
    for key, value in fill.items():
        reason, body = reason.replace("{{ ." + key + " }}", value), body.replace("{{ ." + key + " }}", value)
    parts = [reason, ("When: " + when + "\n\n" if when else "") + body]
    if link:
        parts.append(alert["action"] + ":\n" + link)
    parts += [alert["safety"], shared["account"].format(address=address), shared["phishing"], shared["rights"]]
    return copy["subject"], "\n\n".join(parts), html
