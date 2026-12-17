# Pocket Garage - an unofficial, modified iOS version of Save Garage. GNU GPL v3; see LICENSE and NOTICE.
"""Phase 4 (download GTA VI's Xbox cloud saves on iOS), end to end and offline.

The real engine (engine/app.py, the unchanged Xbox cloud controller, discovery, storage, transport and backup) runs
the page's own actions (Check Xbox account, Use this account, Download saves, Open editor, and Pocket Garage's Sign out)
with PG_FORCE_IOS_XBOX=1, so ios_patches puts engine/xbox_cloud/ios_auth.py's broker in place of the Windows one. Only
the network is fake: a stand-in for Microsoft's sign-in, Xbox Live, Title Hub and GTA VI's Connected Storage, shaped
from what storage.py, backup.py and upstream's tests/test_xbox_cloud.py expect. Every value here is made up; nothing
contacts Microsoft or Xbox. Run from the repo root:
    python3 -m unittest discover -s ios/tests -v"""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlencode, urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / 'vendor', ROOT / 'tests', ROOT / 'engine', ROOT / 'ios' / 'PocketGarage' / 'py', Path(__file__).parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import app                                                                            # noqa: E402
import xboxsave as X                                                                  # noqa: E402
from xbox_cloud import backup, controller, ios_auth, native_bridge                    # noqa: E402
from xbox_cloud.common import GTA6_PFN, GTA6_SCID, GTA6_TITLE_ID                      # noqa: E402
from xbox_cloud.storage import BASE                                                   # noqa: E402
from test_xboxsave import KEYS, template                                              # noqa: E402
from test_xbox_cloud import story_jsav                                                # noqa: E402
from test_ios_auth import (DEVICE_CODE, GAMERTAG, SECRETS, USER_CODE, XUID, Clock,    # noqa: E402
                           FakeLive, FakeUI, verify_signature)

ROOT_PATH = '/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, GTA6_SCID)
HOSTS = {'login.live.com', 'device.auth.xboxlive.com', 'user.auth.xboxlive.com', 'xsts.auth.xboxlive.com',
         'profile.xboxlive.com', 'titlehub.xboxlive.com', 'titlestorage.xboxlive.com'}


class FakeCloud(FakeLive):
    """FakeLive (test_ios_auth.py: sign-in, profile, Title Hub) plus GTA VI's Connected Storage for one account:
    the container list (paged, maxItems and continuationToken), each container's manifest (with its ETag) and each
    atom's bytes, as Storage.list_containers, Storage.manifest and Storage.download read them."""

    def __init__(self, *, need_signature=False, refuse_all=False, page=2):
        super().__init__(pending=1)
        self.need_signature, self.refuse_all, self.page = need_signature, refuse_all, page
        self.records, self.manifests, self.objects = [], {}, {}
        self.storage, self.refused = [], 0

    def add(self, name, files, *, shape='list', when='2026-12-10T10:00:00.0000000Z'):
        atoms = {}
        for key, data in files.items():
            ident = str(uuid.uuid4()).upper()
            self.objects[ident] = data
            atoms[key] = (ident, len(data))
        if shape == 'list':     # what both upload implementations write: a list with sizes
            manifest = {'atoms': [{'name': k, 'atom': a + ',binary', 'size': n} for k, (a, n) in atoms.items()]}
        else:                   # what GET often gives: a name -> atom map
            manifest = {'atoms': {k: a + ',binary' for k, (a, n) in atoms.items()}}
        manifest['version'] = 3
        etag = '"0x8DD%s"' % uuid.uuid4().hex[:12].upper()
        self.manifests[name] = (manifest, etag)
        self.records.append({'fileName': name, 'displayName': name.split(',')[0], 'etag': etag, 'clientFileTime': when,
                             'size': sum(len(d) for d in files.values())})

    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        if parts.hostname != 'titlestorage.xboxlive.com':
            return super().__call__(method, url, headers, body, timeout)
        h = {k.lower(): v for k, v in headers.items()}
        self.calls.append((method, url, h, body))
        if h.get('authorization') != 'XBL3.0 x=%s;%s' % ('UHS1234567', self.current_xsts()):
            return ios_auth.Reply(401, {}, b'')
        signed = 'signature' in h
        if signed:
            verify_signature(h['signature'], self.proof, method, url, body, h['authorization'])
        self.storage.append((method, url, signed))
        if self.refuse_all or (self.need_signature and not signed):
            self.refused += 1
            return ios_auth.Reply(403, {'content-type': 'application/json', 'x-err': '2148916243'},
                                  b'{"code":"AccessDenied","description":"Forbidden"}')
        # what Storage.call sends on every request
        assert h['x-xbl-pfn'] == GTA6_PFN and h['x-xbl-contract-version'] == '107', h
        assert h['accept-encoding'] == 'identity' and h.get('ms-cv'), h
        assert method == 'GET', 'a download only reads: ' + method
        assert parts.path.startswith(ROOT_PATH), url
        rest, query = parts.path[len(ROOT_PATH):], parse_qs(parts.query)
        if rest == '':
            start = int(query.get('continuationToken', ['p/0+'])[0].split('/')[1].rstrip('+'))
            size = min(int(query['maxItems'][0]), self.page)
            blobs = self.records[start:start + size]
            more = start + size < len(self.records)
            paging = {'totalItems': len(self.records), 'continuationToken': 'p/%d+' % (start + size) if more else None}
            return self.json({'blobs': blobs, 'pagingInfo': paging})
        name = rest[1:]
        if name in self.manifests:
            manifest, etag = self.manifests[name]
            return self.json(manifest, etag=etag)
        m = re.fullmatch(r'/([0-9A-F-]{36}),binary', rest)
        if m and m.group(1) in self.objects:
            return ios_auth.Reply(200, {'Content-Type': 'application/octet-stream'}, self.objects[m.group(1)])
        return ios_auth.Reply(404, {'content-type': 'application/json'}, b'{"code":"NotFound"}')

    def kinds(self):
        """How many storage requests of each kind were answered (list, manifest, atom)."""
        out = {'list': 0, 'manifest': 0, 'atom': 0}
        for _, url, _ in self.storage:
            rest = urlsplit(url).path[len(ROOT_PATH):]
            out['list' if rest == '' else 'atom' if rest.endswith(',binary') else 'manifest'] += 1
        return out


def story(slot, percent):
    return X.encode(story_jsav(), template(X.XBOX, slot=slot, percent=percent), KEYS)


class EngineFixture:
    """The engine with Pocket Garage's iOS patches and the fake network (setUp), the page's sign-in and download steps
    (run_flow), and the check that nothing secret was written anywhere (assertNoSecrets). test_ios_upload.py uses it too,
    with a cloud that also takes writes (CLOUD)."""
    CLOUD = FakeCloud

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cloud = self.CLOUD()
        self.raw = {'SARC0003': story('SARC0003', 53.46), 'SARC0015': story('SARC0015', 99.0)}
        self.cloud.add('SARC0003,savedGame', {X.BLOB_DATA: self.raw['SARC0003'],
                                              X.BLOB_HEADER: X.save_game_header(self.raw['SARC0003'])})
        self.cloud.add('ProfileSettings,savedGame', {'Data': b'\x01settings that are not a story save'}, shape='map')
        self.cloud.add('SARC0015,savedGame', {X.BLOB_DATA: self.raw['SARC0015'],
                                              X.BLOB_HEADER: X.save_game_header(self.raw['SARC0015']),
                                              'Screenshot': b'\x89PNG made up'}, shape='map')
        self.keep = ios_auth.MemoryStore()
        self.ui = FakeUI()
        self.clock = Clock()
        self.logs = []

        # the engine as the app runs it, with its data folder in a temporary folder and a made-up key file
        old_state, old_job, old_prev = copy.deepcopy(app.STATE), copy.deepcopy(app.JOB), dict(app.LOCAL_PREVIOUS)

        def restore_app():
            app.STATE.clear(); app.STATE.update(old_state)
            app.JOB.clear(); app.JOB.update(old_job)
            app.LOCAL_PREVIOUS.clear(); app.LOCAL_PREVIOUS.update(old_prev)
        self.addCleanup(restore_app)
        for p in (patch.object(app, 'DATA', self.tmp), patch.object(app, 'xbox_keys', lambda: KEYS),
                  patch.object(app, 'log', self.logs.append),
                  patch.object(app, 'start_job', lambda kind, fn, *a, **kw: fn() or None)):     # the job, inline
            p.start()
            self.addCleanup(p.stop)
        app.STATE.update(localEdit=False, session=None, slots=[], user=None, xboxCloudSession=None)
        app.JOB.update(status='idle', log=[])
        app.LOCAL_PREVIOUS.clear()

        # Pocket Garage's iOS patches, as pg_boot.py applies them, undone after the test
        import ios_patches
        for obj, name in ios_patches.targets():
            self.addCleanup(setattr, obj, name, getattr(obj, name))
        os.environ['PG_FORCE_IOS_XBOX'] = '1'
        self.addCleanup(os.environ.pop, 'PG_FORCE_IOS_XBOX', None)
        os.environ.pop('PG_XBOX_SIGN', None)
        ios_auth._LEARNED['sign'] = False
        self.addCleanup(ios_auth._LEARNED.update, sign=False)
        ios_auth._FALLBACK.delete(ios_auth.KEYCHAIN_KEY)
        ios_patches.apply()
        ios_auth.PROMPT = self.ui
        auth_init = ios_auth.Auth.__init__

        def fake_init(a, **kw):     # the fakes in place of the network, the Keychain and the clock
            auth_init(a, http=self.cloud, keep=self.keep, log=kw.get('log'), ui=kw.get('ui'), cancel=kw.get('cancel'),
                      clock=self.clock, sleep=self.clock.sleep)
        ios_auth.Auth.__init__ = fake_init
        self.addCleanup(setattr, ios_auth.Auth, '__init__', auth_init)
        self.c = controller.Controller(app)
        self.addCleanup(self.c.close)

    def run_flow(self):
        """The page's steps 2 and 3: Check Xbox account, Use this account, Download saves."""
        self.assertTrue(self.c.public()['supported'])
        self.c.dispatch('signin', {})
        self.assertEqual(self.c.identity, {'gamertag': GAMERTAG, 'xuid': XUID})
        self.assertEqual(self.ui.shown and len(self.ui.shown), 1)          # one code on screen, nothing else asked
        self.c.dispatch('confirm', {'titleId': GTA6_TITLE_ID})
        self.assertTrue(self.c.public()['connected'])
        self.c.dispatch('download', {})
        self.assertEqual(len(self.ui.shown), 1)                             # the kept sign-in served every later step

    def assertNoSecrets(self):
        values = SECRETS + (DEVICE_CODE, USER_CODE, 'XBL3.0', self.cloud.current_xsts()) + tuple(self.keep.values.values())
        texts = [json.dumps(self.c.public()), json.dumps(app.JOB, default=str)] + [str(x) for x in self.logs]
        for f in self.tmp.rglob('*'):
            if f.is_file():
                texts.append(f.read_bytes().decode('latin-1'))
        for text in texts:
            for secret in values:
                self.assertNotIn(secret, text)


class DownloadTest(EngineFixture, unittest.TestCase):
    def test_download_lands_where_the_editor_opens_it(self):
        self.run_flow()
        pub = self.c.public()
        folder = Path(pub['folder'])
        self.assertEqual(folder.parent, self.tmp / 'xbox-cloud' / 'downloads')
        self.assertEqual(sorted(s['slot'] for s in pub['saves']), ['SARC0003', 'SARC0015'])
        self.assertEqual({s['slot']: s['percent'] for s in pub['saves']}, {'SARC0003': 53.46, 'SARC0015': 99})
        self.assertTrue(all(s['cloudAt'] for s in pub['saves']))
        # the raw backup is complete and checks out, settings container and extra atoms included, byte for byte
        b = backup.verify(folder)
        self.assertEqual([c['container']['fileName'] for c in b['containers']],
                         ['SARC0003,savedGame', 'ProfileSettings,savedGame', 'SARC0015,savedGame'])
        self.assertEqual(b['target']['xuid'], XUID)
        for c in b['containers']:
            for a in c['atoms']:
                self.assertEqual((folder / a['path']).read_bytes(), self.cloud.objects[a['atom'].split(',')[0]])
        # each story save's editable copy, as the editor reads it
        for s in self.c.saves:
            self.assertEqual((folder / s['dataPath']).read_bytes(), self.raw[s['slot']])
            self.assertEqual((folder / s['headerPath']).read_bytes(), X.save_game_header(self.raw[s['slot']]))
        # every request was a read the broker let through: the list (2 pages each time: confirm, backup, check
        # again), each manifest twice (read, check again), each atom once
        self.assertEqual(self.cloud.kinds(), {'list': 6, 'manifest': 6, 'atom': 6})
        self.assertEqual(self.cloud.refused, 0)
        self.assertLessEqual({urlsplit(u).hostname for u in self.cloud.urls()}, HOSTS)
        self.assertEqual([u for _, u, signed in self.cloud.storage if signed], [])    # not signed unless needed
        # Open editor: both story saves in the editor, from the download on disk
        self.c.dispatch('editor', {})
        self.assertTrue(app.STATE['localEdit'])
        self.assertEqual(app.STATE['xboxCloudSession'], folder.name)
        self.assertEqual(sorted(s['xboxContainer'] for s in app.STATE['slots']), ['SARC0003,savedGame', 'SARC0015,savedGame'])
        self.assertTrue(self.c.public()['editorActive'])
        self.assertNoSecrets()

    def test_sign_out_forgets_the_sign_in_and_keeps_the_download(self):
        self.run_flow()
        folder = Path(self.c.public()['folder'])
        self.c.leave_editor()
        self.assertEqual(self.c.dispatch('signout', {}), {'signedOut': True})
        self.assertEqual(self.keep.values, {})
        self.assertIsNone(self.c.public()['identity'])
        self.assertFalse(self.c.public()['connected'])
        self.assertTrue(backup.verify(folder))
        # the next Check Xbox account asks for a new code
        self.c.dispatch('signin', {})
        self.assertEqual(len(self.ui.shown), 2)
        self.assertNoSecrets()

    def test_storage_that_wants_signed_requests(self):
        self.cloud.need_signature = True
        self.run_flow()
        self.assertEqual(self.cloud.refused, 1)                 # the first unsigned request only
        self.assertTrue(all(signed for _, _, signed in self.cloud.storage[1:]))
        self.assertTrue(ios_auth._LEARNED['sign'])
        self.assertEqual(sorted(s['slot'] for s in self.c.saves), ['SARC0003', 'SARC0015'])
        self.assertTrue(any('took it signed' in str(x) for x in self.logs))
        # Title Hub (before Connected Storage refused) went unsigned, as before
        hub = [c for c in self.cloud.calls if urlsplit(c[1]).hostname == 'titlehub.xboxlive.com']
        self.assertTrue(hub and all('signature' not in c[2] for c in hub))
        self.assertNoSecrets()
        # signing out forgets it with the device key
        self.c.dispatch('signout', {})
        self.assertFalse(ios_auth._LEARNED['sign'])

    def test_refused_signed_or_not_is_xbox_cloud_denied(self):
        self.cloud.refuse_all = True
        self.c.dispatch('signin', {})
        with self.assertRaises(app.Fail) as e:
            self.c.dispatch('confirm', {'titleId': GTA6_TITLE_ID})
        self.assertEqual(e.exception.code, 'xbox_cloud_denied')
        self.assertFalse(ios_auth._LEARNED['sign'])
        self.assertEqual([s for _, _, s in self.cloud.storage], [False, True])     # asked once more, signed, and no more
        self.assertNoSecrets()


class AllowlistTest(unittest.TestCase):
    """Every address the upstream download (and send) path builds is one IOSBroker lets through, and nothing else."""

    def setUp(self):
        self.b = ios_auth.IOSBroker.__new__(ios_auth.IOSBroker)
        self.b.target = {'xuid': XUID, 'scid': GTA6_SCID, 'pfn': GTA6_PFN}

    def test_download_path_addresses(self):
        root = BASE + ROOT_PATH
        hub = 'https://titlehub.xboxlive.com/users/xuid(%s)/titles/' % XUID
        ok = [('GET', hub + 'titlehistory/decoration/scid,image,detail?' + urlencode({'maxItems': 100})),
              ('GET', hub + 'titlehistory/decoration/scid,image,detail?' + urlencode({'maxItems': 100, 'continuationToken': 'a/b+c='})),
              ('GET', hub + 'titleid(%s)/decoration/scid,image,detail' % GTA6_TITLE_ID),
              ('GET', root + '?' + urlencode({'maxItems': '100'})),
              ('GET', root + '?' + urlencode({'maxItems': '100', 'continuationToken': 'p/2+=='})),
              ('GET', root + '/' + quote('SARC0003,savedGame', safe=',._-')),
              ('GET', root + '/' + quote('My save 1,savedGame', safe=',._-')),
              ('GET', root + '/' + quote(str(uuid.uuid4()).upper() + ',binary', safe=',-')),
              # the send path (Phase 5) stays possible: lock, atoms, savedgames
              ('PUT', root + '/lock?' + urlencode({'friendlyName': 'Xbox Save Transfer'})),
              ('DELETE', root + '/lock?newSavesUploaded=false'),
              ('POST', root + '/atoms/' + str(uuid.uuid4())),
              ('POST', root + '/atoms/%s?commit=true' % uuid.uuid4()),
              ('PUT', root + '/savedgames/SARC0003?clientFileTime=x&displayName=SARC0003')]
        for method, url in ok:
            self.assertTrue(self.b.allowed(method, url), (method, url))
        other_scid = BASE + '/connectedstorage/users/xuid(%s)/scids/%s' % (XUID, uuid.UUID(int=0x1234567))
        refused = [('GET', BASE + '/connectedstorage/users/xuid(1)/scids/' + GTA6_SCID),
                   ('GET', other_scid),
                   ('GET', root + '/../other'), ('GET', root + '/%2e%2e/x'), ('GET', root + '/a%2Fb'),
                   ('GET', root.replace('https://', 'http://')), ('GET', root.replace('.com/', '.com:444/')),
                   ('DELETE', root + '/SARC0003,savedGame'), ('PATCH', root),
                   ('GET', hub + 'titleid(1234)/decoration/scid'), ('POST', hub + 'titlehistory/x'),
                   ('GET', 'https://titlehub.xboxlive.com/users/xuid(1)/titles/titlehistory/x'),
                   ('GET', 'https://profile.xboxlive.com/users/me/profile/settings'),
                   ('GET', 'https://example.com' + ROOT_PATH)]
        for method, url in refused:
            self.assertFalse(self.b.allowed(method, url), (method, url))


if __name__ == '__main__':
    unittest.main()
