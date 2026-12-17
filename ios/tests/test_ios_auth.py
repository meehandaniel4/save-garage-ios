# Pocket Garage - an unofficial, modified iOS version of Save Garage. GNU GPL v3; see LICENSE and NOTICE.
"""engine/xbox_cloud/ios_auth.py (Phase 3: Xbox sign-in on iOS) against a fake Microsoft and Xbox Live.

Fakes only: nothing here contacts Microsoft or Xbox, signs in, or uses anyone's account. Run from the repo root:
    python3 -m unittest ios/tests/test_ios_auth.py"""
import base64
import ctypes
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / 'engine', ROOT / 'ios' / 'PocketGarage' / 'py'):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from cryptography.hazmat.primitives import hashes                                     # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec                              # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature      # noqa: E402

from xbox_cloud import controller, discovery, errors, ios_auth, native_bridge         # noqa: E402
from xbox_cloud.common import GTA6_PFN, GTA6_SCID, GTA6_TITLE_ID, ToolError           # noqa: E402
from xbox_cloud.errors import CodedError                                               # noqa: E402
from xbox_cloud.native_bridge import NativeIdentity                                    # noqa: E402
from xbox_cloud.storage import Storage                                                 # noqa: E402
from xbox_cloud.transport import Transport                                             # noqa: E402

XUID = '2535400000000001'
UHS = 'UHS1234567'
GAMERTAG = 'PocketTester'
DEVICE_CODE = 'DEVICE-CODE-SECRET-0123456789abcdef'
USER_CODE = 'ABCD2345'
LINK = 'https://www.microsoft.com/link'


def iso(seconds_from_now):
    return time.strftime('%Y-%m-%dT%H:%M:%S.1234567Z', time.gmtime(time.time() + seconds_from_now))


def verify_signature(header, public_key, method, url, body, authorization=''):
    raw = base64.b64decode(header)
    version, ts = struct.unpack('>IQ', raw[:12])
    assert version == 1 and len(raw) == 12 + 64
    r, s = int.from_bytes(raw[12:44], 'big'), int.from_bytes(raw[44:76], 'big')
    payload = ios_auth.Signer.payload(method, url, body, authorization, ts)
    public_key.verify(encode_dss_signature(r, s), payload, ec.ECDSA(hashes.SHA256()))   # raises when it doesn't verify
    return ts


def jwk_key(jwk):
    pad = lambda v: base64.urlsafe_b64decode(v + '=' * (-len(v) % 4))     # noqa: E731
    return ec.EllipticCurvePublicNumbers(int.from_bytes(pad(jwk['x']), 'big'), int.from_bytes(pad(jwk['y']), 'big'),
                                         ec.SECP256R1()).public_key()


class FakeLive:
    """Microsoft's OAuth endpoints and Xbox Live, as far as the sign-in and Phase 4's reads use them."""

    def __init__(self, pending=2):
        self.calls = []
        self.pending = pending
        self.proof = None
        self.xsts_issued = 0
        self.access = None
        self.refresh_ok = True
        self.connect_status = 200
        self.token_error = None         # e.g. 'access_denied', 'expired_token', 'slow_down' (once)
        self.xsts_error = None          # (status, xerr)
        self.profile_status = []        # statuses to answer before 200
        self.storage_401 = 0
        self.offline = set()            # hosts that raise a network error
        self.signed_service = []

    def current_xsts(self):
        return 'XSTS-TOKEN-SECRET-%d-%s' % (self.xsts_issued, 'x' * 40)

    def __call__(self, method, url, headers, body, timeout):
        headers = {k.lower(): v for k, v in headers.items()}
        host = urlsplit(url).hostname
        self.calls.append((method, url, headers, body))
        if host in self.offline:
            raise ConnectionRefusedError(61, 'refused')
        if url == ios_auth.MSA_CONNECT_URL:
            q = parse_qs(body.decode())
            assert q['client_id'] == [ios_auth.CLIENT_ID] and q['response_type'] == ['device_code']
            if self.connect_status != 200:
                return ios_auth.Reply(self.connect_status, {}, b'{"error":"server_error"}')
            return self.json({'device_code': DEVICE_CODE, 'user_code': USER_CODE, 'verification_uri': LINK,
                              'expires_in': 900, 'interval': 5})
        if url == ios_auth.MSA_TOKEN_URL:
            q = parse_qs(body.decode())
            if q['grant_type'] == ['refresh_token']:
                if not self.refresh_ok:
                    return ios_auth.Reply(400, {}, b'{"error":"invalid_grant"}')
                assert q['refresh_token'] == ['MSA-REFRESH-SECRET-' + 'r' * 40]
                return self.issue_msa()
            assert q['device_code'] == [DEVICE_CODE]
            if self.token_error:
                err, self.token_error = self.token_error, (None if self.token_error == 'slow_down' else self.token_error)
                return ios_auth.Reply(400, {}, json.dumps({'error': err}).encode())
            if self.pending:
                self.pending -= 1
                return ios_auth.Reply(400, {}, b'{"error":"authorization_pending"}')
            return self.issue_msa()
        if url == ios_auth.DEVICE_AUTH_URL:
            obj = json.loads(body)
            self.proof = jwk_key(obj['Properties']['ProofKey'])
            verify_signature(headers['signature'], self.proof, 'POST', url, body)
            assert obj['Properties']['AuthMethod'] == 'ProofOfPossession' and obj['RelyingParty'] == ios_auth.AUTH_RP
            return self.json({'Token': 'DEVICE-TOKEN-SECRET-' + 'd' * 40, 'NotAfter': iso(14 * 86400),
                              'DisplayClaims': {'xdi': {'did': 'F0'}}})
        if url == ios_auth.USER_AUTH_URL:
            obj = json.loads(body)
            verify_signature(headers['signature'], self.proof, 'POST', url, body)
            if obj['Properties']['RpsTicket'] != 't=' + self.access:
                return ios_auth.Reply(400, {}, b'{}')
            return self.json({'Token': 'USER-TOKEN-SECRET-' + 'u' * 40, 'NotAfter': iso(14 * 86400),
                              'DisplayClaims': {'xui': [{'uhs': UHS}]}})
        if url == ios_auth.XSTS_AUTH_URL:
            obj = json.loads(body)
            verify_signature(headers['signature'], self.proof, 'POST', url, body)
            assert obj['RelyingParty'] == 'http://xboxlive.com'
            assert obj['Properties']['DeviceToken'].startswith('DEVICE-TOKEN-SECRET-')
            assert obj['Properties']['UserTokens'] == ['USER-TOKEN-SECRET-' + 'u' * 40]
            if self.xsts_error:
                status, xerr = self.xsts_error
                return ios_auth.Reply(status, {'x-err': str(xerr)}, json.dumps({'XErr': xerr, 'Message': ''}).encode())
            self.xsts_issued += 1
            return self.json({'Token': self.current_xsts(), 'NotAfter': iso(16 * 3600),
                              'DisplayClaims': {'xui': [{'uhs': UHS, 'xid': XUID, 'gtg': GAMERTAG}]}})
        # Xbox Live services: the XSTS token is required
        if headers.get('authorization') != 'XBL3.0 x=%s;%s' % (UHS, self.current_xsts()):
            return ios_auth.Reply(401, {}, b'')
        if 'signature' in headers:
            verify_signature(headers['signature'], self.proof, method, url, body, headers['authorization'])
            self.signed_service.append(url)
        if url == ios_auth.PROFILE_URL:
            if self.profile_status:
                return ios_auth.Reply(self.profile_status.pop(0), {'retry-after': '1'}, b'')
            return self.json({'profileUsers': [{'id': XUID, 'settings': [{'id': 'Gamertag', 'value': GAMERTAG}]}]})
        if host == 'titlehub.xboxlive.com':
            assert headers['x-xbl-contract-version'] == '2'
            if 'titlehistory' in url:
                return self.json({'titles': [{'titleId': '123', 'name': 'Other'},
                                             {'titleId': GTA6_TITLE_ID, 'name': 'Grand Theft Auto VI', 'pfn': GTA6_PFN,
                                              'serviceConfigId': GTA6_SCID, 'titleHistory': {'lastTimePlayed': iso(-60)}}]})
            return self.json({'titles': []})
        if host == 'titlestorage.xboxlive.com':
            if self.storage_401:
                self.storage_401 -= 1
                return ios_auth.Reply(401, {}, b'')
            assert headers['x-xbl-pfn'] == GTA6_PFN and headers['x-xbl-contract-version'] == '107'
            return self.json({'blobs': [{'fileName': 'SARC0001,savedGame', 'size': 10}]}, etag='"7"')
        raise AssertionError('unexpected request ' + url)

    def issue_msa(self):
        self.access = 'MSA-ACCESS-SECRET-%d-%s' % (len(self.calls), 'a' * 40)
        return self.json({'access_token': self.access, 'refresh_token': 'MSA-REFRESH-SECRET-' + 'r' * 40,
                          'expires_in': 3600, 'token_type': 'bearer'})

    @staticmethod
    def json(obj, etag=None):
        return ios_auth.Reply(200, {'Content-Type': 'application/json', **({'ETag': etag} if etag else {})},
                              json.dumps(obj).encode())

    def urls(self):
        return [c[1] for c in self.calls]


class FakeUI:
    def __init__(self, cancel_after=None):
        self.shown, self.hidden, self.polls, self.cancel_after = [], 0, 0, cancel_after

    def show(self, code, url):
        self.shown.append((code, url))

    def hide(self):
        self.hidden += 1

    def cancelled(self):
        self.polls += 1
        return self.cancel_after is not None and self.polls > self.cancel_after


class Clock:
    def __init__(self):
        self.t = time.time()
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        self.slept += seconds


SECRETS = ('SECRET', DEVICE_CODE, USER_CODE)


class Base(unittest.TestCase):
    def setUp(self):
        self.live = FakeLive()
        self.keep = ios_auth.MemoryStore()
        self.ui = FakeUI()
        self.clock = Clock()
        self.logs = []
        self.data = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.data, True)

    def auth(self, ui=None, cancel=None):
        return ios_auth.Auth(http=self.live, keep=self.keep, log=self.logs.append, ui=ui or self.ui, cancel=cancel,
                             clock=self.clock, sleep=self.clock.sleep)

    def broker(self, target=None, **kw):
        return ios_auth.IOSBroker(target, data_dir=self.data, log=self.logs.append, auth=self.auth(**kw))

    def assertNoSecrets(self, *texts):
        for text in texts:
            for secret in SECRETS + tuple(self.keep.values.values()):
                self.assertNotIn(secret, str(text))

    def assertNothingWritten(self):
        self.assertEqual(list(self.data.rglob('*')), [])


class SignerTest(unittest.TestCase):
    def test_signature_verifies_and_round_trips_through_pem(self):
        s = ios_auth.Signer()
        key = jwk_key(s.proof_key)
        self.assertEqual(s.proof_key['crv'], 'P-256')
        url = 'https://xsts.auth.xboxlive.com/xsts/authorize?x=1'
        header = s.sign('POST', url, b'{"a":1}', unix_seconds=1_700_000_000)
        self.assertEqual(verify_signature(header, key, 'POST', url, b'{"a":1}'), (1_700_000_000 + 11644473600) * 10 ** 7)
        again = ios_auth.Signer(s.pem)
        verify_signature(again.sign('GET', url, b'', 'XBL3.0 x=1;2'), key, 'GET', url, b'', 'XBL3.0 x=1;2')
        with self.assertRaises(Exception):
            verify_signature(header, key, 'POST', url, b'{"a":2}')

    def test_body_is_capped_in_the_payload(self):
        big = b'x' * 10000
        self.assertEqual(ios_auth.Signer.payload('PUT', 'https://h/p', big, '', 1),
                         ios_auth.Signer.payload('PUT', 'https://h/p', big[:8192], '', 1))


class SignInTest(Base):
    def test_device_code_flow_gives_a_verified_account(self):
        b = self.broker()
        self.assertEqual(self.ui.shown, [(USER_CODE, LINK)])
        self.assertEqual(self.ui.hidden, 1)
        self.assertEqual(b.state['xuid'], XUID)
        self.assertEqual(b.state['gamertag'], GAMERTAG)
        self.assertTrue(b.state['server_profile_verified'])
        self.assertEqual(b.target['xuid'], XUID)
        self.assertIsNotNone(b.stream)
        # Microsoft's interval was respected: two pending answers, then the token, 5 s apart
        polls = [u for u in self.live.urls() if u == ios_auth.MSA_TOKEN_URL]
        self.assertEqual(len(polls), 3)
        self.assertGreaterEqual(self.clock.slept, 15)
        # the order of the token requests
        order = [u for u in self.live.urls() if 'auth.xboxlive.com' in u]
        self.assertEqual(order, [ios_auth.DEVICE_AUTH_URL, ios_auth.USER_AUTH_URL, ios_auth.XSTS_AUTH_URL])
        # secrets only in the store, never in the log, the state or a file
        kept = json.loads(self.keep.values[ios_auth.KEYCHAIN_KEY])
        self.assertTrue(kept['refresh_token'].startswith('MSA-REFRESH-SECRET'))
        self.assertIn('BEGIN PRIVATE KEY', kept['device_key'])
        self.assertTrue(kept['xsts']['token'].startswith('XSTS-TOKEN-SECRET'))
        self.assertNoSecrets(self.logs, b.state, b.target)
        self.assertNothingWritten()

    def test_a_kept_sign_in_needs_no_code_and_no_token_requests(self):
        self.broker().close()
        n = len(self.live.calls)
        b = self.broker(ui=FakeUI())
        self.assertEqual(b.state['gamertag'], GAMERTAG)
        self.assertEqual([c[1] for c in self.live.calls[n:]], [ios_auth.PROFILE_URL])

    def test_an_old_xsts_token_is_renewed_from_the_refresh_token(self):
        self.broker().close()
        kept = json.loads(self.keep.values[ios_auth.KEYCHAIN_KEY])
        for name in ('msa', 'user', 'xsts'):
            kept[name]['not_after'] = self.clock() - 1
        self.keep.values[ios_auth.KEYCHAIN_KEY] = json.dumps(kept)
        ui = FakeUI()
        b = self.broker(ui=ui)
        self.assertEqual(ui.shown, [])
        self.assertEqual(b.state['xuid'], XUID)
        refresh = [c for c in self.live.calls if c[1] == ios_auth.MSA_TOKEN_URL and b'refresh_token' in c[3]]
        self.assertEqual(len(refresh), 1)
        self.assertEqual(sum(1 for u in self.live.urls() if u == ios_auth.DEVICE_AUTH_URL), 1)   # the device token was kept

    def test_a_revoked_refresh_token_asks_for_a_new_code(self):
        self.broker().close()
        kept = json.loads(self.keep.values[ios_auth.KEYCHAIN_KEY])
        for name in ('msa', 'user', 'xsts'):
            kept[name]['not_after'] = self.clock() - 1
        self.keep.values[ios_auth.KEYCHAIN_KEY] = json.dumps(kept)
        self.live.refresh_ok = False
        self.live.pending = 0
        ui = FakeUI()
        self.broker(ui=ui)
        self.assertEqual(ui.shown, [(USER_CODE, LINK)])

    def test_cancel_on_the_sheet_stops_the_wait(self):
        ui = FakeUI(cancel_after=3)
        self.live.pending = 1000
        with self.assertRaises(CodedError) as e:
            self.broker(ui=ui)
        self.assertEqual(e.exception.code, 'xbox_signin_cancelled')
        self.assertEqual(ui.hidden, 1)
        kept = json.loads(self.keep.values.get(ios_auth.KEYCHAIN_KEY) or '{}')
        self.assertFalse({'refresh_token', 'msa', 'user', 'xsts'} & set(kept))      # no account was signed in

    def test_the_jobs_cancel_stops_the_wait_too(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(CodedError) as e:
            self.broker(cancel=stop)
        self.assertEqual(e.exception.code, 'xbox_signin_cancelled')

    def test_an_unused_code_runs_out(self):
        self.live.pending = 10 ** 6
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_signin_code_expired')
        self.assertLessEqual(self.clock.slept, 905)
        self.assertEqual(self.ui.hidden, 1)

    def test_slow_down_lengthens_the_interval(self):
        self.live.pending = 0
        self.live.token_error = 'slow_down'
        self.broker()
        self.assertGreaterEqual(self.clock.slept, 5 + 10)

    def test_declined_and_service_errors_have_codes(self):
        self.live.token_error = 'access_denied'
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_signin_declined')
        live = FakeLive()
        live.connect_status = 503
        self.live = live
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_service_busy')

    def test_xsts_refusals_name_the_account_problem_without_tokens(self):
        self.live.xsts_error = (401, 2148916233)
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_no_profile')
        self.assertIn('x-err 2148916233', e.exception.detail)
        self.assertNoSecrets(e.exception.detail, self.logs)

    def test_no_network_is_xbox_network(self):
        self.live.offline.add('device.auth.xboxlive.com')
        self.live.pending = 0
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_network')
        self.assertNoSecrets(e.exception.detail)

    def test_network_while_waiting_for_the_code_is_waited_out(self):
        self.live.offline.add('login.live.com')
        real = self.live.__call__
        tries = []

        def flaky(method, url, headers, body, timeout):
            if url == ios_auth.MSA_TOKEN_URL:
                tries.append(1)
                if len(tries) == 2:
                    self.live.offline.discard('login.live.com')
            elif url == ios_auth.MSA_CONNECT_URL:
                self.live.offline.discard('login.live.com')
                r = real(method, url, headers, body, timeout)
                self.live.offline.add('login.live.com')
                return r
            return real(method, url, headers, body, timeout)
        self.live.pending = 0
        a = ios_auth.Auth(http=flaky, keep=self.keep, log=self.logs.append, ui=self.ui, clock=self.clock,
                          sleep=self.clock.sleep)
        b = ios_auth.IOSBroker(None, auth=a)
        self.assertEqual(b.state['xuid'], XUID)
        self.assertNoSecrets(self.logs)

    def test_profile_refusal_is_asked_again_with_a_renewed_token(self):
        self.live.profile_status = [401]
        b = self.broker()
        self.assertEqual(b.state['gamertag'], GAMERTAG)
        self.assertEqual(self.live.xsts_issued, 2)

    def test_a_busy_profile_service_is_xbox_service_busy(self):
        self.live.profile_status = [503, 503, 503]
        with self.assertRaises(CodedError) as e:
            self.broker()
        self.assertEqual(e.exception.code, 'xbox_service_busy')

    def test_another_account_than_the_confirmed_one_is_refused(self):
        target = {'xuid': '1000', 'title_id': GTA6_TITLE_ID, 'scid': GTA6_SCID, 'pfn': GTA6_PFN, 'name': 'Grand Theft Auto VI'}
        with self.assertRaises(CodedError) as e:
            self.broker(target)
        self.assertEqual(e.exception.code, 'xbox_account_changed')

    def test_no_screen_means_no_sign_in(self):
        a = ios_auth.Auth(http=self.live, keep=self.keep, ui=None, clock=self.clock, sleep=self.clock.sleep)
        with self.assertRaises(CodedError) as e:
            ios_auth.IOSBroker(None, auth=a)
        self.assertEqual(e.exception.code, 'xbox_signin_unavailable')
        self.assertNotIn(ios_auth.MSA_CONNECT_URL, self.live.urls())

    def test_an_odd_verification_link_is_replaced_by_microsofts(self):
        a = self.auth()
        self.assertEqual(a._verify_url('https://evil.example/link'), ios_auth.DEFAULT_LINK)
        self.assertEqual(a._verify_url('http://www.microsoft.com/link'), ios_auth.DEFAULT_LINK)
        self.assertEqual(a._verify_url('https://www.microsoft.com/link'), 'https://www.microsoft.com/link')

    def test_a_keychain_that_refuses_keeps_the_sign_in_in_memory_for_this_run(self):
        class Refusing(ios_auth.MemoryStore):
            def set(self, key, value):
                return False
        self.keep = Refusing()
        self.addCleanup(ios_auth._FALLBACK.values.clear)
        self.broker().close()
        self.assertEqual(self.keep.values, {})
        self.assertIn('Keychain did not take', ' '.join(self.logs))
        ui = FakeUI()
        self.broker(ui=ui)                          # no second code
        self.assertEqual(ui.shown, [])
        self.auth().forget()
        self.assertEqual(ios_auth._FALLBACK.values, {})

    def test_forget_signs_out(self):
        self.broker().close()
        a = self.auth()
        a.forget()
        self.assertNotIn(ios_auth.KEYCHAIN_KEY, self.keep.values)


class BrokerTest(Base):
    def setUp(self):
        super().setUp()
        self.b = self.broker()
        self.target = {'xuid': XUID, 'title_id': GTA6_TITLE_ID, 'scid': GTA6_SCID, 'pfn': GTA6_PFN,
                       'name': 'Grand Theft Auto VI'}

    def test_discovery_runs_unchanged_through_the_broker(self):
        found = {}
        games = discovery.discover(self.b, found)
        self.assertEqual([g['id'] for g in games], [GTA6_TITLE_ID])
        self.assertTrue(games[0]['inHistory'])
        self.assertEqual(games[0]['target']['scid'], GTA6_SCID)
        self.assertEqual(found['history'], 'ok')
        # the Title Hub request carried the account's XSTS token, and the marker never left
        hub = [c for c in self.live.calls if 'titlehub' in c[1]]
        self.assertTrue(hub and all(c[2]['authorization'].startswith('XBL3.0 x=') for c in hub))

    def test_storage_and_transport_run_unchanged_and_401_renews_the_token(self):
        b = self.broker(self.target)
        identity = NativeIdentity(b)
        identity.validate()
        self.assertEqual(identity.summary()['gamertag'], GAMERTAG)
        storage = Storage(Transport(b, log=self.logs.append), identity, self.target)
        issued = self.live.xsts_issued
        self.live.storage_401 = 1
        containers, _ = storage.list_containers()
        self.assertTrue(containers)
        self.assertEqual(self.live.xsts_issued, issued + 1)          # force_refresh made a new XSTS token
        last = self.live.calls[-1]
        self.assertNotIn('NativeBroker-PerRequest-Credentials', json.dumps(last[2]))
        self.assertNoSecrets(self.logs)

    def test_reply_has_the_brokers_fields(self):
        b = self.broker(self.target)
        url = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s?maxItems=10' % (XUID, GTA6_SCID)
        reply = b.exchange({'command': 'http', 'method': 'GET', 'url': url, 'body_base64': '',
                            'headers': {'x-xbl-contract-version': '107', 'x-xbl-pfn': GTA6_PFN,
                                        'Authorization': 'NativeBroker-PerRequest-Credentials', 'Cookie': 'x'}})
        self.assertEqual(set(reply), {'status', 'headers', 'body_base64'})
        self.assertEqual(reply['status'], 200)
        self.assertEqual(reply['headers'].get('etag'), '"7"')
        self.assertIn('blobs', json.loads(base64.b64decode(reply['body_base64'])))
        sent = self.live.calls[-1][2]
        self.assertNotIn('cookie', sent)
        self.assertEqual(sent['authorization'], 'XBL3.0 x=%s;%s' % (UHS, self.live.current_xsts()))
        self.assertEqual(b.exchange({'command': 'close'}), {'closed': True})

    def test_only_the_windows_brokers_addresses_are_sent(self):
        b = self.broker(self.target)
        store = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, GTA6_SCID)
        hub = 'https://titlehub.xboxlive.com/users/xuid(%s)/titles/' % XUID
        ok = [('GET', store), ('PUT', store + '/x,savedgame'), ('DELETE', store + '/lock?lockId=1'),
              ('GET', hub + 'titlehistory/decoration/scid'), ('GET', hub + 'titleid(%s)/decoration/scid' % GTA6_TITLE_ID)]
        bad = [('DELETE', store + '/x'), ('POST', hub + 'titlehistory/x'), ('GET', hub + 'titleid(123)/x'),
               ('GET', store.replace(XUID, '1000')), ('GET', store.replace(GTA6_SCID, '00000000-0000-0000-0000-000012345678')),
               ('GET', store + '/../x'), ('GET', store + '/%2e%2e/x'), ('GET', 'http' + store[5:]),
               ('GET', 'https://profile.xboxlive.com/users/me/profile/settings'), ('PATCH', store + '/x'),
               ('GET', store.replace('https://', 'https://user@')), ('GET', 'https://evil.example/')]
        for method, url in ok:
            self.assertTrue(b.allowed(method, url), (method, url))
        n = len(self.live.calls)
        for method, url in bad:
            self.assertFalse(b.allowed(method, url), (method, url))
            with self.assertRaises(ToolError):
                b.exchange({'command': 'http', 'method': method, 'url': url, 'headers': {}, 'body_base64': ''})
        self.assertEqual(len(self.live.calls), n)
        # the sign-in broker (all-zero SCID) reaches no storage at all
        self.assertFalse(self.b.allowed('GET', store.replace(GTA6_SCID, ios_auth.ZERO_SCID)))

    def test_no_answer_reads_as_the_windows_brokers_network_failure(self):
        b = self.broker(self.target)
        url = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, GTA6_SCID)
        cases = [(TimeoutError('timed out'), 'timeout'), (ConnectionRefusedError(61, 'x'), 'unreachable'),
                 (ConnectionResetError(54, 'x'), 'dropped')]
        for exc, kind in cases:
            b.auth.http = lambda *a, exc=exc: (_ for _ in ()).throw(exc)
            with self.assertRaises(ToolError) as e:
                b.exchange({'command': 'http', 'method': 'GET', 'url': url, 'headers': {}, 'body_base64': ''})
            self.assertEqual(errors.native_kind(str(e.exception)), kind, str(e.exception))

    def test_a_sign_in_that_cant_be_renewed_reads_as_signin_expired(self):
        b = self.broker(self.target)
        kept = b.auth.data
        for name in ('msa', 'user', 'xsts'):
            kept[name]['not_after'] = self.clock() - 1
        self.live.refresh_ok = False
        url = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, GTA6_SCID)
        with self.assertRaises(ToolError) as e:
            b.exchange({'command': 'http', 'method': 'GET', 'url': url, 'headers': {}, 'body_base64': ''})
        self.assertEqual(errors.classify(e.exception)[0], 'xbox_signin_expired')
        self.assertNoSecrets(str(e.exception))

    def test_closed_and_dropped_like_the_windows_broker(self):
        b = self.broker(self.target)
        b.close()
        with self.assertRaises(ToolError) as e:
            b.exchange({'command': 'http', 'method': 'GET', 'url': 'x', 'headers': {}, 'body_base64': ''})
        self.assertIn('Native broker connection is closed', str(e.exception))
        b.drop()
        self.assertTrue(b.dropped)
        b.restart()
        self.assertFalse(b.dropped)
        self.assertEqual(b.restarts, 1)
        self.assertEqual(b.loss_note(), '')

    def test_signing_service_requests_is_optional(self):
        b = self.broker(self.target)
        url = 'https://titlestorage.xboxlive.com/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, GTA6_SCID)
        cmd = {'command': 'http', 'method': 'GET', 'url': url, 'headers': {'x-xbl-pfn': GTA6_PFN,
                                                                           'x-xbl-contract-version': '107'}, 'body_base64': ''}
        b.exchange(cmd)
        self.assertEqual(self.live.signed_service, [])
        os.environ['PG_XBOX_SIGN'] = '1'
        try:
            b.exchange(cmd)
        finally:
            del os.environ['PG_XBOX_SIGN']
        self.assertEqual(self.live.signed_service, [url])          # and its signature verified with the device key


class FakeApp:
    """What Controller uses of engine/app.py for a sign-in."""
    def __init__(self, data):
        self.DATA = data
        self.LOCK = threading.RLock()
        self.STATE, self.JOB = {}, {'status': 'idle', 'kind': None}
        self.CANCEL = threading.Event()
        self.logs, self.stages = [], []
        self.xboxsave = SimpleNamespace(XboxSaveError=type('XboxSaveError', (Exception,), {}))

        class Fail(Exception):
            def __init__(self, code, detail=''):
                super().__init__(code)
                self.code, self.detail = code, detail
        self.Fail = Fail

    def log(self, text):
        self.logs.append(text)

    def stage(self, s, **kw):
        self.stages.append(s)

    def xbox_keys(self):
        return None


class PatchTest(Base):
    def setUp(self):
        super().setUp()
        saved = [(controller, 'os'), (controller, 'open_in_file_manager'), (controller.Controller, 'broker_for'),
                 (controller.Controller, '_ask_backup_dir'), (controller.Controller, 'dispatch'),
                 (native_bridge, 'admin_line'), (ios_auth, 'PROMPT')]
        for obj, name in saved:
            self.addCleanup(setattr, obj, name, getattr(obj, name))
        self.addCleanup(os.environ.pop, 'PG_FORCE_IOS_XBOX', None)
        import ios_patches
        self.patches = ios_patches

    def test_nothing_changes_off_ios(self):
        os.environ.pop('PG_FORCE_IOS_XBOX', None)
        before = controller.Controller.broker_for
        if sys.platform != 'ios':
            self.patches.apply()
            self.assertIs(controller.Controller.broker_for, before)

    def test_check_xbox_account_on_ios_finds_gta_vi(self):
        os.environ['PG_FORCE_IOS_XBOX'] = '1'
        self.patches.apply()
        # ios_auth.start's own Auth, with the fakes in place of Microsoft, the Keychain and the sheet
        ios_auth.PROMPT = self.ui
        auth_init = ios_auth.Auth.__init__

        def fake_init(a, **kw):
            auth_init(a, http=self.live, keep=self.keep, log=kw.get('log'), ui=kw.get('ui'), cancel=kw.get('cancel'),
                      clock=self.clock, sleep=self.clock.sleep)
        ios_auth.Auth.__init__ = fake_init
        self.addCleanup(setattr, ios_auth.Auth, '__init__', auth_init)
        app = FakeApp(self.data)
        c = controller.Controller(app)
        self.assertTrue(c.public()['supported'])
        c.sign_in()
        self.assertEqual(c.identity, {'gamertag': GAMERTAG, 'xuid': XUID})
        self.assertEqual([g['id'] for g in c.games], [GTA6_TITLE_ID])
        self.assertEqual(self.ui.shown, [(USER_CODE, LINK)])
        self.assertIn('xbox_account_ready', app.stages)
        self.assertNoSecrets(app.logs, c.public())
        # confirm: the kept sign-in, no second code; Connected Storage is read for the confirmed account
        c.confirm(GTA6_TITLE_ID)
        self.assertEqual(len(self.ui.shown), 1)
        self.assertTrue(c.public()['connected'])
        # no Xbox app to open on iOS; sign out forgets the Keychain item
        with self.assertRaises(app.Fail) as e:
            c.dispatch('app', {})
        self.assertEqual(e.exception.code, 'xbox_app_not_found')
        self.assertEqual(c.dispatch('signout', {}), {'signedOut': True})
        self.assertNotIn(ios_auth.KEYCHAIN_KEY, self.keep.values)
        self.assertIsNone(c.identity)
        self.assertIn('iOS', native_bridge.admin_line())
        c.close()


class KeychainCallTest(unittest.TestCase):
    """KeychainStore's ctypes calls against a C stand-in with PythonHost.m's signatures (the Keychain itself needs iOS)."""
    C = r'''
#include <stdlib.h>
#include <string.h>
static char *keys[8]; static char *vals[8];
static int find(const char *k) { for (int i = 0; i < 8; i++) if (keys[i] && !strcmp(keys[i], k)) return i; return -1; }
int pocketgarage_keychain_set(const char *k, const char *v) {
  int i = find(k); if (i < 0) { for (i = 0; i < 8 && keys[i]; i++); if (i == 8) return -1; keys[i] = strdup(k); }
  else free(vals[i]);
  vals[i] = strdup(v); return 0; }
char *pocketgarage_keychain_get(const char *k) { int i = find(k); return i < 0 ? NULL : strdup(vals[i]); }
int pocketgarage_keychain_delete(const char *k) { int i = find(k); if (i >= 0) { free(keys[i]); free(vals[i]); keys[i] = vals[i] = NULL; } return 0; }
void pocketgarage_free(void *p) { free(p); }
'''

    def test_round_trip(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('no C compiler')
        with tempfile.TemporaryDirectory() as d:
            src, lib = Path(d) / 'kc.c', Path(d) / 'kc.so'
            src.write_text(self.C)
            subprocess.run([cc, '-shared', '-fPIC', '-o', str(lib), str(src)], check=True)
            kc = ios_auth.KeychainStore(ctypes.CDLL(str(lib)))
            self.assertIsNone(kc.get('xbox.session'))
            value = json.dumps({'refresh_token': 'é' * 3000})
            self.assertTrue(kc.set('xbox.session', value))
            self.assertEqual(kc.get('xbox.session'), value)
            self.assertTrue(kc.delete('xbox.session'))
            self.assertIsNone(kc.get('xbox.session'))


class SourceTest(unittest.TestCase):
    def test_nothing_secret_is_logged_or_written(self):
        text = (ROOT / 'engine/xbox_cloud/ios_auth.py').read_text('utf-8')
        self.assertTrue(text.startswith('# POCKET GARAGE: iOS-only, not part of upstream Save Garage'))
        self.assertIn('Copyright (c) 2026 Arda Günaydın', text)
        import re
        self.assertIsNone(re.search(r'(?<![.\w])open\(|write_text|write_json|print\(|NSLog', text))
        objc = (ROOT / 'ios/PocketGarage/PythonHost.m').read_text('utf-8')
        self.assertIn('kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly', objc)
        self.assertIn('io.github.meehandaniel4.pocketgarage.xbox', objc)
        self.assertNotIn('%s", value', objc)


if __name__ == '__main__':
    unittest.main()
