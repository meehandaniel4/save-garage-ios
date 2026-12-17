// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// The iOS equivalent of ui/android-shell.js, injected by the app (WKUserScript) so ui/ stays unchanged. WKWebView
// can't save a file the page offers (a link with a download attribute, often to a blob: URL). Such a link's file is
// read here and handed to the app (window.webkit.messageHandlers.pocketGarage), which opens the share sheet, where
// "Save to Files" keeps it. It also adds the notice the GPL's additional terms (NOTICE, terms 1 and 2) ask of a
// modified version to the page's footer.
(function () {
  'use strict';
  const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.pocketGarage;
  if (!handler || window.__sgIOSShell) return;
  window.__sgIOSShell = true;
  const post = msg => { try { handler.postMessage(msg); } catch (e) { /* the app has gone */ } };
  document.documentElement.classList.add('sg-ios');
  // the phone layout (ios-mobile.css), handed in by the app as window.__pgMobileCSS
  if (typeof window.__pgMobileCSS === 'string') {
    const style = document.createElement('style');
    style.id = 'pg-mobile';
    style.textContent = window.__pgMobileCSS;
    (document.head || document.documentElement).appendChild(style);
  }

  const blobs = new Map();                      // blob: URL -> the Blob it was made from
  const make = URL.createObjectURL.bind(URL);
  URL.createObjectURL = function (obj) {
    const url = make(obj);
    if (obj instanceof Blob) blobs.set(url, obj);
    return url;
  };
  const forget = URL.revokeObjectURL.bind(URL);
  // keep the Blob a moment: pages often revoke right after click(), before the read below has finished
  URL.revokeObjectURL = function (url) { setTimeout(() => blobs.delete(url), 60000); forget(url); };

  function sendBlob(blob, name) {
    const reader = new FileReader();
    reader.onload = () => post({ kind: 'save', name: name, mime: blob.type || 'application/octet-stream',
                                 b64: String(reader.result).split(',')[1] || '' });
    reader.onerror = () => post({ kind: 'saveFailed', name: name });
    reader.readAsDataURL(blob);
  }

  function take(a) {
    const href = a.href || '';
    const name = a.getAttribute('download') || decodeURIComponent(href.split('/').pop().split('?')[0] || '') || 'download';
    if (href.startsWith('blob:') || href.startsWith('data:')) {
      const known = blobs.get(href);
      if (known) sendBlob(known, name);
      else fetch(href).then(r => r.blob()).then(b => sendBlob(b, name), () => post({ kind: 'saveFailed', name: name }));
      return true;
    }
    if (href.startsWith(location.origin + '/')) {
      fetch(href, { credentials: 'same-origin' })
        .then(r => { if (!r.ok) throw new Error(String(r.status)); return r.blob(); })
        .then(b => sendBlob(b, name), () => post({ kind: 'saveFailed', name: name }));
      return true;
    }
    return false;
  }

  document.addEventListener('click', e => {
    const a = e.target && e.target.closest ? e.target.closest('a[download]') : null;
    if (a && take(a)) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (this.hasAttribute('download') && take(this)) return;
    return click.call(this);
  };

  // The notice for a modified version (NOTICE, ADDITIONAL TERMS 1 and 2), in the footer next to Save Garage's own.
  function addNotice() {
    const foot = document.querySelector('footer.foot');
    if (!foot || foot.querySelector('.pg-notice')) return;
    const p = document.createElement('p');
    p.className = 'credit pg-notice';
    p.setAttribute('data-no-i18n', '');
    p.append('Pocket Garage is a modified, unofficial iOS version of Save Garage. It is not the official app, and ' +
             'NotHGM does not make, check or support it. Based on Save Garage by NotHGM (');
    const a = document.createElement('a');
    a.href = 'https://github.com/NotHGM/save-garage';
    a.target = '_blank';
    a.rel = 'noopener';
    a.textContent = 'https://github.com/NotHGM/save-garage';
    p.append(a, '). iOS port source: ');
    const b = document.createElement('a');
    b.href = 'https://github.com/meehandaniel4/save-garage-ios';
    b.target = '_blank';
    b.rel = 'noopener';
    b.textContent = 'github.com/meehandaniel4/save-garage-ios';
    p.append(b, '. Xbox cloud saves on Windows by LotteWS.');
    foot.insertBefore(p, foot.firstChild);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', addNotice);
  else addNotice();

  // Xbox cloud saves on iPhone sign in with a Microsoft code (engine/xbox_cloud/ios_auth.py), not the Windows Xbox app.
  // The page's English text describes the Windows way, so these sentences are swapped for the iPhone way.
  const XBOX_WORDS = [
    ['Experimental, tested by players, Windows only', 'Experimental. On iPhone this uses Pocket Garage’s own sign-in'],
    ['Sign in to the Xbox app on this Windows PC. Your console does not need to be connected to this computer.',
     'Pocket Garage signs in to Xbox with a Microsoft code. Your console doesn’t need to be nearby.'],
    ['Save Garage uses the Xbox app’s own sign-in on this PC to read and replace GTA VI’s cloud saves.',
     'Pocket Garage signs in with a Microsoft code, the way Xbox’s own apps do, to read and replace GTA VI’s cloud saves.'],
    ['No password, token or other game’s saves are read or kept.',
     'No password or other game’s saves are read or kept. The sign-in is kept only in this iPhone’s Keychain.'],
    ['Open the Xbox app to choose or change your account, then check the account here.',
     'Choose Check Xbox account. A code appears: open the sign-in page, enter the code and sign in with the account that plays GTA VI.'],
    ['Check that the Xbox app is signed in to the account you play GTA VI on, then choose Check Xbox account again.',
     'Check that you signed in with the account you play GTA VI on, then choose Check Xbox account again.'],
    ['Check that the Xbox app is signed in, close and reopen Save Garage, then try again. If it fails again, restart the PC.',
     'Close and reopen Pocket Garage, then try again.'],
    ['Downloads you already made stay on this PC.', 'Downloads you already made stay on this iPhone.'],
  ];
  function xboxWords(root) {
    if (!root || (root.nodeType !== 1 && root.nodeType !== 3)) return;
    const text = root.textContent || '';
    if (text.indexOf('Xbox') < 0 && text.indexOf(' PC') < 0) return;
    const walk = root.nodeType === 3 ? [root] : (() => {
      const out = [], w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) out.push(n);
      return out;
    })();
    for (const n of walk) {
      let v = n.nodeValue, changed = false;
      for (const [from, to] of XBOX_WORDS) if (v.indexOf(from) >= 0) { v = v.split(from).join(to); changed = true; }
      if (changed) n.nodeValue = v;
    }
  }
  function watchXbox() {
    xboxWords(document.body);
    new MutationObserver(records => {
      for (const r of records) {
        if (r.type === 'characterData') xboxWords(r.target);
        else for (const n of r.addedNodes) xboxWords(n);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watchXbox);
  else if (document.body) watchXbox();

  // Problem cards for the Xbox sign-in on iPhone. The engine's iOS sign-in (engine/xbox_cloud/ios_auth.py) ends with
  // these codes; the page has no card of its own for most of them, and its cards for the rest tell the player to open the
  // Xbox app on a PC. window.SGProblem (ui/app.js) is wrapped as the page sets it, so ui/xbox-download.js's cards (and any
  // other caller's) use these words for these codes, keeping everything else of the card (Show details, the account).
  const AGAIN = {xboxAct: 'signin', label: 'Check Xbox account'};
  const SIGN_IN = {xbox: 'signin', label: 'Go to Sign in'};
  const CODE_STEPS = ['Choose Check Xbox account. A code appears.',
    ['Open the sign-in page, enter the code and sign in with the Microsoft account you play GTA VI with.',
     'Then come back to Pocket Garage: it carries on by itself.']];
  const CLOCK_STEP = ['Check that this iPhone sets its date and time automatically.', 'Settings, General, Date & Time.'];
  const PRIVACY_STEP = ['If your Xbox privacy settings hide your game history or achievements, Pocket Garage may not find GTA VI. Let others see your game and app history, then choose Check Xbox account again.',
    'On your Xbox: Settings, Account, Privacy & online safety, Xbox privacy.'];
  const IOS_PROBLEMS = {
    xbox_signin_cancelled: {tone: 'warn', title: 'The Xbox sign-in was cancelled',
      why: 'The Microsoft sign-in was cancelled on this iPhone before it finished, so Pocket Garage isn’t signed in to Xbox. Nothing was changed.',
      steps: CODE_STEPS, fix: AGAIN},
    xbox_signin_code_expired: {tone: 'warn', title: 'The sign-in code ran out',
      why: 'Microsoft’s sign-in code only works for a few minutes, and the sign-in wasn’t finished in time. Nothing was changed.',
      steps: ['Choose Check Xbox account to get a new code.', ...CODE_STEPS.slice(1)], fix: AGAIN},
    xbox_signin_declined: {tone: 'warn', title: 'Microsoft didn’t allow the sign-in',
      why: 'The sign-in was declined on Microsoft’s page, or the code wasn’t accepted there. Pocket Garage isn’t signed in to Xbox.',
      steps: ['Choose Check Xbox account to get a new code.', ['Enter the new code exactly as it’s shown.', 'When Microsoft asks whether to let the app sign in, allow it.']], fix: AGAIN},
    xbox_signin_failed: {title: 'Xbox sign-in didn’t work',
      why: 'Microsoft or Xbox Live didn’t finish the sign-in for Pocket Garage. Show details says which step stopped.',
      steps: ['Check that this iPhone is online.', CLOCK_STEP, 'Choose Check Xbox account to sign in again.',
        'If it keeps failing, Xbox Live may be having problems: wait an hour, then try again.'], fix: AGAIN},
    xbox_signin_unavailable: {title: 'Pocket Garage can’t start the Xbox sign-in',
      why: 'A part of Pocket Garage that the Xbox sign-in needs didn’t load, so the sign-in couldn’t start. Nothing was changed.',
      steps: ['Close Pocket Garage fully (swipe it away), then open it again.', 'Try again.',
        'If it still fails, install the newest Pocket Garage release.']},
    xbox_no_profile: {tone: 'warn', title: 'This Microsoft account has no Xbox profile',
      why: 'You signed in with a Microsoft account that has never been used on Xbox, so it has no gamertag and no cloud saves.',
      steps: [['Choose Check Xbox account and sign in with the account you play GTA VI with on your Xbox.',
        'Your Xbox’s settings show which email address that account uses.']], fix: AGAIN},
    xbox_region_unavailable: {tone: 'warn', title: 'Xbox Live isn’t available for this account’s country',
      why: 'Xbox Live says it isn’t available in the country or region this Microsoft account is set to.',
      steps: ['Check that you signed in with the account you play GTA VI with.',
        'If you did, check the country or region of the account on account.microsoft.com.', 'Then choose Check Xbox account again.'], fix: AGAIN},
    xbox_adult_verification: {tone: 'warn', title: 'Xbox needs to check this account’s age',
      why: 'Xbox Live asks this account to confirm its owner’s age before it can be used outside an Xbox.',
      steps: ['Sign in at xbox.com with this account and follow the age check there.', 'Then choose Check Xbox account again.'], fix: AGAIN},
    xbox_child_account: {tone: 'warn', title: 'A parent needs to allow this account',
      why: 'This is a child account, and its family settings don’t let it sign in to apps outside the Xbox yet.',
      steps: ['A parent or guardian allows this account to use Xbox Live in Microsoft Family Safety (family.microsoft.com).',
        'Then choose Check Xbox account again.'], fix: AGAIN},
    // the page's cards for these tell the player to open the Xbox app on a PC
    xbox_signed_out: {tone: 'warn', title: 'The Xbox sign-in ran out',
      why: 'The Xbox sign-in kept on this iPhone ran out, or Microsoft took it back, so Pocket Garage has to sign in again.',
      steps: CODE_STEPS.concat(['Then choose Use this account and try again.']), fix: AGAIN},
    xbox_signin_expired: {tone: 'warn', title: 'The Xbox sign-in couldn’t be renewed',
      why: 'Pocket Garage asked Microsoft to renew the Xbox sign-in kept on this iPhone, and it wasn’t renewed.',
      steps: CODE_STEPS.concat(['Then choose Use this account and try again.']), fix: AGAIN},
    xbox_account_changed: {tone: 'warn', title: 'You signed in with another Xbox account',
      why: 'The Xbox account Pocket Garage is signed in to now isn’t the one you confirmed.',
      steps: ['Go back to Sign in.', 'Choose Check Xbox account and sign in with the account you play GTA VI with.'], fix: SIGN_IN},
    xbox_profile_check_failed: {title: 'Xbox Live didn’t accept the sign-in',
      why: 'Pocket Garage signed in with Microsoft, but Xbox Live’s profile check didn’t accept the sign-in.',
      steps: [CLOCK_STEP, 'Choose Check Xbox account to sign in again.',
        'If it still fails, Xbox Live may be having problems: wait an hour, then try again.'], fix: AGAIN},
    xbox_cloud_denied: {title: 'Xbox said no to this account',
      why: 'Xbox cloud storage refused this account. It may not be the account that plays GTA VI.',
      steps: ['Go back to Sign in.', 'Choose Check Xbox account and sign in with the account that owns and plays GTA VI.'], fix: SIGN_IN},
    xbox_game_not_played: {tone: 'warn', title: 'GTA VI isn’t on this Xbox account',
      why: 'Pocket Garage checked the account you signed in with. It didn’t find GTA VI in the account’s Xbox game history, and Xbox cloud storage has no GTA VI saves for it. Either you signed in with another account than the one you play GTA VI on, or Xbox privacy settings hide this account’s game history.',
      steps: [['Check the account below. It must be the one you play GTA VI on, on your Xbox.', 'Two accounts can have nearly the same gamertag: check every letter and number.'],
        PRIVACY_STEP, 'If it isn’t the right account, choose Check Xbox account and sign in with the right one.',
        'If it is, start GTA VI on your Xbox while online, save once, go to Home and wait a minute, then choose Check Xbox account again.',
        'Downloads you already made stay on this iPhone.'], fix: AGAIN},
    xbox_app_not_found: {tone: 'warn', title: 'There’s no Xbox app on iPhone',
      why: 'Pocket Garage signs in to Xbox with a Microsoft code instead of the Xbox app.', steps: CODE_STEPS, fix: AGAIN},
    xbox_network: {title: 'Can’t reach Xbox',
      why: 'Pocket Garage couldn’t open a connection to Xbox from this iPhone, even after trying again.',
      steps: ['Check that this iPhone is online: open a website in Safari.', 'Turn off a VPN, or try Wi-Fi instead of mobile data (or the other way round).', 'Try again.'], fix: {retry: true}},
    xbox_cloud_timeout: {title: 'Xbox didn’t answer in time',
      why: 'Pocket Garage asked Xbox, and no answer came back in time. The connection is slow or dropping, or Xbox is slow right now.',
      steps: ['Keep Pocket Garage open while it works: iOS pauses it soon after you switch apps.', 'Wait a minute.', 'Try again.'], fix: {retry: true}},
    xbox_cloud_failed: {title: 'The Xbox cloud step didn’t work', why: 'Something went wrong while talking to Xbox cloud storage.',
      steps: ['Close Pocket Garage fully (swipe it away), open it again, then try again.', 'If it fails again, choose Check Xbox account to sign in again.']},
    // Phase 5 (experimental upload, ios_patches.py): a save read back that isn't what was sent, and uploads stopped
    xbox_readback_failed: {title: 'The uploaded save didn’t check out',
      why: 'After sending, Pocket Garage read the save back from Xbox, and it isn’t byte for byte what was sent. Don’t load it on your Xbox yet. Uploads are stopped until you close and reopen Pocket Garage.',
      steps: [['Choose Restore backup to put back the backup made just before this upload.', 'Pocket Garage reads that back too, to check it.'],
        'Then choose Download saves to see what your Xbox cloud holds now.', 'Show details says which check failed.'],
      fix: {xboxAct: 'restore', label: 'Restore backup'}},
    xbox_uploads_stopped: {tone: 'warn', title: 'Uploads to Xbox are stopped for now',
      why: 'Xbox Live refused an upload earlier, or an upload didn’t check out, so Pocket Garage sends nothing more until you close and reopen it. Nothing is tried again by itself. Show details has Xbox’s exact answer.',
      steps: [['If anything was written, choose Restore backup or Restore an older save.', 'Every upload backs up your cloud saves first, and a restore reads them back to check them.'],
        ['Or copy your edited save to your Xbox another way.', 'Save timestamped backup keeps it in Files, On My iPhone, Pocket Garage.'],
        'To try uploading again, close Pocket Garage fully (swipe it away) and open it again.'],
      fix: {xboxAct: 'kept-open', label: 'Restore an older save'}},
  };
  // what the page calls the step to try again (ctx.retry: [action, label]) for fix: {retry: true}, as ui/app.js does
  function iosProblem(p, ctx) {
    const mine = p && IOS_PROBLEMS[p.code];
    if (!mine) return p;
    const out = Object.assign({}, p, {tone: mine.tone || 'bad', title: mine.title, why: mine.why, steps: mine.steps.slice(), fix2: null});
    delete out.help; delete out.guide;
    const retry = ctx && ctx.kind === 'xbox' && ctx.retry;
    out.fix = mine.fix && mine.fix.retry ? (retry ? {xboxAct: retry[0], label: retry[1]} : null) : mine.fix || null;
    // the page puts the privacy step first when the history looked hidden: so does this
    if (p.code === 'xbox_game_not_played' && Array.isArray(p.steps) && Array.isArray(p.steps[0]) && /privacy/i.test(p.steps[0][0]))
      out.steps = [PRIVACY_STEP].concat(out.steps.filter(s => s !== PRIVACY_STEP));
    return out;
  }
  let pageProblem;
  Object.defineProperty(window, 'SGProblem', {configurable: true, enumerable: true,
    get: () => pageProblem,
    set: v => {
      if (!v || typeof v.of !== 'function' || typeof v.card !== 'function') { pageProblem = v; return; }
      const of = (err, ctx) => iosProblem(v.of(err, ctx), ctx);
      pageProblem = Object.freeze(Object.assign({}, v, {of,
        card: (err, opts) => v.card(err && err.pb ? iosProblem(err, opts && opts.ctx) : of(err, opts && opts.ctx), opts)}));
    }});

  // Sign out of Xbox (POST /api/xbox-cloud/signout, ios_patches.py: forgets the sign-in kept in the Keychain). The button
  // sits next to Check Xbox account on the Sign in step; ui/xbox-download.js sends it like its own buttons, after this
  // asks first.
  const SIGN_OUT_ASK = 'Sign out of Xbox on this iPhone? Pocket Garage forgets the Xbox sign-in kept in this iPhone’s ' +
    'Keychain. Downloads you already made stay on this iPhone. To use Xbox cloud saves again, choose Check Xbox account and enter a new code.';
  function addSignOut(root) {
    // the step's own Check Xbox account (a problem card's button of that name is left alone)
    const check = root.querySelector('[data-sgxb-screen="signin"] .title-card [data-xbox-action="signin"]');
    const row = check && check.parentElement;
    if (!row || row.querySelector('[data-xbox-action="signout"]')) return;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn quiet pg-xbox-signout';
    b.dataset.xboxAction = 'signout';
    b.disabled = check.disabled;
    b.textContent = 'Sign out of Xbox';
    row.appendChild(b);
  }
  document.addEventListener('click', e => {       // before ui/xbox-download.js's own handler: registered first
    const b = e.target && e.target.closest ? e.target.closest('[data-xbox-action="signout"]') : null;
    if (b && !b.disabled && !window.confirm(SIGN_OUT_ASK)) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  function watchSignOut() {
    addSignOut(document);
    new MutationObserver(() => addSignOut(document)).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watchSignOut);
  else if (document.body) watchSignOut();

  // Phase 5: sending to Xbox is experimental on iPhone, and the button says so. When Xbox Live refused an upload (or one
  // didn't check out), ios_patches.py stops uploads for the rest of the app's run: POST /api/xbox-cloud/pgupload says
  // so, and the Send back step then shows Xbox's exact answer with the ways back, and its Send to Xbox buttons are
  // turned off (the engine refuses them anyway). Restore backup stays, unless a restore was what Xbox refused.
  const SEND_ACTIONS = ['upload', 'send-edits'];
  const RESTORE_ACTIONS = ['restore', 'put-back'];
  let uploadStop = null, stopAsked = 0, stopBusy = false;
  function askStop() {
    if (stopBusy || Date.now() - stopAsked < 3000 || typeof fetch !== 'function') return;
    stopBusy = true; stopAsked = Date.now();
    fetch('/api/xbox-cloud/pgupload', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}', credentials: 'same-origin'})
      .then(r => r.ok ? r.json() : null)
      .then(s => { const was = JSON.stringify(uploadStop); uploadStop = s && s.stopped ? s : null;
                   if (JSON.stringify(uploadStop) !== was) markUpload(document); }, () => {})
      .finally(() => { stopBusy = false; });
  }
  function markUpload(root) {
    if (!root || typeof root.querySelectorAll !== 'function') return;
    for (const b of root.querySelectorAll(SEND_ACTIONS.map(a => `[data-xbox-action="${a}"]`).join(','))) {
      if (!b.querySelector('.pg-experimental')) {
        const tag = document.createElement('span');
        tag.className = 'pg-experimental';
        tag.textContent = ' (experimental)';
        b.appendChild(tag);
      }
      if (uploadStop) { b.disabled = true; b.title = 'Uploads are stopped until you reopen Pocket Garage'; }
    }
    if (uploadStop && uploadStop.restoreStopped)
      for (const b of root.querySelectorAll(RESTORE_ACTIONS.map(a => `[data-xbox-action="${a}"]`).join(','))) b.disabled = true;
    const panel = root.querySelector('.sgxb-send');
    const old = panel && panel.querySelector('.pg-upload-stop');
    if (old && !uploadStop) old.remove();
    if (panel && uploadStop && !old) {
      const box = document.createElement('div');
      box.className = 'callout danger pg-upload-stop';
      box.setAttribute('role', 'status');
      box.setAttribute('data-no-i18n', '');
      const h = document.createElement('p');
      const strong = document.createElement('strong');
      strong.textContent = 'Uploads to Xbox are stopped for now.';
      h.appendChild(strong);
      const exact = document.createElement('p');
      exact.textContent = uploadStop.text || '';
      const ways = document.createElement('p');
      ways.textContent = uploadStop.restoreStopped
        ? 'Xbox refused a restore. Close Pocket Garage fully and open it again before you restore, or copy your save to your Xbox another way.'
        : 'If anything was written, choose Restore backup or Restore an older save. Or copy your edited save to your Xbox another way (Save timestamped backup keeps it in Files). Close Pocket Garage fully and open it again to try uploading again.';
      box.append(h, exact, ways);
      panel.insertBefore(box, panel.firstChild);
    }
  }
  function watchUpload() {
    const look = () => {
      if (document.querySelector('[data-sgxb-screen="send"]') || document.querySelector('[data-xbox-action="send-edits"]')) askStop();
      markUpload(document);
    };
    look();
    new MutationObserver(look).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watchUpload);
  else if (document.body) watchUpload();
})();
