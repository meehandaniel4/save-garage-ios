# Pocket Garage - an unofficial, modified iOS version of Save Garage. GNU GPL v3; see LICENSE and NOTICE.
"""Phase 5 (experimental: send edited GTA VI saves back to the Xbox cloud on iOS), end to end and offline.

The real engine runs the page's own actions (Check Xbox account, Use this account, Download saves, a prepared save put
in a slot, Send to Xbox, Restore backup, Restore an older save) with PG_FORCE_IOS_XBOX=1, so ios_patches puts
engine/xbox_cloud/ios_auth.py's broker in place of the Windows one and adds Pocket Garage's upload rules. Upstream's
own send (controller.upload -> uploads.prepare/execute -> storage) runs unchanged. Only the network is fake:
test_ios_download.py's stand-in for Microsoft, Xbox Live and GTA VI's Connected Storage, plus Connected Storage's write
side as storage.py sends it (the lock, GetBlobUri, the upload address's blocks, CommitAtom, UpdateSavedGame with
If-Match, ReleaseLock). Every value here is made up; nothing contacts Microsoft or Xbox. Run from the repo root:
    python3 -m unittest discover -s ios/tests -v"""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

sys.path.insert(0, str(Path(__file__).parent))
import test_ios_download as D                                                       # noqa: E402

app, X, backup, controller, ios_auth = D.app, D.X, D.backup, D.controller, D.ios_auth
from xbox_cloud import transport                                                    # noqa: E402
from xbox_cloud.common import read_json                                             # noqa: E402

BLOB_HOST = 'pgfakeblob.blob.core.windows.net'
SAS = 'sv=2025-01-05&sr=b&sp=cw&sig=FAKE-SAS-SECRET-' + 's' * 24
SLOT, OTHER, SETTINGS = 'SARC0003,savedGame', 'SARC0015,savedGame', 'ProfileSettings,savedGame'
STAGES = {'lock': 'AcquireLock', 'uri': 'GetBlobUri', 'block': 'UploadBlocks', 'commit': 'CommitAtom',
          'update': 'UpdateSavedGame'}


class FakeWriteCloud(D.FakeCloud):
    """FakeCloud, which only reads, plus the writes a send makes. events lists every Connected Storage and upload
    address request in order, as (kind, name): kinds list, manifest, atom (reads), lock, unlock, uri, block, commit,
    update. reject[kind] = (status, xerr, body) refuses that kind of write; corrupt changes what a commit keeps, so the
    read back differs from what was sent."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.events, self.blocks, self.lock = [], {}, None
        self.reject, self.corrupt = {}, False
        self.unlocks = []

    def event(self, kind, name=''):
        self.events.append((kind, name))

    def writes(self):
        return [e for e in self.events if e[0] in STAGES]

    def refuse(self, kind):
        status, xerr, body = self.reject[kind]
        headers = {'Content-Type': 'application/json'}
        if xerr:
            headers['X-Err'] = xerr
        if isinstance(body, bytes):                         # an answer that isn't JSON (an HTML error page)
            return ios_auth.Reply(status, {'Content-Type': 'text/html'}, body)
        return ios_auth.Reply(status, headers, json.dumps(body).encode())

    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        if parts.hostname == BLOB_HOST:
            return self.blob(method, parts, headers, body)
        if parts.hostname != 'titlestorage.xboxlive.com':
            return super().__call__(method, url, headers, body, timeout)
        rest = parts.path[len(D.ROOT_PATH):]
        if method == 'GET':
            self.event('list' if rest == '' else 'atom' if rest.endswith(',binary') else 'manifest', unquote(rest[1:]))
            return super().__call__(method, url, headers, body, timeout)
        h = {k.lower(): v for k, v in headers.items()}
        self.calls.append((method, url, h, body))
        if h.get('authorization') != 'XBL3.0 x=%s;%s' % ('UHS1234567', self.current_xsts()):
            return ios_auth.Reply(401, {}, b'')
        if 'signature' in h:
            D.verify_signature(h['signature'], self.proof, method, url, body, h['authorization'])
        assert parts.path.startswith(D.ROOT_PATH), url
        assert h['x-xbl-pfn'] == D.GTA6_PFN and h['x-xbl-contract-version'] == '107', h
        query = parse_qs(parts.query)
        if rest == '/lock' and method == 'PUT':
            self.event('lock')
            assert h['x-xbl-lock-ver'] == '1' and h['x-xbl-lock-ext'], h
            if 'lock' in self.reject:
                return self.refuse('lock')
            self.lock = h['x-xbl-lock-ext']
            return self.json({'lockExpiration': '2026-12-17T12:00:00Z'})
        if rest == '/lock' and method == 'DELETE':
            self.event('unlock', query['newSavesUploaded'][0])
            self.unlocks.append(query['newSavesUploaded'][0])
            self.lock = None
            return ios_auth.Reply(200, {}, b'')
        # every other write happens under the lock this send took
        assert self.lock and h.get('x-xbl-lock-ext') == self.lock, (method, rest)
        if rest.startswith('/atoms/') and method == 'POST':
            ident = rest[len('/atoms/'):]
            uuid.UUID(ident)
            payload = json.loads(body)
            if query.get('commit') == ['true']:
                self.event('commit', ident)
                if 'commit' in self.reject:
                    return self.refuse('commit')
                got = self.blocks.pop(ident.lower())
                data = b''.join(got[i] for i in payload['blockIds'])
                assert len(data) == payload['size'], 'blocks and size differ'
                if self.corrupt:
                    data = data[:-1] + bytes([data[-1] ^ 0xFF])
                self.objects[ident.upper()] = data
                return ios_auth.Reply(201, {}, b'')
            self.event('uri', ident)
            if 'uri' in self.reject:
                return self.refuse('uri')
            assert isinstance(payload['size'], int) and payload['size'] > 0
            return self.json({'blobUri': 'https://%s/saves/%s?%s' % (BLOB_HOST, ident.lower(), SAS)})
        if rest.startswith('/savedgames/') and method == 'PUT':
            name = unquote(rest[len('/savedgames/'):]) + ',savedGame'
            self.event('update', name)
            if 'update' in self.reject:
                return self.refuse('update')
            manifest, etag = self.manifests[name]
            if h.get('if-match') != etag:
                return ios_auth.Reply(412, {'content-type': 'application/json'}, b'{"code":"PreconditionFailed"}')
            wire = json.loads(body)['atoms']
            new = {'atoms': [{'name': a['name'], 'atom': a['atom'] + ',binary', 'size': len(self.objects[a['atom']])}
                             for a in wire], 'version': manifest.get('version', 0) + 1}
            etag = '"0x8DD%s"' % uuid.uuid4().hex[:12].upper()
            self.manifests[name] = (new, etag)
            record = next(r for r in self.records if r['fileName'] == name)
            record.update(etag=etag, clientFileTime=query['clientFileTime'][0])
            return self.json({})
        raise AssertionError('unexpected write: %s %s' % (method, rest))

    def blob(self, method, parts, headers, body):
        """The upload address Microsoft's title storage hands out: blocks of one new object, no credentials."""
        h = {k.lower(): v for k, v in headers.items()}
        assert method == 'PUT' and 'authorization' not in h and 'signature' not in h, h
        assert parts.query.startswith(SAS + '&'), 'the upload address changed'
        query = parse_qs(parts.query)
        assert query['comp'] == ['block'] and h['x-ms-blob-type'] == 'BlockBlob'
        ident = parts.path.rsplit('/', 1)[1]
        self.event('block', ident)
        if 'block' in self.reject:
            return self.refuse('block')
        self.blocks.setdefault(ident, {})[query['blockid'][0]] = bytes(body)
        return ios_auth.Reply(201, {}, b'')

    def files(self, name):
        """{atom name: bytes} the cloud holds now for one container."""
        manifest, _ = self.manifests[name]
        atoms = manifest['atoms']
        pairs = atoms.items() if isinstance(atoms, dict) else ((a['name'], a['atom']) for a in atoms)
        return {n: self.objects[a.split(',')[0]] for n, a in pairs}


class UploadTest(D.EngineFixture, unittest.TestCase):
    CLOUD = FakeWriteCloud

    def setUp(self):
        super().setUp()
        cloud = self.cloud

        def direct(method, url, headers, body, timeout):      # the upload address's requests, sent to the fake
            r = cloud(method, url, headers or {}, body, timeout)
            return transport.Response(r.status, r.headers, r.body)
        init = transport.Transport.__init__

        def transport_init(t, broker, **kw):
            init(t, broker, **kw)
            t.direct = direct
            t.sleep = lambda s: None
        p = patch.object(transport.Transport, '__init__', transport_init)
        p.start()
        self.addCleanup(p.stop)
        self.original = {SLOT: cloud.files(SLOT), OTHER: cloud.files(OTHER), SETTINGS: cloud.files(SETTINGS)}
        self.untouched = {n: cloud.manifests[n] for n in (OTHER, SETTINGS)}

    # --- helpers

    def edit(self, percent=75.0):
        """A save of the same slot, as Open a save from this computer would put it there (dispatch 'prepared')."""
        raw = D.story('SARC0003', percent)
        self.assertNotEqual(raw, self.raw['SARC0003'])
        self.c.dispatch('prepared', {'container': SLOT, 'data': raw})
        return raw

    def send(self, action='upload', **body):
        return self.c.dispatch(action, dict(body, confirmed=True))

    def refused(self, action='upload', **body):
        with self.assertRaises(app.Fail) as e:
            self.send(action, **body)
        return e.exception

    def transfers(self):
        root = self.tmp / 'xbox-cloud' / 'transfers'
        return sorted(root.iterdir(), key=lambda p: p.stat().st_mtime_ns) if root.is_dir() else []

    def assertCloudHas(self, name, files):
        self.assertEqual(self.cloud.files(name), files)

    def assertOthersUntouched(self):
        for name, kept in self.untouched.items():
            self.assertEqual(self.cloud.manifests[name], kept, name)
        self.assertCloudHas(OTHER, self.original[OTHER])
        self.assertCloudHas(SETTINGS, self.original[SETTINGS])

    # --- the tests

    def test_send_backs_up_first_sends_only_the_edit_and_reads_it_back(self):
        self.run_flow()
        edited = self.edit()
        header = X.save_game_header(edited)
        self.cloud.events.clear()
        self.send()
        pub = self.c.public()
        self.assertEqual(pub['transfer']['status'], 'verified')
        self.assertIsNone(pub['pgUploadStop'])
        # the cloud now holds the edited save and its header, byte for byte; nothing else changed
        self.assertCloudHas(SLOT, {X.BLOB_DATA: edited, X.BLOB_HEADER: header})
        self.assertOthersUntouched()
        # only the files that differ were sent, for the one edited container, under the lock
        changed = {n for n, old in self.original[SLOT].items() if {X.BLOB_DATA: edited, X.BLOB_HEADER: header}[n] != old}
        kinds = [k for k, _ in self.cloud.events]
        self.assertEqual(kinds.count('uri'), len(changed))
        self.assertEqual(kinds.count('commit'), len(changed))
        self.assertEqual([n for k, n in self.cloud.events if k == 'update'], [SLOT])
        self.assertEqual(self.cloud.unlocks, ['true'])
        self.assertIsNone(self.cloud.lock)
        # order: the lock, then a full backup of the cloud (every container read), then the first write
        first_write = kinds.index('uri')
        self.assertEqual(kinds[0], 'lock')
        before = self.cloud.events[1:first_write]
        self.assertEqual({n for k, n in before if k == 'manifest'}, {SLOT, OTHER, SETTINGS})
        self.assertEqual(sum(1 for k, _ in before if k == 'atom'), sum(len(f) for f in self.original.values()))
        # after the index update: the container read back (manifest and each atom) before anything else
        after = self.cloud.events[kinds.index('update') + 1:]
        self.assertEqual(after[0], ('manifest', SLOT))
        self.assertEqual(sorted(k for k, _ in after[1:3]), ['atom', 'atom'])
        # the backup made just before the send: complete, checked, the saves as they were in the cloud
        [op] = self.transfers()
        journal = read_json(op / 'journal.json')
        self.assertTrue(journal['cloud_verified'])
        stages = [e['stage'] for e in journal['events']]
        self.assertLess(stages.index('IndependentBackupVerified'), stages.index('BeforeUpdateSavedGame'))
        self.assertIn('CloudReadbackVerified', stages)
        b = backup.verify(op / 'before-upload')
        kept = next(c for c in b['containers'] if c['container']['fileName'] == SLOT)
        self.assertEqual({a['name']: (op / 'before-upload' / a['path']).read_bytes() for a in kept['atoms']},
                         self.original[SLOT])
        # it is one of the backups Restore an older save lists, and Restore backup is offered
        self.assertIn('before-send', [x['kind'] for x in self.c.history()['backups']])
        self.assertTrue(pub['canRestore'])
        self.assertEqual(self.c.dispatch('pgupload', {}),
                         {'stopped': False, 'restoreStopped': False, 'text': '', 'answer': None, 'canRestore': True})
        # sending again with nothing new is refused before any request
        self.cloud.events.clear()
        self.assertEqual(self.refused().code, 'xbox_sent_already')
        self.assertEqual(self.cloud.events, [])
        self.assertNoSecrets()

    def test_unedited_save_is_never_sent(self):
        self.run_flow()
        self.cloud.events.clear()
        with self.assertRaises(app.Fail) as e:
            self.c.dispatch('upload', {})                   # the page's confirmation is required
        self.assertEqual(e.exception.code, 'xbox_confirm_needed')
        self.assertEqual(self.refused().code, 'xbox_no_changes')
        self.assertEqual(self.cloud.events, [])             # not even the lock was asked for
        self.assertEqual(self.transfers(), [])
        # a save put back exactly as downloaded is no edit either
        self.c.dispatch('prepared', {'container': SLOT, 'data': self.raw['SARC0003']})
        self.assertEqual(self.refused().code, 'xbox_no_changes')
        self.assertEqual(self.cloud.events, [])
        self.assertCloudHas(SLOT, self.original[SLOT])
        self.assertNoSecrets()

    def rejected(self, status, xerr, body, code):
        self.run_flow()
        self.edit()
        self.cloud.reject['update'] = (status, xerr, body)
        e = self.refused()
        self.assertEqual(e.code, code)
        # the exact answer: the request, the status, the service's code and words, and XErr
        self.assertIn('UpdateSavedGame: HTTP %d' % status, e.detail)
        # Show details opens with where the send stopped and what became of the cloud save (the page keeps 300 chars)
        self.assertTrue(e.detail.startswith('Pocket Garage: stopped after BeforeUpdateSavedGame (Xbox refused the write'), e.detail)
        self.assertIn('UpdateSavedGame: HTTP %d' % status, e.detail[:300])
        if body.get('code'):
            self.assertIn('service code=' + body['code'], e.detail)
        if body.get('description'):
            self.assertIn(body['description'], e.detail)
        if xerr:
            self.assertIn('XErr ' + xerr, e.detail)
        updates = [n for k, n in self.cloud.events if k == 'update']
        # a refused write is never sent again by itself (the broker's one signed retry of a 403 aside: the first one
        # went without a signature, and Xbox refused both)
        self.assertLessEqual(len(updates), 2 if status == 403 else 1)
        self.assertIsNone(self.cloud.lock)                  # the lock was given back
        self.assertCloudHas(SLOT, self.original[SLOT])      # Xbox refused it: the cloud has the save as it was
        self.assertOthersUntouched()
        stop = self.c.public()['pgUploadStop']
        self.assertEqual(stop['kind'], 'rejected')
        self.assertEqual(stop['answer']['status'], status)
        self.assertEqual(stop['answer']['stage'], 'UpdateSavedGame')
        self.assertEqual(stop['answer']['xerr'], xerr or '')
        self.assertFalse(stop['restoreStopped'])
        self.assertIn('Uploads stopped for this run', stop['text'])
        self.assertIn('HTTP %d' % status, stop['text'])
        self.assertTrue(any('Uploads stopped for this run' in str(x) for x in self.logs))
        # uploads stay stopped for this run, even with the refusal gone: refused before any request is made
        self.cloud.reject.clear()
        self.edit(88.0)
        self.cloud.events.clear()
        again = self.refused()
        self.assertEqual(again.code, 'xbox_uploads_stopped')
        self.assertIn('HTTP %d' % status, again.detail)
        self.assertEqual(self.cloud.events, [])
        state = self.c.dispatch('pgupload', {})
        self.assertTrue(state['stopped'] and not state['restoreStopped'] and state['canRestore'])
        # Restore backup stays as the way back, and checks what it puts back
        self.send('restore')
        self.assertEqual(self.c.public()['transfer']['status'], 'verified')
        self.assertCloudHas(SLOT, self.original[SLOT])
        self.assertEqual(self.refused().code, 'xbox_uploads_stopped')     # still no sends of edits
        self.assertNoSecrets()

    def test_403_with_xerr_stops_uploads(self):
        self.rejected(403, '2148916233', {'code': 'Forbidden', 'description': 'Writes to this title are not allowed'},
                      'xbox_cloud_denied')

    def test_412_conflict_stops_uploads(self):
        self.rejected(412, '2147500037', {'code': 'PreconditionFailed', 'description': 'The ETag does not match'},
                      'xbox_cloud_changed')

    def test_409_conflict_stops_uploads(self):
        self.rejected(409, None, {'code': 'Conflict', 'description': 'The saved game was modified'}, 'xbox_cloud_changed')

    def test_refused_lock_with_an_unusual_status_says_where_and_what(self):
        # Danny's ios.3 send: Xbox answered the lock request with a status errors.classify has no name for, and Show
        # details said only xbox_cloud_failed. Now it names the step, says the cloud save wasn't changed, and quotes
        # Xbox's answer (here an HTML page with no description); the journal keeps that answer too.
        self.run_flow()
        self.edit()
        self.cloud.reject['lock'] = (400, None, b'<html><body><h2>Bad Request - Invalid Header</h2></body></html>')
        e = self.refused()
        self.assertEqual(e.code, 'xbox_cloud_failed')
        self.assertTrue(e.detail.startswith('Pocket Garage: stopped after Preflight (cloud save not changed). '
                                            'AcquireLock: HTTP 400'), e.detail)
        self.assertIn('Bad Request - Invalid Header', e.detail[:300])
        self.assertCloudHas(SLOT, self.original[SLOT])
        [op] = self.transfers()
        journal = read_json(op / 'journal.json')
        self.assertEqual(journal['outcome'], 'not-written')
        mine = journal['pocketGarage']
        self.assertEqual((mine['answer']['stage'], mine['answer']['status']), ('AcquireLock', 400))
        self.assertIn('Invalid Header', mine['answer']['message'])
        self.assertEqual(mine['summary'], e.detail.split(' | ')[0])
        self.assertTrue(any('stopped after Preflight' in str(x) for x in self.logs))
        self.assertNoSecrets()

    def test_refused_restore_stops_restores_too(self):
        self.run_flow()
        self.edit()
        self.cloud.reject['commit'] = (403, '2148916233', {'code': 'Forbidden'})
        self.assertEqual(self.refused().code, 'xbox_cloud_denied')
        self.assertEqual([k for k, _ in self.cloud.writes()].count('update'), 0)   # refused before the index update
        self.assertFalse(self.c.public()['pgUploadStop']['restoreStopped'])
        # nothing was written to the index, so there is no Restore backup; Restore an older save is the way back
        backups = self.c.history()['backups']
        ident = next(b['id'] for b in backups if b['kind'] == 'download')
        self.assertEqual(self.refused('putback', backup=ident, containers=[SLOT]).code, 'xbox_cloud_denied')
        stop = self.c.public()['pgUploadStop']
        self.assertTrue(stop['restoreStopped'])
        self.assertEqual(stop['action'], 'putback')
        self.cloud.reject.clear()
        self.cloud.events.clear()
        for action, body in (('upload', {}), ('putback', {'backup': ident, 'containers': [SLOT]}), ('restore', {})):
            self.assertEqual(self.refused(action, **body).code, 'xbox_uploads_stopped', action)
        self.assertEqual(self.cloud.events, [])
        self.assertCloudHas(SLOT, self.original[SLOT])
        self.assertNoSecrets()

    def test_restore_puts_the_backup_back_and_checks_it(self):
        self.run_flow()
        edited = self.edit()
        self.send()
        self.assertCloudHas(SLOT, {X.BLOB_DATA: edited, X.BLOB_HEADER: X.save_game_header(edited)})
        self.cloud.events.clear()
        self.send('restore')
        pub = self.c.public()
        self.assertEqual(pub['transfer'], dict(pub['transfer'], status='verified', restore=True))
        self.assertCloudHas(SLOT, self.original[SLOT])      # byte for byte what was there before the send
        self.assertOthersUntouched()
        kinds = [k for k, _ in self.cloud.events]
        self.assertLess(kinds.index('atom'), kinds.index('uri'))             # its own fresh backup first
        after = self.cloud.events[kinds.index('update') + 1:]
        self.assertEqual(after[0], ('manifest', SLOT))                       # then read back
        send, restore = self.transfers()
        self.assertEqual(read_json(restore / 'plan.json')['mode'], 'restore')
        self.assertTrue(read_json(restore / 'journal.json')['cloud_verified'])
        backup.verify(restore / 'before-upload')            # the edited saves, kept in case the restore was a mistake
        kinds = [b['kind'] for b in self.c.history()['backups']]
        self.assertIn('before-send', kinds)
        self.assertIn('before-restore', kinds)
        self.assertNoSecrets()

    def test_restore_backup_survives_the_app_closing(self):
        self.run_flow()
        self.edit()
        self.send()
        self.assertTrue((self.tmp / 'xbox-cloud' / 'pg-restore-point.json').is_file())
        # iOS closes the app: a new engine run finds the download read back after the send, and its Restore backup
        self.c.close()
        self.c = controller.Controller(app)
        self.addCleanup(self.c.close)
        self.assertTrue(self.c.public()['canRestore'])
        self.c.dispatch('signin', {})                       # signing in again keeps it, for this account
        self.assertTrue(self.c.public()['canRestore'])
        self.c.dispatch('confirm', {'titleId': D.GTA6_TITLE_ID})
        self.send('restore')
        self.assertEqual(self.c.public()['transfer']['status'], 'verified')
        self.assertCloudHas(SLOT, self.original[SLOT])
        # a new download is a new starting point: no Restore backup for it, as upstream does it
        self.c.dispatch('download', {})
        self.assertFalse(self.c.public()['canRestore'])
        self.c.close()
        self.c = controller.Controller(app)
        self.addCleanup(self.c.close)
        self.assertFalse(self.c.public()['canRestore'])
        self.assertNoSecrets()

    def test_readback_that_differs_is_reported_and_stops_uploads(self):
        self.run_flow()
        self.edit()
        self.cloud.corrupt = True
        e = self.refused()
        self.assertEqual(e.code, 'xbox_readback_failed')
        self.assertIn('Cloud readback differs from the local files', e.detail)
        stop = self.c.public()['pgUploadStop']
        self.assertEqual(stop['kind'], 'readback')
        self.assertTrue(stop['written'])
        self.assertIn('differs from what was sent', stop['text'])
        self.assertIsNone(self.cloud.lock)
        self.assertEqual(self.cloud.unlocks, ['true'])
        self.assertEqual(self.refused().code, 'xbox_uploads_stopped')
        # Restore backup puts the saves from before the send back, and this time they check out
        self.cloud.corrupt = False
        self.send('restore')
        self.assertEqual(self.c.public()['transfer']['status'], 'verified')
        self.assertCloudHas(SLOT, self.original[SLOT])
        self.assertNoSecrets()

    def test_upload_addresses_are_ones_the_broker_lets_through(self):
        self.run_flow()
        self.edit()
        self.send()
        b = ios_auth.IOSBroker.__new__(ios_auth.IOSBroker)
        b.target = {'xuid': D.XUID, 'scid': D.GTA6_SCID, 'pfn': D.GTA6_PFN}
        sent = [(m, u) for m, u, _, _ in self.cloud.calls if urlsplit(u).hostname == 'titlestorage.xboxlive.com']
        self.assertTrue(any(m == 'PUT' for m, _ in sent) and any(m == 'DELETE' for m, _ in sent))
        for method, url in sent:
            self.assertTrue(b.allowed(method, url), (method, url))
        # the upload address went straight to Azure, never through the broker or with a credential
        self.assertFalse(b.allowed('PUT', 'https://%s/saves/x?%s' % (BLOB_HOST, SAS)))
        self.assertNoSecrets()

    def assertNoSecrets(self):
        super().assertNoSecrets()
        sas = SAS.split('sig=')[1]
        for f in self.tmp.rglob('*'):
            if f.is_file():
                self.assertNotIn(sas, f.read_bytes().decode('latin-1'), f)
        for text in [json.dumps(self.c.public()), json.dumps(app.JOB, default=str)] + [str(x) for x in self.logs]:
            self.assertNotIn(sas, text)


if __name__ == '__main__':
    unittest.main()
