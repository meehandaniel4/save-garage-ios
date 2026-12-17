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
})();
