# POCKET GARAGE: iOS-only, not part of upstream Save Garage
# Pocket Garage - an unofficial, modified iOS version of Save Garage (https://github.com/NotHGM/save-garage).
# GNU GPL v3; see LICENSE and NOTICE.
#
# The device-code sign-in, the ECDSA P-256 proof-of-possession signing and the Device / User / XSTS token requests are
# adapted from xbox-cloud-save-downloader (https://github.com/ardax12/xbox-cloud-save-downloader), whose licence is:
#
#   MIT License
#
#   Copyright (c) 2026 Arda Günaydın
#
#   Permission is hereby granted, free of charge, to any person obtaining a copy
#   of this software and associated documentation files (the "Software"), to deal
#   in the Software without restriction, including without limitation the rights
#   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
#   copies of the Software, and to permit persons to whom the Software is
#   furnished to do so, subject to the following conditions:
#
#   The above copyright notice and this permission notice shall be included in all
#   copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
#   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
#   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
#   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
#   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
#   SOFTWARE.
"""Xbox Live sign-in for Pocket Garage on iOS, in place of the Windows-only Xbox app broker (native_bridge.py).

start() returns an IOSBroker with the same interface as native_bridge.NativeBroker (state, target, stream, dropped,
exchange, drop, restart, close, loss_note), so transport.py, storage.py, discovery.py and controller.py are unchanged.
ios/PocketGarage/py/ios_patches.py points Controller.broker_for here on iOS.

How it signs in (the person's own Microsoft account, on Microsoft's own page; no password ever reaches this app):
1. Microsoft's OAuth 2.0 device-code flow (login.live.com): a short code is shown in a native sheet (never logged); the
   person opens microsoft.com/link in Safari and types it. The token endpoint is polled at Microsoft's interval until
   the code is used, cancelled (the sheet's Cancel, or the job's Cancel) or expires.
2. An ECDSA P-256 key made on this device signs (proof of possession) the Xbox Live Device token request, then the User
   token request (the Microsoft ticket, "t=") and the XSTS request (relying party http://xboxlive.com, bound to the
   Device token: Connected Storage refuses a user-only XSTS token).
3. Xbox Live's own profile service must accept the XSTS token for the same XUID (server_profile_verified).

Requests the broker sends for the engine (exchange) are the Windows broker's, and only those: GETs of this account's
Title Hub history and of GTA VI's own Title Hub entry, and requests under GTA VI's Connected Storage for this account.
Each gets "Authorization: XBL3.0 x=<uhs>;<xsts>" (and, with PG_XBOX_SIGN=1, a proof-of-possession Signature).

Secrets (the refresh token, the device key, the Device/User/XSTS tokens, the device code) live in this process's memory
and in the iOS Keychain only (pocketgarage_keychain_* in ios/PocketGarage/PythonHost.m). Off iOS (tests) an in-memory
store stands in; nothing is ever written to a file, the engine log, a state file or an error's text."""
import base64
import ctypes
import importlib
import json
import os
import re
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from . import errors
from .common import GTA6_TITLE_ID, ToolError, require_gta6, target_metadata
from .errors import CodedError

# Microsoft account (MSA) OAuth: the public client id the reference uses, which allows the device-code flow with the
# Xbox Live user-auth scope (ticket prefix "t="). Pocket Garage has no Azure app registration of its own.
CLIENT_ID = '0000000048183522'
SCOPE = 'service::user.auth.xboxlive.com::MBI_SSL'
MSA_CONNECT_URL = 'https://login.live.com/oauth20_connect.srf'
MSA_TOKEN_URL = 'https://login.live.com/oauth20_token.srf'
DEVICE_AUTH_URL = 'https://device.auth.xboxlive.com/device/authenticate'
USER_AUTH_URL = 'https://user.auth.xboxlive.com/user/authenticate'
XSTS_AUTH_URL = 'https://xsts.auth.xboxlive.com/xsts/authorize'
PROFILE_URL = 'https://profile.xboxlive.com/users/me/profile/settings?settings=Gamertag'
AUTH_RP = 'http://auth.xboxlive.com'
XBOXLIVE_RP = 'http://xboxlive.com'
# The device the Xbox app on Windows is, as in the reference (its XSTS token reads Connected Storage)
DEVICE_TYPE = 'Win32'
DEVICE_VERSION = '0.0.0'
DEFAULT_LINK = 'https://www.microsoft.com/link'
LINK_HOSTS = {'www.microsoft.com', 'microsoft.com', 'login.live.com', 'aka.ms'}

KEYCHAIN_KEY = 'xbox.session'
SESSION_VERSION = 1
TIMEOUT = 30                        # seconds per request, as the Windows broker's HttpClient
EARLY = 300                         # a token that runs out within this many seconds is renewed first
MAX_RESPONSE = 64 * 1024 * 1024     # as transport.MAX_RESPONSE
SIGN_BODY_MAX = 8192                # the signature policy signs at most this much of a body
HRESULT = 'iOS'                     # what stands in the Windows broker's HRESULT in "Native request failed" texts
ZERO_SCID = '00000000-0000-0000-0000-000000000000'
KEPT_HEADERS = ('etag', 'x-xbl-lock-ext', 'retry-after', 'x-err', 'x-ms-error-code', 'date', 'ms-cv', 'content-type')
DROPPED_HEADERS = {'authorization', 'signature', 'host', 'content-length', 'cookie'}

# Xbox Live's XErr numbers for an account that can't get an XSTS token, from the reference
XERR_CODES = {
    2148916233: ('xbox_no_profile', 'This Microsoft account has no Xbox profile yet'),
    2148916235: ('xbox_region_unavailable', 'Xbox Live is not available in this account\'s country or region'),
    2148916236: ('xbox_adult_verification', 'The account needs adult verification on xbox.com'),
    2148916237: ('xbox_adult_verification', 'The account needs adult verification on xbox.com'),
    2148916238: ('xbox_child_account', 'A child account needs an adult to allow it in Microsoft Family Safety'),
}


# Set when an Xbox Live service refused a request without a Signature (HTTP 403) and took it signed: every later service
# request of this app run is signed from the start. Memory only (never kept); forget() clears it.
_LEARNED = {'sign': False}


def _sign_service():
    """Proof-of-possession Signature on the engine's Title Hub and Connected Storage requests too. Off by default, as
    in the reference (a device-bound XSTS token reads Connected Storage without one); PG_XBOX_SIGN=1 turns it on, and so
    does a service that refused an unsigned request this run (IOSBroker._signed)."""
    return os.environ.get('PG_XBOX_SIGN') == '1' or _LEARNED['sign']


# ---------------------------------------------------------------- secrets: scrubbing, the Keychain, the code sheet --

_SECRET_RE = re.compile(r'https?://\S+|eyJ[A-Za-z0-9_.-]+|[A-Za-z0-9_+/=.-]{40,}')


def scrub(text, secrets=()):
    """Text safe for a log or an error: known secret values, addresses and long opaque strings taken out."""
    s = str(text or '')
    for value in secrets:
        if value and len(str(value)) >= 4:
            s = s.replace(str(value), '[redacted]')
    s = _SECRET_RE.sub('[redacted]', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s[:240]


def safe_word(value, limit=60):
    """An error code from a service (an OAuth error name, an XErr), only when it looks like one."""
    value = str(value or '')
    return value if re.fullmatch(r'[A-Za-z0-9_.-]{1,%d}' % limit, value) else ''


class MemoryStore:
    """Off iOS: secrets kept in this process's memory only, never in a file."""
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value
        return True

    def delete(self, key):
        self.values.pop(key, None)
        return True


class KeychainStore:
    """The iOS Keychain, through the C functions the app exports (ios/PocketGarage/PythonHost.m): service
    io.github.meehandaniel4.pocketgarage.xbox, this device only, readable after the first unlock."""
    def __init__(self, lib):
        self.lib = lib
        lib.pocketgarage_keychain_set.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.pocketgarage_keychain_set.restype = ctypes.c_int
        lib.pocketgarage_keychain_get.argtypes = [ctypes.c_char_p]
        lib.pocketgarage_keychain_get.restype = ctypes.c_void_p      # malloc'd; freed with pocketgarage_free
        lib.pocketgarage_keychain_delete.argtypes = [ctypes.c_char_p]
        lib.pocketgarage_keychain_delete.restype = ctypes.c_int
        lib.pocketgarage_free.argtypes = [ctypes.c_void_p]
        lib.pocketgarage_free.restype = None

    def get(self, key):
        ptr = self.lib.pocketgarage_keychain_get(key.encode())
        if not ptr:
            return None
        try:
            return ctypes.string_at(ptr).decode('utf-8')
        finally:
            self.lib.pocketgarage_free(ptr)

    def set(self, key, value):
        return self.lib.pocketgarage_keychain_set(key.encode(), value.encode('utf-8')) == 0

    def delete(self, key):
        return self.lib.pocketgarage_keychain_delete(key.encode()) == 0


def _app_lib():
    """The app's own exported C functions (ctypes.CDLL(None)), or None (not in the iOS app)."""
    try:
        lib = ctypes.CDLL(None)
        lib.pocketgarage_keychain_get       # noqa: B018  (raises AttributeError when the app doesn't export it)
        return lib
    except (OSError, AttributeError):
        return None


_STORE = None
_STORE_LOCK = threading.Lock()
# Where a sign-in the Keychain refused (an unsigned simulator build has no Keychain entitlement) lasts until the app
# closes, so the Confirm after Check Xbox account doesn't ask for a second code. Memory only, never a file.
_FALLBACK = MemoryStore()


def store():
    """The Keychain in the iOS app, else (tests, a forced run off iOS) memory. Chosen once per process."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            lib = _app_lib()
            _STORE = KeychainStore(lib) if lib is not None else MemoryStore()
        return _STORE


class NativePrompt:
    """The sign-in code sheet (ios/PocketGarage/DeviceCodeSheet.swift), through the app's exported C functions."""
    def __init__(self, lib):
        self.lib = lib
        lib.pocketgarage_show_device_code.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.pocketgarage_show_device_code.restype = None
        lib.pocketgarage_hide_device_code.argtypes = []
        lib.pocketgarage_hide_device_code.restype = None
        lib.pocketgarage_device_code_cancelled.argtypes = []
        lib.pocketgarage_device_code_cancelled.restype = ctypes.c_int

    def show(self, user_code, verify_url):
        self.lib.pocketgarage_show_device_code(user_code.encode(), verify_url.encode())

    def hide(self):
        self.lib.pocketgarage_hide_device_code()

    def cancelled(self):
        return bool(self.lib.pocketgarage_device_code_cancelled())


PROMPT = None           # tests put a stand-in here


def prompt():
    if PROMPT is not None:
        return PROMPT
    lib = _app_lib()
    if lib is not None and hasattr(lib, 'pocketgarage_show_device_code'):
        return NativePrompt(lib)
    return None


# ------------------------------------------------------------------------------------------------ ECDSA P-256 PoP --

def _crypto():
    """cryptography's ECDSA parts. cryptography is already a Save Garage dependency (requirements.txt; engine/xboxsave.py
    uses it; on iOS it comes from BeeWare's wheels). Loaded by name so this package keeps to the standard library in
    import statements, which upstream's tests/test_xbox_cloud.py checks for every module here."""
    try:
        ec = importlib.import_module('cryptography.hazmat.primitives.asymmetric.ec')
        hashes = importlib.import_module('cryptography.hazmat.primitives.hashes')
        serialization = importlib.import_module('cryptography.hazmat.primitives.serialization')
        utils = importlib.import_module('cryptography.hazmat.primitives.asymmetric.utils')
    except ImportError as e:
        raise CodedError('xbox_signin_unavailable', 'The cryptography module is missing (%s)' % type(e).__name__) from None
    return ec, hashes, serialization, utils


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def filetime(unix_seconds=None):
    """Windows FILETIME: 100 ns ticks since 1601-01-01 UTC."""
    return (int(time.time() if unix_seconds is None else unix_seconds) + 11644473600) * 10_000_000


class Signer:
    """An ECDSA P-256 key and Xbox Live's proof-of-possession Signature header (policy version 1)."""
    def __init__(self, pem=None):
        ec, hashes, serialization, utils = _crypto()
        self._ec, self._hashes, self._utils = ec, hashes, utils
        if pem:
            key = serialization.load_pem_private_key(pem.encode('ascii'), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != 'secp256r1':
                raise ToolError('The stored Xbox device key is not a P-256 key')
            self.key = key
        else:
            self.key = ec.generate_private_key(ec.SECP256R1())
        self.pem = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()).decode('ascii')

    @property
    def proof_key(self):
        n = self.key.public_key().public_numbers()
        return {'crv': 'P-256', 'alg': 'ES256', 'use': 'sig', 'kty': 'EC',
                'x': _b64url(n.x.to_bytes(32, 'big')), 'y': _b64url(n.y.to_bytes(32, 'big'))}

    @staticmethod
    def payload(method, url, body, authorization, timestamp):
        """The bytes the signature covers: version, time, method, path and query, authorization, body (capped)."""
        p = urllib.parse.urlsplit(url)
        path = (p.path or '/') + ('?' + p.query if p.query else '')
        return b''.join([struct.pack('>I', 1), b'\0', struct.pack('>Q', timestamp), b'\0', method.upper().encode('ascii'),
                         b'\0', path.encode('utf-8'), b'\0', authorization.encode('utf-8'), b'\0',
                         bytes(body or b'')[:SIGN_BODY_MAX], b'\0'])

    def sign(self, method, url, body=b'', authorization='', unix_seconds=None):
        ts = filetime(unix_seconds)
        der = self.key.sign(self.payload(method, url, body, authorization, ts), self._ec.ECDSA(self._hashes.SHA256()))
        r, s = self._utils.decode_dss_signature(der)
        return base64.b64encode(struct.pack('>IQ', 1, ts) + r.to_bytes(32, 'big') + s.to_bytes(32, 'big')).decode('ascii')


# ------------------------------------------------------------------------------------------------------------ HTTP --

class Reply:
    def __init__(self, status, headers, body):
        self.status = int(status)
        self.headers = {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
        self.body = bytes(body or b'')

    def json(self):
        try:
            value = json.loads(self.body)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_TLS = []


def _tls():
    """TLS with certificates and host names checked (SSL_CERT_FILE points at certifi's bundle in the app)."""
    if not _TLS:
        _TLS.append(ssl.create_default_context())
    return _TLS[0]


def http_send(method, url, headers, body, timeout=TIMEOUT):
    """One HTTPS request: TLS verified, no proxy, no cookies, no redirects. Any HTTP status is a Reply; no answer at all
    raises (OSError, http.client.HTTPException)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(),
                                         urllib.request.HTTPSHandler(context=_tls()))
    req = urllib.request.Request(url, data=body if body else None, headers=dict(headers or {}), method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            return Reply(r.status, r.headers.items(), r.read(MAX_RESPONSE + 1)[:MAX_RESPONSE])
    except urllib.error.HTTPError as e:
        with e:
            return Reply(e.code, e.headers.items() if e.headers else (), e.read(1024 * 1024))


def failure_words(exc):
    """(kind, words) for a request that got no answer: kind is errors' 'unreachable' | 'dropped' | 'timeout'; words
    name only the exception's type and error number, never its message (which may hold an address)."""
    kind = errors.socket_kind(exc)
    inner = getattr(exc, 'reason', None)
    inner = inner if isinstance(inner, BaseException) else exc
    number = getattr(inner, 'errno', None)
    words = type(inner).__name__ + (' %d' % number if isinstance(number, int) else '')
    return kind, words


def native_failure(stage, kind_name, message, socket_number=None):
    """A failure in the Windows broker's words ("Native request failed: <hresult> / <stage> / <type> / <message>"), which
    errors.native_kind and errors.classify read: GetNativeCredentials is a sign-in that couldn't be renewed, HttpSend a
    request that got no answer."""
    extra = ' [socket %d]' % socket_number if isinstance(socket_number, int) else ''
    return ToolError('Native request failed: %s / %s / %s / %s%s' % (HRESULT, stage, kind_name, message, extra))


def send_failure(exc):
    kind, _ = failure_words(exc)
    inner = getattr(exc, 'reason', None)
    inner = inner if isinstance(inner, BaseException) else exc
    number = getattr(inner, 'errno', None)
    if kind == 'timeout':
        return native_failure('HttpSend', 'TimeoutError', 'timed out', number if isinstance(number, int) else None)
    if kind == 'unreachable':
        return native_failure('HttpSend', type(inner).__name__, 'unable to connect', None)
    return native_failure('HttpSend', type(inner).__name__, 'connection closed', None)


# ----------------------------------------------------------------------------------------------- tokens and session --

def parse_time(raw):
    """An Xbox Live NotAfter (ISO 8601, up to 7 fraction digits) as Unix seconds; now when it can't be read."""
    s = str(raw or '').strip().replace('Z', '+00:00')
    s = re.sub(r'(\.\d{6})\d+', r'\1', s)
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return time.time()
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


def xbox_token(payload):
    """{'token', 'not_after', 'uhs', 'xuid', 'gamertag'} from an Xbox Live token answer."""
    claims = payload.get('DisplayClaims') if isinstance(payload.get('DisplayClaims'), dict) else {}
    xui = claims.get('xui') if isinstance(claims.get('xui'), list) and claims.get('xui') else [{}]
    xui = xui[0] if isinstance(xui[0], dict) else {}
    token = payload.get('Token')
    if not isinstance(token, str) or not token:
        raise CodedError('xbox_signin_failed', 'Xbox Live answered without a token')
    return {'token': token, 'not_after': parse_time(payload.get('NotAfter')), 'uhs': str(xui.get('uhs') or ''),
            'xuid': str(xui.get('xid') or ''), 'gamertag': str(xui.get('gtg') or xui.get('mgt') or '')}


class SigninNeeded(Exception):
    """No sign-in that can be renewed without the person (no refresh token, or Microsoft refused it)."""


class Auth:
    """The account's tokens, kept in memory and in the Keychain (store), renewed as they run out."""

    def __init__(self, *, http=http_send, keep=None, log=None, ui=None, cancel=None, clock=time.time, sleep=time.sleep):
        self.http, self.keep, self.log, self.ui, self.cancel = http, keep or store(), log, ui, cancel
        self.clock, self.sleep = clock, sleep
        self.lock = threading.RLock()
        self.data = self._load()
        self._signer = None
        self._device_code = self._user_code = ''

    # --- what's kept

    def _load(self):
        try:
            raw = self.keep.get(KEYCHAIN_KEY) or _FALLBACK.get(KEYCHAIN_KEY)
            data = json.loads(raw) if raw else {}
        except (ValueError, TypeError, OSError):
            data = {}
        if not isinstance(data, dict) or data.get('v') != SESSION_VERSION or data.get('client_id') != CLIENT_ID:
            data = {}
        return data

    def _save(self):
        self.data.update(v=SESSION_VERSION, client_id=CLIENT_ID)
        try:
            ok = self.keep.set(KEYCHAIN_KEY, json.dumps(self.data, separators=(',', ':')))
        except Exception:           # a Keychain the app couldn't reach: the sign-in still works for this run
            ok = False
        if ok:
            _FALLBACK.delete(KEYCHAIN_KEY)
        else:
            _FALLBACK.set(KEYCHAIN_KEY, json.dumps(self.data, separators=(',', ':')))
            self._note('the iOS Keychain did not take the Xbox sign-in; it lasts until Pocket Garage closes')

    def secrets(self):
        """Every secret value this sign-in holds, for scrub()."""
        out = [self._device_code, self._user_code, self.data.get('refresh_token'), self.data.get('device_key')]
        for name in ('msa', 'device', 'user', 'xsts'):
            item = self.data.get(name)
            if isinstance(item, dict):
                out.append(item.get('token'))
        return [s for s in out if isinstance(s, str) and s]

    def _note(self, text):
        if self.log:
            try:
                self.log('Xbox sign-in (iOS): ' + scrub(text, self.secrets()))
            except Exception:
                pass

    def _fresh(self, name, early=EARLY):
        item = self.data.get(name)
        return isinstance(item, dict) and bool(item.get('token')) and item.get('not_after', 0) - early > self.clock()

    def signer(self):
        if self._signer is None:
            pem = self.data.get('device_key')
            try:
                self._signer = Signer(pem) if pem else None
            except Exception:
                self._signer = None
            if self._signer is None:            # a new key: the old Device token was bound to the old one
                self._signer = Signer()
                self.data['device_key'] = self._signer.pem
                self.data.pop('device', None)
                self.data.pop('xsts', None)
        return self._signer

    # --- requests

    def _send(self, what, method, url, headers, body):
        try:
            return self.http(method, url, headers, body, TIMEOUT)
        except Exception as exc:
            if isinstance(exc, (ToolError, SigninNeeded)):
                raise
            kind, words = failure_words(exc)
            code = 'xbox_cloud_timeout' if kind == 'timeout' else 'xbox_network'
            raise CodedError(code, 'Sign-in request (%s) got no answer: %s, %s' % (what, kind, words)) from None

    def _form(self, what, url, fields):
        body = urllib.parse.urlencode(fields).encode()
        return self._send(what, 'POST', url, {'Content-Type': 'application/x-www-form-urlencoded',
                                              'Accept': 'application/json'}, body)

    def _xbox_post(self, what, url, body_obj):
        body = json.dumps(body_obj, separators=(',', ':')).encode()
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'x-xbl-contract-version': '1',
                   'Signature': self.signer().sign('POST', url, body)}
        r = self._send(what, 'POST', url, headers, body)
        if r.status != 200:
            raise self._xbox_error(what, r)
        return xbox_token(r.json())

    def _xbox_error(self, what, r):
        xerr = safe_word(r.json().get('XErr') or r.headers.get('x-err'), 20)
        try:
            number = int(xerr)
        except ValueError:
            number = None
        detail = 'Native broker initialization failed: %s HTTP %d%s' % (what, r.status, ' / x-err ' + xerr if xerr else '')
        if number in XERR_CODES:
            code, words = XERR_CODES[number]
            return CodedError(code, detail + ' / ' + words)
        if r.status == 429 or r.status >= 500:
            return CodedError('xbox_service_busy', detail)
        return CodedError('xbox_signin_failed', detail)

    # --- Microsoft account

    def _msa_store(self, payload):
        token = payload.get('access_token')
        if not isinstance(token, str) or not token:
            raise CodedError('xbox_signin_failed', 'Microsoft answered without an access token')
        try:
            expires = int(payload.get('expires_in', 3600))
        except (TypeError, ValueError):
            expires = 3600
        self.data['msa'] = {'token': token, 'not_after': self.clock() + max(60, expires)}
        if isinstance(payload.get('refresh_token'), str) and payload['refresh_token']:
            self.data['refresh_token'] = payload['refresh_token']
        self.data.pop('user', None)
        self.data.pop('xsts', None)

    def _refresh_msa(self):
        rt = self.data.get('refresh_token')
        if not rt:
            raise SigninNeeded()
        r = self._form('Microsoft refresh', MSA_TOKEN_URL, {'client_id': CLIENT_ID, 'grant_type': 'refresh_token',
                                                            'refresh_token': rt, 'scope': SCOPE})
        if r.status == 200:
            self._msa_store(r.json())
            self._note('renewed the Microsoft sign-in')
            return
        error = safe_word(r.json().get('error'))
        if r.status == 429 or r.status >= 500:
            raise CodedError('xbox_service_busy', 'Microsoft refresh: HTTP %d %s' % (r.status, error))
        # invalid_grant and the like: the sign-in was revoked or ran out; only the person can sign in again
        self.data.pop('refresh_token', None)
        self.data.pop('msa', None)
        self._save()
        self._note('Microsoft did not renew the sign-in (HTTP %d %s)' % (r.status, error))
        raise SigninNeeded()

    def _verify_url(self, raw):
        try:
            p = urllib.parse.urlsplit(str(raw or ''))
            if p.scheme == 'https' and (p.hostname or '').lower() in LINK_HOSTS and not p.username and p.port in (None, 443):
                return urllib.parse.urlunsplit(p)
        except ValueError:
            pass
        return DEFAULT_LINK

    def _cancelled(self):
        if self.cancel is not None and getattr(self.cancel, 'is_set', lambda: False)():
            return True
        try:
            return bool(self.ui and self.ui.cancelled())
        except Exception:
            return False

    def device_code_signin(self):
        """Microsoft's device-code flow: the code on the person's screen, the token endpoint polled at Microsoft's
        interval until it's used, cancelled or runs out. The code and the link are never logged."""
        if self.ui is None:
            raise CodedError('xbox_signin_unavailable', 'No screen to show the Microsoft sign-in code on')
        r = self._form('Microsoft device code', MSA_CONNECT_URL, {'client_id': CLIENT_ID, 'scope': SCOPE,
                                                                  'response_type': 'device_code'})
        p = r.json()
        if r.status != 200 or not isinstance(p.get('device_code'), str) or not isinstance(p.get('user_code'), str):
            error = safe_word(p.get('error'))
            code = 'xbox_service_busy' if r.status == 429 or r.status >= 500 else 'xbox_signin_failed'
            raise CodedError(code, 'Microsoft device code: HTTP %d %s' % (r.status, error))
        self._device_code, self._user_code = p['device_code'], p['user_code']
        try:
            expires = min(max(int(p.get('expires_in', 900)), 60), 1800)
            interval = min(max(int(p.get('interval', 5)), 1), 60)
        except (TypeError, ValueError):
            expires, interval = 900, 5
        link = self._verify_url(p.get('verification_uri'))
        self._note('showing a Microsoft sign-in code on screen (valid %d min)' % (expires // 60))
        self.ui.show(self._user_code, link)
        try:
            deadline = self.clock() + expires
            next_poll = self.clock() + interval
            offline = False
            while True:
                if self._cancelled():
                    raise CodedError('xbox_signin_cancelled', 'The Microsoft sign-in was cancelled on this device')
                now = self.clock()
                if now >= deadline:
                    raise CodedError('xbox_signin_code_expired', 'The Microsoft sign-in code ran out before it was used')
                if now < next_poll:
                    self.sleep(min(0.25, next_poll - now))
                    continue
                try:
                    r = self.http('POST', MSA_TOKEN_URL, {'Content-Type': 'application/x-www-form-urlencoded',
                                                          'Accept': 'application/json'},
                                  urllib.parse.urlencode({'client_id': CLIENT_ID, 'device_code': self._device_code,
                                                          'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'}).encode(),
                                  TIMEOUT)
                except Exception as exc:
                    # the person may be in Safari and iOS may hold this app's sockets: wait and ask again
                    if not offline:
                        self._note('waiting for the network (%s)' % failure_words(exc)[1])
                    offline = True
                    next_poll = self.clock() + interval
                    continue
                offline = False
                if r.status == 200:
                    self._msa_store(r.json())
                    self._note('signed in with Microsoft')
                    return
                error = safe_word(r.json().get('error'))
                if error == 'authorization_pending':
                    next_poll = self.clock() + interval
                elif error == 'slow_down':
                    interval = min(interval + 5, 60)
                    next_poll = self.clock() + interval
                elif error == 'expired_token':
                    raise CodedError('xbox_signin_code_expired', 'The Microsoft sign-in code ran out before it was used')
                elif error in ('access_denied', 'authorization_declined', 'declined', 'bad_verification_code'):
                    raise CodedError('xbox_signin_declined', 'Microsoft sign-in: %s' % error)
                else:
                    raise CodedError('xbox_signin_failed', 'Microsoft sign-in: HTTP %d %s' % (r.status, error))
        finally:
            self._device_code = self._user_code = ''
            try:
                self.ui.hide()
            except Exception:
                pass

    # --- Xbox Live

    def _device_token(self):
        if self._fresh('device'):
            return self.data['device']['token']
        signer = self.signer()
        if not self.data.get('device_id'):
            self.data['device_id'], self.data['serial'] = str(uuid.uuid4()), str(uuid.uuid4())
        body = {'RelyingParty': AUTH_RP, 'TokenType': 'JWT',
                'Properties': {'AuthMethod': 'ProofOfPossession', 'Id': '{%s}' % self.data['device_id'],
                               'DeviceType': DEVICE_TYPE, 'SerialNumber': '{%s}' % self.data['serial'],
                               'Version': DEVICE_VERSION, 'ProofKey': signer.proof_key}}
        self.data['device'] = self._xbox_post('Device', DEVICE_AUTH_URL, body)
        return self.data['device']['token']

    def _user_token(self, interactive, force):
        if self._fresh('user') and not force:
            return self.data['user']['token']
        for attempt in (1, 2):
            if not self._fresh('msa', 60) or (force and attempt == 1 and self.data.get('refresh_token')):
                try:
                    self._refresh_msa()
                except SigninNeeded:
                    if not interactive:
                        raise
                    self.device_code_signin()
            body = {'RelyingParty': AUTH_RP, 'TokenType': 'JWT',
                    'Properties': {'AuthMethod': 'RPS', 'SiteName': 'user.auth.xboxlive.com',
                                   'RpsTicket': 't=' + self.data['msa']['token']}}
            try:
                self.data['user'] = self._xbox_post('User', USER_AUTH_URL, body)
                return self.data['user']['token']
            except CodedError as e:
                if e.code != 'xbox_signin_failed' or attempt == 2:
                    raise
                self.data.pop('msa', None)          # a ticket Xbox Live wouldn't take: a new one, once
                force = False

    def ensure(self, *, interactive=False, force=False):
        """A fresh XSTS token for http://xboxlive.com, renewing what has run out (force: renew it whatever its age).
        interactive: the device-code sign-in may be shown; otherwise SigninNeeded."""
        with self.lock:
            if self._fresh('xsts') and not force:
                return self.data['xsts']
            try:
                device = self._device_token()
                user = self._user_token(interactive, force)
                body = {'RelyingParty': XBOXLIVE_RP, 'TokenType': 'JWT',
                        'Properties': {'SandboxId': 'RETAIL', 'UserTokens': [user], 'DeviceToken': device}}
                xsts = self._xbox_post('XSTS', XSTS_AUTH_URL, body)
            finally:
                self._save()
            if not xsts['uhs']:
                raise CodedError('xbox_signin_failed', 'Xbox Live gave an XSTS token without a user hash')
            self.data['xsts'] = xsts
            self._save()
            self._note('Xbox Live sign-in ready')
            return xsts

    def authorization(self):
        x = self.data['xsts']
        return 'XBL3.0 x=%s;%s' % (x['uhs'], x['token'])

    def forget(self):
        with self.lock:
            self.data = {}
            self._signer = None
            _FALLBACK.delete(KEYCHAIN_KEY)
            try:
                self.keep.delete(KEYCHAIN_KEY)
            except Exception:
                pass


# ---------------------------------------------------------------------------------------------------------- broker --

_OPEN = object()                    # IOSBroker.stream while signed in: Transport and NativeIdentity only test for None


def url_ok(url):
    """The Windows broker's Test-BrokerUrl: https on its default port, no user info, nothing that climbs or hides."""
    if not isinstance(url, str) or re.search(r'[\\#\s]', url):
        return False
    path = url.split('?', 1)[0]
    if re.search(r'(?i)\.\.|%2e|%2f|%5c|%00', path) or '//' in path[8:]:
        return False
    try:
        p = urllib.parse.urlsplit(url)
        port = p.port
    except ValueError:
        return False
    return p.scheme == 'https' and port in (None, 443) and not p.username and not p.password and bool(p.hostname)


class IOSBroker:
    """native_bridge.NativeBroker's interface, signed in with Microsoft's device-code flow on this iPhone."""

    def __init__(self, target=None, *, data_dir=None, log=None, cancel=None, auth=None):
        if target:
            self.target = require_gta6(target_metadata(target))
            if not self.target['xuid']:
                raise ToolError('Native broker requires a confirmed account XUID')
        else:   # sign-in: the profile and Title Hub only; no storage address is usable with this all-zero SCID
            self.target = {'xuid': '', 'scid': ZERO_SCID, 'pfn': ''}
        self.data_dir = data_dir            # nothing is written there: kept for the interface only
        self.log = log
        self.auth = auth or Auth(log=log, ui=prompt(), cancel=cancel)
        self.stream = None
        self.state = {}
        self.dropped = False
        self.restarts = 0
        self.pid = None
        self.used = None
        self.job = None
        self._open(interactive=True)

    # --- start

    def _open(self, interactive):
        try:
            self.auth.ensure(interactive=interactive)
        except SigninNeeded:
            raise CodedError('xbox_signed_out', 'Native broker initialization failed: the Microsoft sign-in ran out; '
                                                'check the Xbox account again to sign in') from None
        xuid, gamertag = self._profile()
        if (self.target['xuid'] and xuid != self.target['xuid']) or not re.fullmatch(r'\d{1,20}', xuid):
            raise CodedError('xbox_account_changed', 'Native broker account/profile mismatch')
        self.target['xuid'] = xuid
        self.state = {'ready': True, 'xuid': xuid, 'gamertag': gamertag, 'server_profile_verified': True,
                      'source': 'ios-device-code'}
        self.stream = _OPEN
        self.dropped = False
        self.used = time.monotonic()

    def _profile(self):
        """Xbox Live's profile service must accept the sign-in for the same XUID, as the Windows broker checks it: a
        refused answer (401, 403) is asked again with a renewed token, a busy one (429, 5xx) after a pause, within ~25 s."""
        started = time.monotonic()
        status, xerr = 0, ''
        for attempt in (1, 2, 3):
            if attempt > 1 and status in (401, 403):
                try:
                    self.auth.ensure(force=True)
                except SigninNeeded:
                    break
            r = self._signed('GET', PROFILE_URL, {'x-xbl-contract-version': '2', 'Accept': 'application/json'}, b'',
                             what='profile')
            status, xerr = r.status, safe_word(r.headers.get('x-err'), 20)
            if status == 200:
                p = r.json()
                users = p.get('profileUsers') if isinstance(p.get('profileUsers'), list) else []
                user = users[0] if users and isinstance(users[0], dict) else {}
                xuid = str(user.get('id') or '')
                xsts_xuid = self.auth.data.get('xsts', {}).get('xuid')
                if xsts_xuid and xuid != xsts_xuid:
                    raise CodedError('xbox_account_changed', 'Native profile identity mismatch')
                settings = user.get('settings') if isinstance(user.get('settings'), list) else []
                gamertag = next((str(s.get('value') or '') for s in settings
                                 if isinstance(s, dict) and s.get('id') == 'Gamertag'), '')
                return xuid, gamertag or self.auth.data.get('xsts', {}).get('gamertag', '')
            busy = status == 429 or status >= 500
            if not (busy or status in (401, 403)) or attempt == 3:
                break
            wait = 2 * attempt
            if busy:
                try:
                    wait = min(max(int(float(r.headers.get('retry-after'))), 1), 8)
                except (TypeError, ValueError):
                    pass
            if time.monotonic() - started + wait > 25:
                break
            self.auth.sleep(wait)
        code = 'xbox_service_busy' if status == 429 or status >= 500 else 'xbox_profile_check_failed'
        raise CodedError(code, 'Native broker initialization failed: Native server profile verification failed / HTTP %d%s'
                         % (status, ' / x-err ' + xerr if xerr else ''))

    def _signed(self, method, url, headers, body, *, what):
        """One request with this account's XSTS token, and a Signature when _sign_service() says so. A service that
        refuses an unsigned request (HTTP 403) gets it once more, signed with this device's key; when that one isn't
        refused, every later request of this app run is signed from the start (_LEARNED). Start-up requests raise
        CodedError on no answer; the engine's (exchange) the Windows broker's "Native request failed" text."""
        signed = _sign_service()
        r = self._send_signed(method, url, headers, body, signed, what)
        if r.status != 403 or signed:
            return r
        again = self._send_signed(method, url, headers, body, True, what)
        host = urllib.parse.urlsplit(url).hostname or ''
        if again.status != 403:
            _LEARNED['sign'] = True
            self._note('%s refused a request without a signature (HTTP 403) and took it signed (HTTP %d): signing '
                       'Xbox Live requests for the rest of this run' % (host, again.status))
        else:
            self._note('%s refused a request (HTTP 403), signed or not' % host)
        return again

    def _send_signed(self, method, url, headers, body, sign, what):
        auth = self.auth.authorization()
        sent = dict(headers)
        sent['Authorization'] = auth
        if sign:
            sent['Signature'] = self.auth.signer().sign(method, url, body, auth)
        try:
            return self.auth.http(method, url, sent, body, TIMEOUT)
        except (ToolError, SigninNeeded):
            raise
        except Exception as exc:
            if what == 'profile':
                kind, words = failure_words(exc)
                code = 'xbox_cloud_timeout' if kind == 'timeout' else 'xbox_network'
                raise CodedError(code, 'Native broker initialization failed: profile check got no answer: %s, %s'
                                 % (kind, words)) from None
            raise send_failure(exc) from None

    def _note(self, text):
        if self.log:
            try:
                self.log('Xbox sign-in (iOS): ' + scrub(text, self.auth.secrets()))
            except Exception:
                pass

    # --- the engine's requests

    def allowed(self, method, url):
        """The Windows broker's rule: this account's Title Hub history and GTA VI's own entry (GET), and GTA VI's
        Connected Storage for this account (DELETE only to give a lock back)."""
        if not url_ok(url):
            return False
        xuid, scid = self.target['xuid'], str(self.target['scid']).lower()
        if not re.fullmatch(r'\d{1,20}', str(xuid)):
            return False
        hub = 'https://titlehub.xboxlive.com/users/xuid(%s)/titles/' % xuid
        discovery = method == 'GET' and (url.startswith(hub + 'titlehistory/')
                                         or url.startswith(hub + 'titleid(%s)/' % GTA6_TITLE_ID))
        prefix = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s' % (xuid, scid)
        storage = scid != ZERO_SCID and (url == prefix or url.startswith(prefix + '/') or url.startswith(prefix + '?'))
        if not (discovery or storage) or method not in ('GET', 'POST', 'PUT', 'DELETE'):
            return False
        return method != 'DELETE' or url.startswith(prefix + '/lock?')

    def exchange(self, payload):
        if self.stream is None:
            raise ToolError('Native broker connection is closed')
        if payload.get('command') == 'close':
            return {'closed': True}
        if payload.get('command') != 'http':
            raise native_failure('Refused', 'ValueError', 'Unsupported broker command')
        method, url = str(payload.get('method') or '').upper(), payload.get('url')
        if not self.allowed(method, url):
            raise native_failure('Refused', 'PermissionError', 'Broker target outside confirmed account/title')
        try:
            body = base64.b64decode(payload.get('body_base64') or '', validate=True)
        except ValueError:
            raise native_failure('Refused', 'ValueError', 'Unreadable request body') from None
        headers = {str(k): str(v) for k, v in dict(payload.get('headers') or {}).items()
                   if str(k).lower() not in DROPPED_HEADERS}
        try:
            self.auth.ensure(force=payload.get('force_refresh') is True)
        except SigninNeeded:
            raise native_failure('GetNativeCredentials', 'SigninNeeded', 'the Microsoft sign-in ran out') from None
        except CodedError as e:
            if e.code in ('xbox_network', 'xbox_cloud_timeout'):
                # renewing the sign-in got no answer: a network failure, before the request itself was sent
                raise native_failure('HttpSend', 'RenewalFailed', 'unable to connect (renewing the sign-in)') from None
            raise native_failure('GetNativeCredentials', e.code, scrub(e.detail, self.auth.secrets())) from None
        r = self._signed(method, url, headers, body, what='request')
        self.used = time.monotonic()
        kept = {k: r.headers[k] for k in KEPT_HEADERS if k in r.headers}
        return {'status': r.status, 'headers': kept, 'body_base64': base64.b64encode(r.body).decode('ascii')}

    # --- the link's life (the same calls as the Windows broker; there is no process or pipe here)

    def drop(self):
        self.stream = None
        self.dropped = True

    def restart(self):
        if not self.dropped:
            self.drop()
        self.restarts += 1
        try:
            self._open(interactive=False)
        except BaseException:
            self.dropped = True
            raise

    def loss_note(self):
        return ''

    def close(self):
        """Ends this broker. The sign-in stays in the Keychain, so the next one doesn't ask again (forget() signs out)."""
        self.stream = None
        self.dropped = False


def start(target=None, *, data_dir=None, scripts_dir=None, log=None, cancel=None):
    """A ready IOSBroker: native_bridge.start's counterpart. Signs in on screen when no kept sign-in can be renewed."""
    return IOSBroker(target, data_dir=data_dir, log=log, cancel=cancel)


def forget():
    """Signs out on this device: the kept sign-in (tokens and device key) leaves the Keychain, and what this run learned
    about signing goes with the device key."""
    _LEARNED['sign'] = False
    Auth(log=None, ui=None).forget()


def platform_supported():
    return sys.platform == 'ios' or os.environ.get('PG_FORCE_IOS_XBOX') == '1'
