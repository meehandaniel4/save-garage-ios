# Pocket Garage - an unofficial, modified iOS version of Save Garage.
# Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
"""iOS-only adjustments that live outside the engine, so `git merge upstream/main` never conflicts with them.
Each one is small and says why."""
import json
import os
from pathlib import Path
import re
import sys


class _ControllerOs:
    """controller.py's `os`, as seen from inside that module only. Upstream gates the Xbox cloud branch on
    os.name == 'nt' (public()'s 'supported', and two checks in dispatch()), because its only sign-in was the Windows
    Xbox app. On iOS the branch signs in with engine/xbox_cloud/ios_auth.py instead, so that module reads 'nt' there;
    everything else is the real os module. Upstream's own tests swap controller.os the same way."""
    name = 'nt'

    def __getattr__(self, attr):
        if attr == 'startfile':             # no Windows shell here: open_in_file_manager is replaced below
            raise AttributeError(attr)
        return getattr(os, attr)


def xbox_on_ios():
    return sys.platform == 'ios' or os.environ.get('PG_FORCE_IOS_XBOX') == '1'


def _open_in_files(path):
    """controller.open_in_file_manager on iOS: the Files app at the folder (app.SHELL_OPEN, set by pg_boot.py)."""
    opener = getattr(sys.modules.get('app'), 'SHELL_OPEN', None)
    if opener is None:
        raise OSError('no folder opener on this device')
    opener(path)


def patch_xbox():
    """Phase 3: the Xbox cloud branch signs in with Microsoft's device-code flow (ios_auth) instead of the Windows
    Xbox app broker. transport.py, storage.py, discovery.py and controller.py run unchanged."""
    from xbox_cloud import controller, ios_auth, native_bridge

    controller.os = _ControllerOs()
    controller.open_in_file_manager = _open_in_files

    def broker_for(self, target=None):
        return ios_auth.start(target, data_dir=self.root, log=self.app.log, cancel=getattr(self.app, 'CANCEL', None))

    def ask_backup_dir(self):
        # no folder picker on iOS: Back up puts the copy in the app's own Documents (Files > Pocket Garage)
        folder = self.app.DATA / 'xbox-cloud' / 'backups'
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    original_dispatch = controller.Controller.dispatch

    def dispatch(self, action, body):
        if action == 'app':                 # "Open Xbox app": there is none to open on iOS
            raise self.app.Fail('xbox_app_not_found', 'There is no Xbox app on iOS: Pocket Garage signs in with a '
                                                      'Microsoft code instead')
        if action == 'signout':             # Pocket Garage only: forget the Xbox sign-in kept in the Keychain
            with self.app.LOCK:
                if self.app.JOB.get('status') == 'running' and str(self.app.JOB.get('kind', '')).startswith('xbox-'):
                    raise self.app.Fail('busy')
                self.close()
                self.identity = self.target = None
                self.games = []
                ios_auth.forget()
            return {'signedOut': True}
        return original_dispatch(self, action, body)

    controller.Controller.broker_for = broker_for
    controller.Controller._ask_backup_dir = ask_backup_dir
    controller.Controller.dispatch = dispatch
    # a failed Xbox job's log line asks Windows whether Save Garage runs as administrator; say what runs here instead
    native_bridge.admin_line = lambda broker=None: 'Pocket Garage on iOS: Microsoft device-code sign-in'


# ------------------------------------------------------------------------------------------ Phase 5: upload --
# Upstream's send (controller.upload -> uploads.prepare/execute) already takes the cloud's lock, makes a fresh backup of
# every container (transfers/<id>/before-upload, checked with backup.verify) before it writes anything, sends only the
# files of the edited saves, and reads the save back afterwards, byte for byte. Restore backup and Restore an older save
# put a backup back the same way. What Danny's rules add on iOS lives here:
# - a refused upload stops uploads for the rest of this app run (the latch below): nothing tries the upload again by
#   itself, and the next Send to Xbox is refused until Pocket Garage is opened again. A restore stays possible as the
#   way back, unless the refused upload was itself a restore;
# - the exact answer Xbox gave (the stage, HTTP status, service code, XErr and the service's own words; never a token)
#   is kept, logged and shown;
# - a read-back that differs is its own error (xbox_readback_failed), not a generic xbox_cloud_failed;
# - Restore backup survives iOS closing the app: the last send's backup is remembered in pg-restore-point.json.

UPLOAD_ACTIONS = ('upload', 'restore', 'putback')
STOPPED = 'xbox_uploads_stopped'
READBACK = ('Cloud readback differs from the local files', 'Cloud reference verification failed')
_WORD = re.compile(r'[A-Za-z0-9_.:-]{1,40}')
RESTORE_FILE = 'pg-restore-point.json'


def _word(value):
    value = str(value or '').strip()
    return value if _WORD.fullmatch(value) else ''


def _clean(text, limit=300):
    """Text that goes to the page, the log and the latch: no URL and nothing long and opaque (a token or a signature)."""
    text = re.sub(r'https?://\S+', '[address]', str(text or ''))
    text = re.sub(r'[A-Za-z0-9_+/=.-]{40,}', '[redacted]', text)
    return text[:limit]


def body_hint(content, limit=200):
    """The first words of an answer's body that refused a request, for Show details and the journal when the answer has
    no description: nothing that reads like a credential, no address, nothing long and opaque."""
    try:
        text = bytes(content or b'')[:2000].decode('utf-8', 'replace')
    except Exception:
        return ''
    text = re.sub(r'<[^>]{0,200}>', ' ', text)              # an HTML error page: its words only
    text = re.sub(r'\s+', ' ', text).strip()
    if re.search(r'(?i)token|cookie|secret|password|ticket|signature|private.?key|bearer|authorization', text):
        return '[authentication details omitted]'
    return _clean(text, limit)


def _chain(exc):
    seen = []
    while exc is not None and exc not in seen and len(seen) < 8:
        seen.append(exc)
        exc = exc.__cause__ or exc.__context__
    return seen


def service_answer(exc):
    """{'stage', 'status', 'serviceCode', 'xerr', 'message'} of the Xbox Live answer that refused a request, or None."""
    from xbox_cloud import transport
    for e in _chain(exc):
        if isinstance(e, transport.ServiceError):
            return {'stage': _word(e.stage), 'status': int(e.status), 'serviceCode': _word(e.code),
                    'xerr': _word(getattr(e, 'xerr', '')), 'blobError': _word(getattr(e, 'ms_error', '')),
                    'message': _clean(e.description or '') or _clean(getattr(e, 'pg_body', '') or '', 200)}
    return None


def answer_text(a):
    parts = ['%s: HTTP %s' % (a.get('stage') or 'request', a.get('status'))]
    if a.get('serviceCode'):
        parts.append('service code ' + a['serviceCode'])
    if a.get('xerr'):
        parts.append('XErr ' + a['xerr'])
    if a.get('blobError') and a.get('blobError') != a.get('serviceCode'):
        parts.append('storage error ' + a['blobError'])
    if a.get('message'):
        parts.append('"%s"' % a['message'])
    return ', '.join(parts)


def stop_text(stop):
    what = {'upload': 'an upload', 'restore': 'a restore', 'putback': 'a restore of an older save'}.get(stop['action'], 'an upload')
    if stop['kind'] == 'rejected':
        head = 'Xbox Live refused %s: %s' % (what, answer_text(stop['answer']))
    elif stop['kind'] == 'readback':
        head = 'the save read back after %s differs from what was sent (%s)' % (what, stop['detail'])
    else:
        head = '%s stopped after the save index update was sent, so the cloud may hold part of it (%s)' % (what, stop['detail'])
    return ('Uploads stopped for this run: %s. Nothing is retried by itself. Restore backup puts the backup made just '
            'before it back%s; close and reopen Pocket Garage to try uploading again.'
            % (head, '' if not stop['restoreStopped'] else ' once Pocket Garage is opened again'))


def failure_summary(exc, journal):
    """One line for Show details on any failed send or restore, first in the detail (the page keeps 300 characters):
    the step it stopped at (the transfer journal), whether the cloud save was written, Xbox's answer or the error."""
    events = [e.get('stage') for e in (journal or {}).get('events') or [] if isinstance(e, dict)]
    steps = [x for x in events if x not in ('Failed', 'ReleaseLock', 'ReleaseLockFailed')]
    outcome = (journal or {}).get('outcome') or ''
    cloud = {'not-written': 'cloud save not changed', 'partial-or-uncertain': 'cloud save may be partly written',
             'verified': 'cloud save written and checked'}.get(outcome, 'cloud save state unknown')
    a = service_answer(exc)
    if a and 400 <= a['status'] < 500 and outcome == 'partial-or-uncertain':
        cloud = 'Xbox refused the write, so the cloud save itself was not changed'
    said = answer_text(a) if a else '%s: %s' % (type(exc).__name__, _clean(str(exc), 160) or 'no message')
    return 'Pocket Garage: stopped after %s (%s). %s' % (_word(steps[-1]) if steps else 'the start', cloud, said)


def patch_upload():
    from xbox_cloud import backup, controller, errors, transport
    from xbox_cloud.common import now, read_json, write_json

    # The XErr header (and Azure's x-ms-error-code) of the answer that refused a request: transport.error_code keeps
    # only one code, the body's when it has one, so XErr is noted from the last answer here and put on the ServiceError.
    send = transport.Transport._send
    request = transport.Transport.request

    def _send(self, method, url, headers, body, refresh=False, fresh=False):
        r = send(self, method, url, headers, body, refresh=refresh, fresh=fresh)
        self._pg_answer = {'xerr': r.headers.get('x-err'), 'ms': r.headers.get('x-ms-error-code'),
                           'body': body_hint(r.content) if r.status_code >= 400 else ''}
        return r

    def _request(self, method, url, **kwargs):
        self._pg_answer = {}
        try:
            return request(self, method, url, **kwargs)
        except transport.ServiceError as e:
            answer = getattr(self, '_pg_answer', None) or {}
            e.xerr, e.ms_error = _word(answer.get('xerr')), _word(answer.get('ms'))
            e.pg_body = answer.get('body') or ''
            raise

    transport.Transport._send = _send
    transport.Transport.request = _request

    classify = errors.classify

    def _classify(exc):
        code, detail = classify(exc)
        if code == STOPPED:
            return code, detail
        if any(t in str(exc) for t in READBACK):
            return 'xbox_readback_failed', str(exc)
        a = service_answer(exc)
        if a and a['xerr'] and ('XErr ' + a['xerr']) not in (detail or ''):
            detail = '%s; XErr %s' % (detail, a['xerr'])
        summary = getattr(exc, 'pg_summary', '')
        if summary:                             # Show details on iOS always says where a send stopped and what Xbox said
            detail = summary + (' | ' + detail if detail else '')
        return code, detail

    errors.classify = _classify

    def stop_for(self, exc, action):
        """The latch for a failed upload, or None when it doesn't stop uploads (refused here before anything was sent,
        a network failure before the index update, nothing to send)."""
        text = str(exc)
        stop = {'at': now(), 'action': action, 'restoreStopped': action != 'upload', 'answer': None, 'detail': ''}
        a = service_answer(exc)
        journal = {}
        try:
            journal = read_json(self.root / 'transfers' / self.transfer['id'] / 'journal.json')
        except Exception:
            pass
        if a:
            stop.update(kind='rejected', answer=a)
        elif any(t in text for t in READBACK):
            stop.update(kind='readback', detail=_clean(text))
        elif journal.get('outcome') == 'partial-or-uncertain':
            stop.update(kind='uncertain', detail=_clean(getattr(exc, 'detail', None) or text or type(exc).__name__))
        else:
            return None
        stop['written'] = bool(journal.get('containers'))
        before = journal.get('before')
        stop['backup'] = before if before and Path(before, 'backup.json').is_file() else None
        stop['text'] = stop_text(stop)
        return stop

    def refuse_if_stopped(self, action):
        stop = getattr(self, '_pg_upload_stop', None)
        if stop and (action == 'upload' or stop['restoreStopped']):
            return stop['text']
        return None

    upload = controller.Controller.upload

    def _upload(self, restore=False, point=None):
        action = 'putback' if point else 'restore' if restore else 'upload'
        refused = refuse_if_stopped(self, action)
        if refused:
            raise errors.CodedError(STOPPED, refused)
        try:
            return upload(self, restore, point)
        except Exception as exc:
            try:
                journal = read_json(self.root / 'transfers' / self.transfer['id'] / 'journal.json') if self.transfer else {}
            except Exception:
                journal = {}
            try:
                exc.pg_summary = failure_summary(exc, journal)
                self.app.log(exc.pg_summary)
            except Exception:
                pass
            try:    # the journal keeps Xbox's answer too (upstream keeps only the error's type), for a journal sent in
                if journal and self.transfer:
                    journal['pocketGarage'] = {'summary': getattr(exc, 'pg_summary', ''), 'answer': service_answer(exc),
                                               'error': type(exc).__name__}
                    write_json(self.root / 'transfers' / self.transfer['id'] / 'journal.json', journal)
            except Exception:
                pass
            stop = stop_for(self, exc, action)
            if stop:
                self._pg_upload_stop = stop
                try:
                    self.app.log('Pocket Garage: ' + stop['text'])
                except Exception:
                    pass
            raise
        finally:
            remember_restore_point(self)

    def remember_restore_point(self):
        """Restore backup's backup (the last send's before-upload), kept for the download it belongs to, so the button
        is still there after iOS closed the app. Only paths inside xbox-cloud are written; never anything secret."""
        try:
            path = self.root / RESTORE_FILE
            if not (self.restore_point and self.batch):
                return
            before, selected = self.restore_point
            record = {'download': self.batch.name, 'before': str(Path(before).resolve().relative_to(self.root.resolve())),
                      'selected': list(selected), 'xuid': str((self.identity or {}).get('xuid') or self.note_owner() or '')}
            path.write_text(json.dumps(record), 'utf-8')
        except Exception:
            pass

    restore_last = controller.Controller.restore_last

    def _restore_last(self, xuid=None):
        restore_last(self, xuid)
        try:
            if self.batch is None or self.restore_point is not None:
                return
            record = read_json(self.root / RESTORE_FILE)
            before = (self.root / record['before']).resolve()
            before.relative_to((self.root / 'transfers').resolve())
            if record.get('download') != self.batch.name or str(record.get('xuid') or '') != str(self.note_owner() or ''):
                return
            names = [n for n in record.get('selected') or [] if isinstance(n, str)]
            b = backup.verify(before)
            if names and all(any(c['container']['fileName'] == n for c in b['containers']) for n in names):
                self.restore_point = (before, names)
        except Exception:
            pass

    public = controller.Controller.public

    def _public(self):
        out = public(self)
        stop = getattr(self, '_pg_upload_stop', None)
        out['pgUploadStop'] = None if not stop else {k: stop[k] for k in ('at', 'action', 'kind', 'restoreStopped', 'written', 'text', 'answer')}
        return out

    dispatch = controller.Controller.dispatch

    def _dispatch(self, action, body):
        if action == 'pgupload':                # Pocket Garage's page script: is uploading stopped (read only)
            with self.app.LOCK:
                stop = getattr(self, '_pg_upload_stop', None)
                return {'stopped': bool(stop), 'restoreStopped': bool(stop and stop['restoreStopped']),
                        'text': stop['text'] if stop else '', 'answer': stop['answer'] if stop else None,
                        'canRestore': self.restore_point is not None}
        if action in UPLOAD_ACTIONS:
            refused = refuse_if_stopped(self, 'restore' if action == 'restore' else action)
            if refused:
                raise self.app.Fail(STOPPED, refused)
        return dispatch(self, action, body)

    controller.Controller.upload = _upload
    controller.Controller.restore_last = _restore_last
    controller.Controller.public = _public
    controller.Controller.dispatch = _dispatch


def targets():
    """Every (object, attribute) apply() replaces, so a test can put them back afterwards."""
    from xbox_cloud import controller, errors, ios_auth, native_bridge, transport
    C = controller.Controller
    return [(controller, 'os'), (controller, 'open_in_file_manager'), (C, 'broker_for'), (C, '_ask_backup_dir'),
            (C, 'dispatch'), (C, 'upload'), (C, 'restore_last'), (C, 'public'), (native_bridge, 'admin_line'),
            (ios_auth, 'PROMPT'), (errors, 'classify'), (transport.Transport, '_send'), (transport.Transport, 'request')]


def apply():
    if xbox_on_ios():
        patch_xbox()
        patch_upload()


def mirror_job_log(app):
    """POCKET GARAGE: every line of a job's log also goes to stdout (Documents/Logs/engine.log), so what a job did is still
    on the phone after the app closes: on its own the engine keeps a job's log in memory only. Scrubbed as the job log
    is, and with addresses and long opaque strings (tokens, signatures) taken out."""
    orig = app.log
    if getattr(orig, 'pg_mirror', False):
        return
    def log(msg):
        orig(msg)
        try:
            print('[job %s] %s' % (app.JOB.get('kind') or '', _clean(app.scrub(msg), 600)), flush=True)
        except Exception:
            pass
    log.pg_mirror = True
    app.log = log
