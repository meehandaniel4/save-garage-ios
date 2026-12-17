# Pocket Garage - an unofficial, modified iOS version of Save Garage. GNU GPL v3; see LICENSE and NOTICE.
"""ios/PocketGarage/ios-shell.js (injected into the page by the app): the problem cards for the iOS Xbox sign-in's
error codes, and the Sign out of Xbox button. Runs the script in Node with a small stand-in for the page (skipped when
Node isn't installed). Run from the repo root:
    python3 -m unittest discover -s ios/tests -v"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / 'ios' / 'PocketGarage' / 'ios-shell.js'

HARNESS = r'''
const vm = require('node:vm');
const fs = require('node:fs');
const [shellPath, codesJson] = process.argv.slice(2);
const listeners = {};
const added = [];
const row = {children: [], querySelector: () => row.children.find(c => c.dataset.xboxAction === 'signout') || null,
             appendChild: c => { row.children.push(c); added.push(c); return c; }};
const check = {disabled: false, parentElement: row};
const doc = {
  readyState: 'complete',
  documentElement: {classList: {add() {}}},
  body: {nodeType: 1, textContent: ''},
  head: null,
  addEventListener: (type, fn, capture) => { (listeners[type] ||= []).push(fn); },
  querySelector: sel => sel === '[data-sgxb-screen="signin"] .title-card [data-xbox-action="signin"]' ? check : null,
  createElement: tag => ({tagName: tag, dataset: {}, className: '', textContent: ''}),
};
let confirmAnswer = false, asked = 0;
const ctx = {document: doc, URL, Blob, FileReader: class {}, fetch: () => Promise.reject(new Error('offline')), setTimeout,
  HTMLAnchorElement: class { click() {} }, NodeFilter: {SHOW_TEXT: 4},
  MutationObserver: class { observe() {} },
  confirm: () => { asked++; return confirmAnswer; }};
ctx.window = ctx;
ctx.webkit = {messageHandlers: {pocketGarage: {postMessage() {}}}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(shellPath, 'utf8'), ctx);

// the page sets its own problem helper (ui/app.js: window.SGProblem = Object.freeze({...}))
const page = (e, c) => ({pb: true, code: e.code, key: e.code, tone: 'bad', title: 'page title', why: 'page why',
  steps: e.code === 'xbox_game_not_played' && e.hidden ? [['If your Xbox privacy settings hide it', 'x'], 'Open the Xbox app.'] : ['Open the Xbox app.'],
  fix: {xboxAct: 'app', label: 'Open Xbox app'}, help: ['x', 'y'], raw: 'details for ' + e.code, account: e.account});
vm.runInContext('window.SGProblem = Object.freeze({of: PAGE_OF, card: (p, o) => p, show() {}})', Object.assign(ctx, {PAGE_OF: page}));
const P = ctx.window.SGProblem;
const out = {cards: {}, other: null, pbIn: null, retry: null, noRetry: null, hidden: null, button: null, blocked: null, passed: null};
for (const code of JSON.parse(codesJson)) out.cards[code] = P.card({code, account: 'Tester'}, {ctx: {kind: 'xbox', retry: null}});
out.other = P.card({code: 'xbox_cloud_changed'}, {ctx: {kind: 'xbox'}});
out.pbIn = P.card(P.of({code: 'xbox_signin_cancelled'}, {kind: 'xbox'}), {ctx: {kind: 'xbox'}});
out.retry = P.card({code: 'xbox_network'}, {ctx: {kind: 'xbox', retry: ['download', 'Try again']}});
out.noRetry = P.card({code: 'xbox_network'}, {ctx: {kind: 'xbox', retry: null}});
out.hidden = P.card({code: 'xbox_game_not_played', hidden: true}, {ctx: {kind: 'xbox'}}).steps[0];
// Sign out of Xbox: next to Check Xbox account, once; asks first, and a No stops the page's own handler
for (const fn of listeners.DOMContentLoaded || []) fn();
out.button = added.map(b => ({action: b.dataset.xboxAction, text: b.textContent, type: b.type}));
const click = () => { let stopped = false;
  const e = {target: {closest: sel => sel.includes('signout') ? added[0] : null}, preventDefault() {}, stopImmediatePropagation() { stopped = true; }};
  for (const fn of listeners.click) fn(e);
  return stopped; };
confirmAnswer = false; out.blocked = click();
confirmAnswer = true; out.passed = !click();
out.asked = asked;
console.log(JSON.stringify(out));
'''


# Phase 5: the Send to Xbox buttons say experimental, and when POST /api/xbox-cloud/pgupload says uploads are stopped,
# they are turned off and the Send back step shows Xbox's answer. A tiny stand-in DOM: elements found by class or by
# data-xbox-action, as the script asks for them.
UPLOAD_HARNESS = r"""
const vm = require('node:vm');
const fs = require('node:fs');
const [shellPath, answerJson] = process.argv.slice(2);
function el(tag, attrs) {
  const e = {tagName: tag, dataset: {}, className: '', textContent: '', children: [], attrs: {}, disabled: false, title: '',
    parentNode: null, ...attrs};
  e.setAttribute = (k, v) => { e.attrs[k] = v; };
  e.appendChild = c => { c.parentNode = e; e.children.push(c); return c; };
  e.append = (...cs) => cs.forEach(c => e.appendChild(c));
  e.insertBefore = (c, ref) => { c.parentNode = e; const i = e.children.indexOf(ref); e.children.splice(i < 0 ? 0 : i, 0, c); return c; };
  e.remove = () => { const p = e.parentNode; if (p) p.children.splice(p.children.indexOf(e), 1); };
  Object.defineProperty(e, 'firstChild', {get: () => e.children[0] || null});
  e.querySelectorAll = sel => all(e).filter(x => x !== e && matches(x, sel));
  e.querySelector = sel => e.querySelectorAll(sel)[0] || null;
  return e;
}
function all(e) { return [e].concat(...e.children.map(all)); }
function matches(x, sel) {
  return sel.split(',').some(one => {
    one = one.trim();
    let m = one.match(/^\[data-xbox-action="([^"]+)"\]$/);
    if (m) return x.dataset.xboxAction === m[1];
    m = one.match(/^\[data-sgxb-screen="([^"]+)"\]$/);
    if (m) return x.dataset.sgxbScreen === m[1];
    m = one.match(/^\.([\w-]+)$/);
    if (m) return (' ' + x.className + ' ').includes(' ' + m[1] + ' ');
    return false;
  });
}
const body = el('body', {nodeType: 1});
const screen = body.appendChild(el('div', {dataset: {sgxbScreen: 'send'}}));
const panel = screen.appendChild(el('div', {className: 'panel sgxb-send'}));
const send = panel.appendChild(el('button', {dataset: {xboxAction: 'upload'}, textContent: 'Send to Xbox'}));
const restore = panel.appendChild(el('button', {dataset: {xboxAction: 'restore'}, textContent: 'Restore backup'}));
const posted = [];
const doc = {readyState: 'complete', documentElement: {classList: {add() {}}}, body, head: null,
  addEventListener() {}, createElement: tag => el(tag),
  querySelector: sel => body.querySelector(sel), querySelectorAll: sel => body.querySelectorAll(sel)};
let observer = null;
const ctx = {document: doc, URL, Blob, FileReader: class {}, setTimeout, Date, JSON,
  fetch: (url, opts) => { posted.push([url, opts.method]); return Promise.resolve({ok: true, json: () => Promise.resolve(JSON.parse(answerJson))}); },
  HTMLAnchorElement: class { click() {} }, NodeFilter: {SHOW_TEXT: 4},
  MutationObserver: class { constructor(fn) { observer = fn; } observe() {} }, confirm: () => true};
ctx.window = ctx;
ctx.webkit = {messageHandlers: {pocketGarage: {postMessage() {}}}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(shellPath, 'utf8'), ctx);
setTimeout(() => {
  observer && observer([]);
  const box = panel.querySelector('.pg-upload-stop');
  console.log(JSON.stringify({posted, sendText: send.children.map(c => c.textContent).join(''), sendOff: send.disabled,
    restoreOff: restore.disabled, box: box ? box.children.map(c => c.children.length ? c.children[0].textContent : c.textContent) : null,
    first: panel.children[0] === box}));
}, 20);
"""


def run_upload_harness(answer):
    node = shutil.which('node')
    with tempfile.TemporaryDirectory() as d:
        script = Path(d) / 'upload.js'
        script.write_text(UPLOAD_HARNESS, 'utf-8')
        run = subprocess.run([node, str(script), str(SHELL), json.dumps(answer)], capture_output=True, text=True, timeout=60)
    if run.returncode:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)


def ios_codes():
    """Every xbox_* code engine/xbox_cloud/ios_auth.py and ios_patches.py raise."""
    codes = set()
    for f in (ROOT / 'engine/xbox_cloud/ios_auth.py', ROOT / 'ios/PocketGarage/py/ios_patches.py'):
        codes |= set(re.findall(r"'(xbox_[a-z_]+)'", f.read_text('utf-8')))
    return codes


class ShellTest(unittest.TestCase):
    # the codes whose page card reads fine on an iPhone (no Xbox app, PC or Windows in it)
    PAGE_WORDS_OK = {'xbox_service_busy'}
    # codes a request in the middle of a job ends with when the iOS sign-in can't be renewed (errors.classify)
    ALSO = {'xbox_signin_expired', 'xbox_cloud_denied', 'xbox_game_not_played', 'xbox_cloud_failed'}

    @classmethod
    def setUpClass(cls):
        node = shutil.which('node')
        if not node:
            raise unittest.SkipTest('Node is not installed')
        cls.codes = sorted(ios_codes() - cls.PAGE_WORDS_OK | cls.ALSO)
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / 'harness.js'
            script.write_text(HARNESS, 'utf-8')
            run = subprocess.run([node, str(script), str(SHELL), json.dumps(cls.codes)], capture_output=True, text=True,
                                 timeout=60)
        if run.returncode:
            raise AssertionError(run.stderr)
        cls.out = json.loads(run.stdout)

    def test_every_ios_code_has_iphone_words(self):
        self.assertIn('xbox_signin_cancelled', self.codes)
        for code in self.codes:
            card = self.out['cards'][code]
            self.assertNotEqual(card['title'], 'page title', code)
            text = json.dumps([card['title'], card['why'], card['steps']])
            words = r'\bPC\b|Windows|Save Garage' + ('' if code == 'xbox_app_not_found' else '|Xbox app')  # says there's none
            self.assertIsNone(re.search(words, text), code)
            self.assertNotEqual((card.get('fix') or {}).get('xboxAct'), 'app', code)
            self.assertIsNone(card.get('help'), code)
            self.assertEqual(card['raw'], 'details for ' + code)        # Show details stays the page's
            self.assertEqual(card['account'], 'Tester')
        self.assertEqual(self.out['cards']['xbox_signin_code_expired']['fix'], {'xboxAct': 'signin', 'label': 'Check Xbox account'})

    def test_other_codes_keep_the_page_card(self):
        self.assertEqual(self.out['other']['title'], 'page title')
        self.assertEqual(self.out['other']['fix'], {'xboxAct': 'app', 'label': 'Open Xbox app'})
        self.assertEqual(self.out['pbIn']['title'], 'The Xbox sign-in was cancelled')

    def test_try_again_is_the_page_step(self):
        self.assertEqual(self.out['retry']['fix'], {'xboxAct': 'download', 'label': 'Try again'})
        self.assertIsNone(self.out['noRetry']['fix'])
        self.assertTrue(self.out['hidden'][0].startswith('If your Xbox privacy settings'))

    def test_sign_out_button(self):
        self.assertEqual(self.out['button'], [{'action': 'signout', 'text': 'Sign out of Xbox', 'type': 'button'}])
        self.assertTrue(self.out['blocked'])        # No: the page's handler never sees the click
        self.assertTrue(self.out['passed'])         # Yes: it goes on to ui/xbox-download.js, which posts it
        self.assertEqual(self.out['asked'], 2)


class UploadButtonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('node'):
            raise unittest.SkipTest('Node is not installed')

    def test_send_says_experimental_and_runs_while_uploads_are_allowed(self):
        out = run_upload_harness({'stopped': False, 'restoreStopped': False, 'text': '', 'answer': None, 'canRestore': True})
        self.assertEqual(out['posted'], [['/api/xbox-cloud/pgupload', 'POST']])
        self.assertEqual(out['sendText'], ' (experimental)')
        self.assertFalse(out['sendOff'])
        self.assertFalse(out['restoreOff'])
        self.assertIsNone(out['box'])

    def test_stopped_uploads_turn_send_off_and_show_xbox_answer(self):
        text = 'Uploads stopped for this run: Xbox Live refused an upload: UpdateSavedGame: HTTP 403, XErr 2148916233.'
        out = run_upload_harness({'stopped': True, 'restoreStopped': False, 'text': text, 'answer': {'status': 403},
                                  'canRestore': True})
        self.assertTrue(out['sendOff'])
        self.assertFalse(out['restoreOff'])                 # Restore backup stays the way back
        self.assertTrue(out['first'])
        self.assertEqual(out['box'][0], 'Uploads to Xbox are stopped for now.')
        self.assertEqual(out['box'][1], text)
        self.assertIn('Restore backup', out['box'][2])
        out = run_upload_harness({'stopped': True, 'restoreStopped': True, 'text': text, 'answer': None, 'canRestore': True})
        self.assertTrue(out['sendOff'] and out['restoreOff'])


if __name__ == '__main__':
    unittest.main()
