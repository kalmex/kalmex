"""Two-step sign-in checks for the local auth stand-in (db/smoke/stack.py), tests only.

The stand-in verifies what Supabase Auth verifies, with the same rules:

  TOTP       RFC 6238: a base32 secret, 30 second steps, 6 digits, one step of clock drift either way, and
             a code used once is not accepted again for the same factor
  WebAuthn   registration: the client data (type webauthn.create, the challenge, an allowed origin), the
             authenticator data (the relying party id's hash, user present), the credential id and its
             public key (COSE, ES256 or RS256; attestation "none" is asked for, so its statement is not
             checked); authentication: the client data (webauthn.get, challenge, origin), the authenticator
             data, the signature over authenticator data and the client data hash with the stored key, and
             a sign counter that only goes up
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time


# ------------------------------------------------------------------ TOTP

def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def totp_code(secret: str, at: float | None = None, step: int = 30, digits: int = 6) -> str:
    key = base64.b32decode(secret.upper() + '=' * (-len(secret) % 8))
    counter = int((time.time() if at is None else at) // step)
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = (struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(value).zfill(digits)


def totp_step(secret: str, code: str, at: float | None = None, drift: int = 1) -> int | None:
    """The time step the code belongs to (within the allowed drift), or None."""
    now = time.time() if at is None else at
    code = (code or '').strip()
    if not code.isdigit() or len(code) != 6:
        return None
    for d in range(-drift, drift + 1):
        t = now + d * 30
        if hmac.compare_digest(totp_code(secret, t), code):
            return int(t // 30)
    return None


# ------------------------------------------------------------------ base64url and CBOR

def b64u_decode(s: str) -> bytes:
    s = str(s or '')
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip('=')


def cbor_decode(data: bytes, i: int = 0):
    """(value, next offset) of the CBOR item at offset i: what WebAuthn uses (ints, bytes, text, arrays,
    maps, tags, true, false, null)."""
    head = data[i]
    major, info = head >> 5, head & 0x1F
    i += 1
    if info < 24:
        arg = info
    elif info in (24, 25, 26, 27):
        n = 1 << (info - 24)
        arg = int.from_bytes(data[i:i + n], 'big')
        i += n
    else:
        raise ValueError('indefinite lengths are not used by WebAuthn')
    if major == 0:
        return arg, i
    if major == 1:
        return -1 - arg, i
    if major == 2:
        return bytes(data[i:i + arg]), i + arg
    if major == 3:
        return data[i:i + arg].decode('utf-8'), i + arg
    if major == 4:
        out = []
        for _ in range(arg):
            v, i = cbor_decode(data, i)
            out.append(v)
        return out, i
    if major == 5:
        out = {}
        for _ in range(arg):
            k, i = cbor_decode(data, i)
            v, i = cbor_decode(data, i)
            out[k] = v
        return out, i
    if major == 6:
        return cbor_decode(data, i)
    if major == 7:
        return {20: False, 21: True, 22: None, 23: None}.get(info), i
    raise ValueError('unknown CBOR item')


def cbor_encode(v) -> bytes:
    """The other way (the tests' software authenticator builds its answers with it)."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, 'big')
        raise ValueError('too big')
    if v is False:
        return b'\xf4'
    if v is True:
        return b'\xf5'
    if v is None:
        return b'\xf6'
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, (bytes, bytearray)):
        return head(2, len(v)) + bytes(v)
    if isinstance(v, str):
        b = v.encode()
        return head(3, len(b)) + b
    if isinstance(v, (list, tuple)):
        return head(4, len(v)) + b''.join(cbor_encode(x) for x in v)
    if isinstance(v, dict):
        return head(5, len(v)) + b''.join(cbor_encode(k) + cbor_encode(x) for k, x in v.items())
    raise TypeError(type(v))


# ------------------------------------------------------------------ WebAuthn

class WebAuthnError(ValueError):
    pass


def parse_auth_data(auth: bytes) -> dict:
    if len(auth) < 37:
        raise WebAuthnError('authenticator data too short')
    out = {'rp_id_hash': auth[:32], 'flags': auth[32], 'sign_count': int.from_bytes(auth[33:37], 'big')}
    if out['flags'] & 0x40:          # attested credential data follows
        aaguid = auth[37:53]
        n = int.from_bytes(auth[53:55], 'big')
        cred_id = auth[55:55 + n]
        key, _ = cbor_decode(auth, 55 + n)
        out.update(aaguid=aaguid, credential_id=cred_id, cose_key=key)
    return out


def _public_key(cose: dict):
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    kty, alg = cose.get(1), cose.get(3)
    if kty == 2 and alg == -7 and cose.get(-1) == 1:
        x, y = cose[-2], cose[-3]
        return ec.EllipticCurvePublicNumbers(int.from_bytes(x, 'big'), int.from_bytes(y, 'big'),
                                             ec.SECP256R1()).public_key(), alg
    if kty == 3 and alg == -257:
        return rsa.RSAPublicNumbers(int.from_bytes(cose[-2], 'big'), int.from_bytes(cose[-1], 'big')).public_key(), alg
    raise WebAuthnError('unsupported public key (ES256 and RS256 only)')


def _client_data(response: dict, kind: str, challenge: str, origins: list[str]) -> bytes:
    raw = b64u_decode(response.get('clientDataJSON') or '')
    try:
        data = json.loads(raw)
    except ValueError:
        raise WebAuthnError('client data is not JSON') from None
    if data.get('type') != kind:
        raise WebAuthnError(f'client data type is not {kind}')
    if not hmac.compare_digest(str(data.get('challenge') or ''), challenge):
        raise WebAuthnError('the challenge does not match')
    if data.get('origin') not in origins:
        raise WebAuthnError(f'origin {data.get("origin")!r} is not allowed')
    return raw


def verify_registration(credential: dict, challenge: str, rp_id: str, origins: list[str]) -> dict:
    """-> {'id', 'public_key', 'alg', 'sign_count', 'aaguid'} to store with the factor."""
    response = credential.get('response') or {}
    _client_data(response, 'webauthn.create', challenge, origins)
    att, _ = cbor_decode(b64u_decode(response.get('attestationObject') or ''))
    auth = parse_auth_data(att.get('authData') or b'')
    if auth['rp_id_hash'] != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError('the relying party id does not match')
    if not auth['flags'] & 0x01:
        raise WebAuthnError('the user was not present')
    if 'credential_id' not in auth:
        raise WebAuthnError('no credential in the registration')
    _, alg = _public_key(auth['cose_key'])
    if b64u(auth['credential_id']) != str(credential.get('rawId') or credential.get('id') or ''):
        raise WebAuthnError('the credential id does not match')
    return {'id': b64u(auth['credential_id']), 'public_key': b64u(cbor_encode(auth['cose_key'])), 'alg': alg,
            'sign_count': auth['sign_count'], 'aaguid': auth['aaguid'].hex()}


def verify_assertion(credential: dict, stored: dict, challenge: str, rp_id: str, origins: list[str]) -> int:
    """-> the new sign counter. Raises WebAuthnError on any mismatch."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    if str(credential.get('rawId') or credential.get('id') or '') != stored.get('id'):
        raise WebAuthnError('unknown credential')
    response = credential.get('response') or {}
    client = _client_data(response, 'webauthn.get', challenge, origins)
    auth_raw = b64u_decode(response.get('authenticatorData') or '')
    auth = parse_auth_data(auth_raw)
    if auth['rp_id_hash'] != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError('the relying party id does not match')
    if not auth['flags'] & 0x01:
        raise WebAuthnError('the user was not present')
    cose, _ = cbor_decode(b64u_decode(stored['public_key']))
    key, alg = _public_key(cose)
    signed = auth_raw + hashlib.sha256(client).digest()
    signature = b64u_decode(response.get('signature') or '')
    try:
        if alg == -7:
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        else:
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise WebAuthnError('the signature does not verify') from None
    old = int(stored.get('sign_count') or 0)
    if auth['sign_count'] and old and auth['sign_count'] <= old:
        raise WebAuthnError('the sign counter went back (a copied credential?)')
    return auth['sign_count']


def creation_options(challenge: str, rp_id: str, user_id: str, email: str, exclude: list[str]) -> dict:
    """PublicKeyCredentialCreationOptions as JSON, the shape Supabase Auth sends."""
    import uuid
    return {'challenge': challenge, 'rp': {'id': rp_id, 'name': 'Kalmex'},
            'user': {'id': b64u(uuid.UUID(user_id).bytes), 'name': email, 'displayName': email},
            'pubKeyCredParams': [{'type': 'public-key', 'alg': -7}, {'type': 'public-key', 'alg': -257}],
            'timeout': 60000, 'attestation': 'none',
            'authenticatorSelection': {'residentKey': 'discouraged', 'userVerification': 'preferred'},
            'excludeCredentials': [{'type': 'public-key', 'id': x} for x in exclude]}


def request_options(challenge: str, rp_id: str, credential_id: str) -> dict:
    return {'challenge': challenge, 'rpId': rp_id, 'timeout': 60000, 'userVerification': 'preferred',
            'allowCredentials': [{'type': 'public-key', 'id': credential_id}]}
