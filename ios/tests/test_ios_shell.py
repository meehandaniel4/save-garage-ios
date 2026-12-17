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
  documentElement: {classList: {add() {}, contains: () => false, toggle() {}}},
  body: {nodeType: 1, textContent: ''},
  head: null,
  addEventListener: (type, fn, capture) => { (listeners[type] ||= []).push(fn); },
  querySelector: sel => sel === '[data-sgxb-screen="signin"] .title-card [data-xbox-action="signin"]' ? check : null,
  querySelectorAll: () => [],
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
const doc = {readyState: 'complete', documentElement: {classList: {add() {}, contains: () => false, toggle() {}}}, body, head: null,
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



# No PS5 on iPhone yet, and the CI screenshot tour. A small stand-in DOM with a selector engine for what ios-shell.js asks
# (tags, #id, .class, [attr], [attr="value"], descendants, lists), built like the page's own markup for these screens.
PAGE_HARNESS = r"""
const vm = require('node:vm');
const fs = require('node:fs');
const [shellPath, scenario] = process.argv.slice(2);
const camel = k => k.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const kebab = k => k.replace(/[A-Z]/g, c => '-' + c.toLowerCase());
function text(v) { return {nodeType: 3, nodeValue: v, parentNode: null, get textContent() { return this.nodeValue; }}; }
const clicks = [];
function el(tag, attrs = {}, ...kids) {
  const e = {nodeType: 1, tagName: tag.toUpperCase(), attrs: {}, children: [], parentNode: null, checked: false, open: false,
    disabled: false, value: ''};
  e.getAttribute = k => k in e.attrs ? e.attrs[k] : null;
  e.hasAttribute = k => k in e.attrs;
  e.setAttribute = (k, v) => { e.attrs[k] = String(v); if (k === 'value') e.value = String(v); };
  e.removeAttribute = k => { delete e.attrs[k]; };
  e.dataset = new Proxy({}, {get: (_, k) => e.getAttribute('data-' + kebab(String(k))) ?? undefined,
    set: (_, k, v) => { e.setAttribute('data-' + kebab(String(k)), v); return true; }});
  const cls = () => (e.attrs.class || '').split(/\s+/).filter(Boolean);
  e.classList = {contains: c => cls().includes(c), add: c => { if (!cls().includes(c)) e.attrs.class = cls().concat(c).join(' '); },
    remove: c => { e.attrs.class = cls().filter(x => x !== c).join(' '); },
    toggle: (c, on) => { on = on === undefined ? !cls().includes(c) : on; on ? e.classList.add(c) : e.classList.remove(c); return on; }};
  Object.defineProperty(e, 'className', {get: () => e.attrs.class || '', set: v => { e.attrs.class = v; }});
  Object.defineProperty(e, 'id', {get: () => e.attrs.id || ''});
  Object.defineProperty(e, 'textContent', {get: () => e.children.map(c => c.textContent).join(''),
    set: v => { e.children = []; e.appendChild(text(String(v))); }});
  Object.defineProperty(e, 'firstChild', {get: () => e.children[0] || null});
  Object.defineProperty(e, 'parentElement', {get: () => e.parentNode && e.parentNode.nodeType === 1 ? e.parentNode : null});
  e.appendChild = c => { c.parentNode = e; e.children.push(c); return c; };
  e.append = (...cs) => cs.forEach(c => e.appendChild(typeof c === 'string' ? text(c) : c));
  e.insertBefore = (c, ref) => { c.parentNode = e; const i = e.children.indexOf(ref); e.children.splice(i < 0 ? 0 : i, 0, c); return c; };
  e.remove = () => { const p = e.parentNode; if (p) p.children.splice(p.children.indexOf(e), 1); };
  e.matches = sel => matches(e, sel);
  e.closest = sel => { for (let x = e; x && x.nodeType === 1; x = x.parentNode) if (matches(x, sel)) return x; return null; };
  e.querySelectorAll = sel => elements(e).filter(x => x !== e && matches(x, sel));
  e.querySelector = sel => e.querySelectorAll(sel)[0] || null;
  e.scrollIntoView = () => {};
  e.click = () => { clicks.push(e.attrs.id || e.attrs['data-view'] || e.attrs['data-xbox-action'] || e.tagName); };
  e.close = () => { e.open = false; };
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'checked') e.checked = v; else e.setAttribute(k, v === true ? '' : v);
  }
  e.append(...kids);
  return e;
}
const elements = e => [e].concat(...e.children.filter(c => c.nodeType === 1).map(elements));
function one(x, part) {
  const re = /^([a-z0-9]+)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/g;
  let m, at = 0;
  while ((m = re.exec(part)) && m.index === at) {
    at = re.lastIndex;
    if (m[1] && x.tagName !== m[1].toUpperCase()) return false;
    if (m[2] && x.getAttribute('id') !== m[2]) return false;
    if (m[3] && !x.classList.contains(m[3])) return false;
    if (m[4] && (m[5] === undefined ? !x.hasAttribute(m[4]) : x.getAttribute(m[4]) !== m[5])) return false;
  }
  if (at !== part.length) throw new Error('stand-in DOM: selector not handled: ' + part);
  return true;
}
function matches(x, sel) {
  return sel.split(',').some(alt => {
    const parts = alt.trim().split(/\s+/);
    if (!one(x, parts[parts.length - 1])) return false;
    let i = parts.length - 2;
    for (let p = x.parentNode; p && p.nodeType === 1 && i >= 0; p = p.parentNode) if (one(p, parts[i])) i--;
    return i < 0;
  });
}

const store = {'save-garage-platform': 'playstation'};
const status = el('div', {id: 'status', class: 'status'},
  el('span', {class: 'pill'}, el('span', {class: 'dot'}), 'No PS5 selected'),
  el('span', {class: 'pill'}, el('span', {class: 'dot wait'}), 'Checking the decryption service'),
  el('button', {class: 'pill pill-btn', 'data-act': 'go', 'data-view': 'signin'}, 'Not signed in to GarlicSaves'));
const ol = el('ol', {class: 'steps'}, el('li', {}, el('button', {class: 'step current', 'data-act': 'go', 'data-view': 'connect'}, 'Connect')));
const plat = el('div', {class: 'sgpm', 'data-sgpm-screen': 'platform'},
  el('section', {class: 'title-card st3-head'}, el('h1', {}, 'Choose your console'),
    el('p', {}, 'Save Garage edits GTA VI story saves from a PS5. On Windows it can also try an Xbox Series console, through your Xbox cloud saves.')),
  el('div', {class: 'sgpm-platforms'},
    el('button', {class: 'sgpm-choice', 'data-sgpm-choice': 'playstation'}, el('span', {class: 'sgpm-name'}, 'PS5')),
    el('button', {class: 'sgpm-choice', 'data-sgpm-choice': 'xbox'}, el('span', {class: 'sgpm-name'}, 'Xbox Series X|S'),
      el('span', {class: 'sgpm-note'}, 'Through the Xbox app on this PC and your Xbox cloud saves.'))),
  el('div', {class: 'sgpm-other'}, el('button', {class: 'sgpm-choice sgpm-local', 'data-act': 'open-local-pick'},
    el('span', {class: 'sgpm-name'}, 'Open a save file from this computer')),
    el('details', {class: 'other-save', 'data-keep': 'localPick'}, el('summary', {}, 'Open a save on this computer'))));
const ps5 = el('input', {type: 'radio', 'data-plat-dest': 'local', value: 'ps5', checked: true});
const xboxDest = el('input', {type: 'radio', 'data-plat-dest': 'local', value: 'xbox'});
const out = el('div', {class: 'plat-out', 'data-plat-out': 'local'}, el('p', {}, 'PS5 steps'));
const local = el('section', {class: 'panel local-file'}, el('fieldset', {class: 'plat-dest'},
  el('label', {class: 'plat-pick'}, ps5), el('label', {class: 'plat-pick'}, xboxDest)), out,
  el('label', {class: 'btn small file-btn'}, el('span', {}, 'Choose a folder'), el('input', {type: 'file', webkitdirectory: true})),
  el('label', {class: 'btn small file-btn'}, el('span', {}, 'Choose a file'), el('input', {type: 'file', 'data-local-open': true})));
const main = el('main', {id: 'main'}, plat, local, el('button', {class: 'btn', 'data-xbox-action': 'upload'}, 'Send to Xbox'));
const body = el('body', {},
  el('header', {class: 'mast'}, el('a', {class: 'brand'}, el('span', {class: 'brand-sub'}, 'Story saves for GTA VI on PS5')),
    el('div', {class: 'mast-side'}, status, el('button', {class: 'mast-pill', id: 'find-pill'}, 'Find')),
    el('nav', {class: 'route', id: 'route'}, ol)),
  main,
  el('footer', {class: 'foot'}, el('p', {class: 'credit'}, el('button', {class: 'link', 'data-act': 'go', 'data-view': 'credits'}, 'Credits')),
    el('span', {id: 'connection-note'}, 'Runs on your own computer. Your PS5 talks to it over your home network.')));
const root = el('html', {}, body);
const listeners = {}, observers = [], posted = [], queue = [], platforms = [];
const doc = {readyState: 'complete', documentElement: root, body, head: null,
  addEventListener: (t, fn) => { (listeners[t] ||= []).push(fn); },
  createElement: tag => el(tag), querySelector: s => root.querySelector(s), querySelectorAll: s => root.querySelectorAll(s),
  createTreeWalker: r => { const all = [], walk = n => n.nodeType === 3 ? all.push(n) : n.children.forEach(walk); walk(r);
    let i = 0; return {nextNode: () => all[i++] || null}; }};
const ctx = {document: doc, URL, Blob, FileReader: class {}, Date, JSON, NodeFilter: {SHOW_TEXT: 4},
  fetch: () => new Promise(() => {}), HTMLAnchorElement: class { click() {} },
  MutationObserver: class { constructor(fn) { observers.push(fn); } observe() {} }, confirm: () => false,
  localStorage: {getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = v; }, removeItem: k => { delete store[k]; }},
  setTimeout: fn => { queue.push(fn); }, clearTimeout() {}, scrollTo() {},
  SGPlatformChoice: {selectPlatform: v => platforms.push(v)}};
ctx.window = ctx;
ctx.webkit = {messageHandlers: {pocketGarage: {postMessage: m => posted.push(m)}}};
if (scenario === 'tour') ctx.__pgTour = {every: 3};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(shellPath, 'utf8'), ctx);
const cls = x => x.className;
const result = {store: Object.assign({}, store)};
result.choice = {html: cls(root), pills: status.children.map(cls), h1: plat.querySelector('h1').textContent,
  intro: plat.querySelector('p').textContent, sub: body.querySelector('.brand-sub').textContent,
  xboxNote: plat.querySelector('.sgpm-note').textContent, local: plat.querySelector('.sgpm-local').textContent,
  fold: plat.querySelector('summary').textContent, foot: body.querySelector('#connection-note').textContent,
  ps5Label: cls(ps5.parentNode), xboxLabel: cls(xboxDest.parentNode), out: cls(out),
  folder: body.querySelector('label.btn').className, file: cls(main.querySelectorAll('label.btn')[1])};
// Xbox chosen: the masthead shows the Xbox steps (data-xbox-go) and the Xbox status pill
ol.children = []; ol.appendChild(el('li', {}, el('button', {class: 'step current', 'data-xbox-go': 'connect'}, 'Connect')));
status.children = []; status.appendChild(el('span', {class: 'pill'}, el('span', {class: 'dot ok'}), 'Xbox cloud connected'));
observers.forEach(fn => fn([]));
result.xbox = {html: cls(root), pills: status.children.map(cls)};
// Where you'll play it: Xbox picked, so what PS5 showed goes
ps5.checked = false; xboxDest.checked = true;
(listeners.change || []).forEach(fn => fn({target: xboxDest}));
result.picked = {out: cls(out)};
for (let n = 0; queue.length && n < 500; n++) queue.shift()();
result.tour = posted.filter(m => m.kind === 'log' && /^tour/.test(m.msg)).map(m => m.msg);
result.clicks = clicks;
result.platforms = platforms;
console.log(JSON.stringify(result));
"""


def run_page_harness(scenario=''):
    node = shutil.which('node')
    with tempfile.TemporaryDirectory() as d:
        script = Path(d) / 'page.js'
        script.write_text(PAGE_HARNESS, 'utf-8')
        run = subprocess.run([node, str(script), str(SHELL), scenario], capture_output=True, text=True, timeout=60)
    if run.returncode:
        raise AssertionError(run.stderr)
    return json.loads(run.stdout)


class NoPS5Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('node'):
            raise unittest.SkipTest('Node is not installed')
        cls.out = run_page_harness()

    def test_a_kept_ps5_choice_is_forgotten(self):
        self.assertNotIn('save-garage-platform', self.out['store'])

    def test_ps5_status_pills_and_steps_are_hidden_outside_xbox(self):
        c = self.out['choice']
        self.assertIn('sg-ios', c['html'])
        self.assertNotIn('pg-xbox', c['html'])               # the CSS hides #route: those steps are the PS5's
        self.assertEqual(c['pills'][:2], ['pill pg-ps5', 'pill pg-ps5'])
        x = self.out['xbox']
        self.assertIn('pg-xbox', x['html'])
        self.assertEqual(x['pills'], ['pill'])               # the Xbox pill stays

    def test_ps5_wording_is_replaced(self):
        c = self.out['choice']
        self.assertEqual(c['h1'], 'Where’s your save?')
        self.assertNotIn('PS5', c['intro'] + c['sub'] + c['xboxNote'] + c['foot'])
        self.assertIn('Files', c['intro'])
        self.assertEqual(c['sub'], 'Story saves for GTA VI on Xbox')
        self.assertEqual(c['local'], 'Open a save file')
        self.assertEqual(c['fold'], 'Open a save on this iPhone')
        self.assertEqual(c['foot'], 'Runs on this iPhone.')

    def test_ps5_destination_and_folder_pickers_are_marked(self):
        c = self.out['choice']
        self.assertIn('pg-ps5', c['ps5Label'])
        self.assertNotIn('pg-ps5', c['xboxLabel'])
        self.assertIn('pg-ps5-dest', c['out'])              # PS5 was the one chosen: its steps are hidden
        self.assertNotIn('pg-ps5-dest', self.out['picked']['out'])
        self.assertIn('pg-folder', c['folder'])
        self.assertNotIn('pg-folder', c['file'])

    def test_no_tour_without_the_launch_argument(self):
        self.assertEqual(self.out['tour'], [])
        self.assertEqual(self.out['clicks'], [])

    def test_css_hides_the_ps5_parts(self):
        css = (ROOT / 'ios/PocketGarage/ios-mobile.css').read_text('utf-8')
        rule = re.search(r'/\* PS5-HIDE \*/(.*?)\{\s*display:\s*none\s*!important;\s*\}', css, re.S)
        self.assertIsNotNone(rule)
        for sel in ['[data-sgpm-choice="playstation"]', '.local-picker .send-have', '.enc-pick', 'details.plat-more[data-keep="xboxGuide"]',
                    '#status [data-view="signin"]', '.pg-ps5', '.pg-folder']:
            self.assertIn(sel, rule.group(1))
        self.assertIn('html.sg-ios:not(.pg-xbox) #route', css)

    def test_the_hooks_are_still_in_the_page(self):
        ui = {n: (ROOT / 'ui' / n).read_text('utf-8') for n in ('app.js', 'platform-choice.js', 'xbox-download.js', 'index.html')}
        found = lambda s: any(s in t for t in ui.values())
        for hook in ['data-sgpm-choice="playstation"', 'data-sgpm-choice="xbox"', 'data-sgpm-screen="platform"', 'send-have', 'enc-pick',
                     'data-keep="xboxGuide"', 'data-keep="localPick"', 'data-plat-dest', 'data-plat-out', 'webkitdirectory', 'data-view="signin"',
                     'data-xbox-go', 'id="status"', 'id="route"', 'id="find-pill"', 'data-view="credits"', 'sgxb-about']:
            self.assertTrue(found(hook), hook)
        js = SHELL.read_text('utf-8')
        block = js[js.index('const PS5_WORDS = ['):js.index('const WORDS =')]
        froms = re.findall(r"\[\s*'([^']+)',\s*'", block)
        self.assertGreater(len(froms), 10)
        for sentence in froms:                              # upstream rewording would leave a PS5 sentence on the page
            self.assertTrue(found(sentence), sentence)


class TourTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('node'):
            raise unittest.SkipTest('Node is not installed')
        cls.out = run_page_harness('tour')

    def test_every_stop_is_logged(self):
        names = ['home', 'xbox-card', 'open-a-save', 'xbox-step-1', 'xbox-step-1-more', 'find', 'credits', 'footer']
        self.assertEqual(self.out['tour'][:len(names)], [f'tour stop {i + 1} {n}' + (' (not found)' if n == 'xbox-step-1-more' else '')
                                                         for i, n in enumerate(names)])
        self.assertEqual(self.out['tour'][-1], 'tour done')

    def test_it_presses_only_the_find_and_credits_buttons(self):
        self.assertEqual(self.out['clicks'], ['find-pill', 'credits'])     # never Send to Xbox, a tick box or a sign-in
        self.assertEqual(self.out['platforms'], ['xbox', None])            # picks Xbox to show its first step, then goes back


if __name__ == '__main__':
    unittest.main()
