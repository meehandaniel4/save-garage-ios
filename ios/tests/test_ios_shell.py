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


if __name__ == '__main__':
    unittest.main()
