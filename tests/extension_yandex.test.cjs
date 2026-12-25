// Offline DOM/service-worker integration tests; no browser profile or cookies.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const extension = path.join(__dirname, '..', 'browser-extension');
const content = fs.readFileSync(path.join(extension, 'content-yandex-music.js'), 'utf8');
const background = fs.readFileSync(path.join(extension, 'background.js'), 'utf8');
const manifest = JSON.parse(fs.readFileSync(path.join(extension, 'manifest.json'), 'utf8'));

function fixture(url = 'https://music.yandex.ru/home') {
  const observers = [], frames = [], intervals = [], messages = [], listeners = [];
  function matches(node, selector) {
    return selector.split(',').some((s) => {
      s = s.trim();
      // Match descendant selectors against the actual ancestor chain.
      const parts = s.split(/\s+(?![^\[]*\])/);
      if (parts.length > 1) {
        if (!matches(node, parts.pop())) return false;
        for (let parent = node.parentElement; parent; parent = parent.parentElement) {
          if (matches(parent, parts.join(' '))) return true;
        }
        return false;
      }
      const tag = s.match(/^[a-z]+/i)?.[0];
      if (tag && tag !== node.tagName) return false;
      if (s.match(/#([\w-]+)/)?.[1] && node.id !== s.match(/#([\w-]+)/)[1]) return false;
      if (s.startsWith('.') && !node.className.split(' ').includes(s.slice(1))) return false;
      for (const m of s.matchAll(/\[([\w-]+)(\*?=)?(?:['"]([^'"]*)['"])?\]/g)) {
        const value = node.getAttribute(m[1]);
        if (value == null || (m[2] === '=' && value !== m[3]) ||
            (m[2] === '*=' && !value.includes(m[3]))) return false;
      }
      return true;
    });
  }
  const mutate = () => observers.forEach((fn) => fn([]));
  class Element {
    constructor(tag) {
      this.tagName = tag; this.children = []; this.attributes = {}; this.style = {};
      this.style.setProperty = (name, value) => { this.style[name] = value; };
      this.dataset = {}; this.events = {}; this.rect = { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 };
    }
    get id() { return this.attributes.id || ''; }
    set id(value) { this.attributes.id = value; }
    get className() { return this.attributes.class || ''; }
    set className(value) { this.attributes.class = value; }
    get isConnected() { return this === document.documentElement || Boolean(this.parentElement?.isConnected); }
    get href() { return this.attributes.href ? new URL(this.attributes.href, url).href : ''; }
    set href(value) { this.attributes.href = value; }
    setAttribute(key, value) { this.attributes[key] = value; }
    getAttribute(key) { return this.attributes[key] ?? null; }
    appendChild(child) {
      if (child.parentElement) child.remove();
      child.parentElement = this; this.children.push(child); mutate(); return child;
    }
    get firstChild() { return this.children[0] || null; }
    insertBefore(child, before) {
      if (child.parentElement) child.remove();
      child.parentElement = this;
      const index = this.children.indexOf(before);
      this.children.splice(index < 0 ? this.children.length : index, 0, child); mutate();
      return child;
    }
    remove() {
      if (this.parentElement) this.parentElement.children = this.parentElement.children.filter((x) => x !== this);
      this.parentElement = null; mutate();
    }
    querySelectorAll(selector) {
      return this.children.flatMap((child) => [
        ...(matches(child, selector) ? [child] : []), ...child.querySelectorAll(selector),
      ]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    contains(node) { return node === this || this.children.some((child) => child.contains(node)); }
    closest(selector) { return matches(this, selector) ? this : this.parentElement?.closest(selector); }
    getBoundingClientRect() { return this.rect; }
    addEventListener(type, callback) { this.events[type] = callback; }
  }
  const document = {
    createElement: (tag) => new Element(tag), addEventListener() {},
    querySelector: (s) => document.documentElement.querySelector(s),
    querySelectorAll: (s) => document.documentElement.querySelectorAll(s),
    getElementById: (id) => document.querySelector(`#${id}`),
  };
  document.documentElement = new Element('html');
  document.body = document.documentElement.appendChild(new Element('body'));
  const chrome = { runtime: {
    onMessage: { addListener: (fn) => listeners.push(fn) },
    sendMessage: async (message) => {
      messages.push(message);
      return message.type === 'tubesave-yandex-current-track' ? { url: null } : { ok: true };
    },
  } };
  const window = { innerWidth: 1200, innerHeight: 800, addEventListener() {}, TubeSaveLaunchProtocol: () => false };
  const context = vm.createContext({
    window, document, chrome, location: new URL(url), console: { ...console, warn() {} }, URL, URLSearchParams,
    MutationObserver: class { constructor(fn) { this.fn = fn; } observe() { observers.push(this.fn); } },
    requestAnimationFrame: (fn) => frames.push(fn), setInterval: (fn) => intervals.push(fn), setTimeout() {},
    getComputedStyle: (el) => el.computedStyle || { display: 'block', flexDirection: 'row' },
  });
  const flush = () => { let n = 0; while (frames.length && n++ < 20) frames.splice(0).forEach((fn) => fn()); assert.ok(n < 20); };
  const run = () => vm.runInContext(content, context);
  const bar = (visible = true, href = '/album/1/track/2') => {
    const node = new Element('div'); node.className = 'VibePlayerBar_root__G3MOe';
    if (visible) node.rect = { left: 0, top: 710, width: 1200, height: 90, right: 1200, bottom: 800 };
    if (href) { const a = new Element('a'); a.href = href; node.appendChild(a); }
    document.body.appendChild(node); return node;
  };
  const click = async (id = 'tubesave-ym-panel') => {
    const btn = document.getElementById(id);
    await btn.events.click({ preventDefault() {}, stopPropagation() {}, currentTarget: btn }); flush();
    return btn;
  };
  return { run, bar, flush, click, document, context, messages, intervals, frames, Element, listeners };
}

test('button remains visible without a player and recovers after SPA removal', () => {
  const f = fixture(); f.run();
  const wrap = () => f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap().style.display, 'flex');
  assert.equal(wrap().style.right, '20px');
  wrap().remove(); f.flush();
  assert.equal(wrap().style.display, 'flex');
  f.run(); f.flush();
  assert.equal(f.document.querySelectorAll('#tubesave-ym-panel-wrap').length, 1);
});

test('visible modern player wins over a stale hidden player and follows track changes', async () => {
  const f = fixture(); f.bar(false, '/track/999'); const bar = f.bar(true); f.run();
  await f.click();
  assert.equal(f.messages.at(-1).url, 'https://music.yandex.ru/album/1/track/2');
  assert.equal(f.messages.at(-1).protocol_fired, false);
  bar.querySelector('a').href = '/album/3?trackId=4';
  await f.click();
  assert.equal(f.messages.at(-1).url, 'https://music.yandex.ru/album/3/track/4');
  assert.equal(f.messages.at(-1).audio_only, true);
});

test('home page never downloads an arbitrary recommendation', async () => {
  const f = fixture(); const a = new f.Element('a'); a.href = '/track/999'; f.document.body.appendChild(a);
  const actions = new f.Element('div'); actions.className = 'd-track__actions'; f.document.body.appendChild(actions);
  f.run(); const btn = await f.click();
  assert.equal(f.document.getElementById('tubesave-ym-btn'), null);
  assert.equal(f.messages.filter((m) => m.type === 'tubesave-download').length, 0);
  assert.match(btn.title, /Не найден текущий трек/);
  assert.equal(btn.disabled, false);
});

test('a hidden player cannot supply a stale track', async () => {
  const f = fixture(); f.bar(false, '/track/999'); f.run(); await f.click();
  assert.equal(f.messages.filter((m) => m.type === 'tubesave-download').length, 0);
});

test('inline track button downloads the viewed track rather than a different playing track', async () => {
  const f = fixture('https://music.yandex.ru/album/5/track/6'); f.bar(true);
  const host = new f.Element('div'); host.className = 'page-track__actions'; f.document.body.appendChild(host);
  f.run(); await f.click('tubesave-ym-btn');
  assert.equal(f.messages.at(-1).url, 'https://music.yandex.ru/album/5/track/6');
});

test('busy SPA mutations are coalesced and removed player leaves a corner button', () => {
  const f = fixture(); const bar = f.bar(true); f.run();
  for (let i = 0; i < 100; i++) f.document.body.appendChild(new f.Element('span'));
  assert.equal(f.frames.length, 1); f.flush();
  bar.remove(); f.flush();
  assert.equal(f.document.getElementById('tubesave-ym-panel-wrap').style.right, '20px');
});

test('Collection button aligns with playback row despite a taller action wrapper', () => {
  const f = fixture('https://music.yandex.ru/collection'); const bar = f.bar(true);
  const wrapper = new f.Element('div');
  wrapper.rect = { left: 1000, top: 666, width: 180, height: 100, right: 1180, bottom: 766 };
  const lyrics = new f.Element('button'); lyrics.setAttribute('aria-label', 'Текст песни');
  lyrics.rect = { left: 1040, top: 666, width: 24, height: 24, right: 1064, bottom: 690 };
  wrapper.appendChild(lyrics); bar.appendChild(wrapper);
  const play = new f.Element('button'); play.setAttribute('aria-label', 'Пауза');
  play.rect = { left: 570, top: 732, width: 44, height: 44, right: 614, bottom: 776 };
  bar.appendChild(play); f.run();
  const wrap = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap.style.top, '736px');
  assert.ok(parseFloat(wrap.style.top) >= bar.rect.top);
  // Reposition when the compact playback bar changes size.
  play.rect = { ...play.rect, top: 726, bottom: 770 };
  f.intervals.forEach((fn) => fn()); f.flush();
  assert.equal(wrap.style.top, '730px');
});

test('right-hand controls use the bar center rather than their own offset', () => {
  const f = fixture('https://music.yandex.ru/collection'); const bar = f.bar(true);
  const lyrics = new f.Element('button'); lyrics.setAttribute('aria-label', 'Текст песни');
  lyrics.rect = { left: 1040, top: 714, width: 24, height: 24, right: 1064, bottom: 738 };
  bar.appendChild(lyrics); f.run();
  const wrap = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap.style.left, '998px');
  assert.equal(wrap.style.top, '737px');
});

test('Collection button is a native flex item under page zoom and transformed ancestors', () => {
  const f = fixture('https://music.yandex.ru/collection'); const bar = f.bar(true);
  const row = new f.Element('div');
  row.rect = { left: 980, top: 710, width: 210, height: 90, right: 1190, bottom: 800 };
  row.computedStyle = { display: 'flex', flexDirection: 'row', transform: 'translateY(-42px)', zoom: '0.9' };
  for (const label of ['Текст песни', 'Очередь']) {
    const btn = new f.Element('button'); btn.setAttribute('aria-label', label); row.appendChild(btn);
  }
  bar.appendChild(row); f.run(); f.flush();
  const wrap = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap.parentElement, row);
  assert.equal(wrap.style.position, 'static');
  assert.equal(wrap.style.top, 'auto');
  assert.equal(wrap.style.alignSelf, 'center');
  assert.equal(wrap.style.transform, 'none');
  assert.equal(f.document.getElementById('tubesave-ym-panel').style.position, 'static');
  row.remove(); f.flush();
  const fallback = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(fallback.parentElement, f.document.documentElement);
  assert.equal(fallback.style.position, 'fixed');
  assert.equal(f.document.querySelectorAll('#tubesave-ym-panel').length, 1);
});

test('player rerender remounts exactly one button into the replacement controls row', () => {
  const f = fixture('https://music.yandex.ru/collection'); const bar = f.bar(true);
  bar.computedStyle = { display: 'flex', flexDirection: 'row' };
  f.run(); f.flush();
  assert.equal(f.document.getElementById('tubesave-ym-panel-wrap').parentElement, bar);
  bar.remove(); f.flush();
  const next = f.bar(true); next.computedStyle = { display: 'flex', flexDirection: 'row' }; f.flush();
  const wrap = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap.parentElement, next);
  assert.equal(f.document.querySelectorAll('#tubesave-ym-panel').length, 1);
});

test('a wider four-pixel progress strip must not be mistaken for the playback bar', async () => {
  const f = fixture('https://music.yandex.ru/collection');
  const bar = f.bar(true); bar.className = 'player-controls';
  bar.rect = { left: 8, top: 710, width: 1184, height: 90, right: 1192, bottom: 800 };
  bar.computedStyle = { display: 'flex', flexDirection: 'row' };
  const progress = new f.Element('div'); progress.className = 'player-controls__progress';
  progress.rect = { left: 0, top: 710, width: 1200, height: 4, right: 1200, bottom: 714 };
  bar.appendChild(progress); f.run(); f.flush();
  const wrap = f.document.getElementById('tubesave-ym-panel-wrap');
  assert.equal(wrap.parentElement, bar);
  assert.equal(wrap.style.position, 'static');
  await f.click();
  assert.equal(f.messages.at(-1).url, 'https://music.yandex.ru/album/1/track/2');
});

function worker() {
  const downloads = [], injections = [], timers = [], handlers = [];
  const event = () => ({ addListener() {} });
  const chrome = {
    runtime: { id: 'test', getManifest: () => manifest, onMessage: { addListener: (fn) => handlers.push(fn) },
      onInstalled: event(), onStartup: event(), reload() { throw Error('Unexpected reload'); } },
    alarms: { create() {}, onAlarm: event() },
    action: { onClicked: event(), async setBadgeText() {}, async setBadgeBackgroundColor() {} },
    tabs: { async query() { return []; } },
    scripting: { async executeScript(options) { injections.push(options); return [{ result: 'https://music.yandex.ru/track/2' }]; } },
  };
  const context = vm.createContext({ chrome, console, URL, URLSearchParams, AbortSignal,
    setTimeout: (fn) => timers.push(fn),
    fetch: async (url, options) => {
      if (url.endsWith('/version')) return { ok: true, json: async () => ({ app_version: '1.5.1' }) };
      if (options?.method === 'POST') downloads.push(url);
      throw Error(`Unexpected request ${url}`);
    },
  });
  vm.runInContext(background, context);
  return { context, downloads, injections, timers, handlers };
}

test('current app and older extension numbers do not cause spurious reinstall/reload', async () => {
  const w = worker();
  vm.runInContext(`fetchUpdateJson = async () => ({app: '1.5.1', extension: '${manifest.version}'});`, w.context);
  const result = await vm.runInContext('checkAndUpdateExtension()', w.context);
  assert.equal(result.update, false); assert.deepEqual(w.downloads, []); assert.equal(w.timers.length, 0);
});

test('CSP-safe player lookup validates sender and executes only in its music tab', async () => {
  const w = worker();
  const result = await w.context.yandexCurrentTrack({ tab: { id: 7, url: 'https://music.yandex.ru/home' }, frameId: 0 });
  assert.equal(result, 'https://music.yandex.ru/track/2');
  assert.equal(w.injections[0].world, 'MAIN');
  assert.equal(w.injections[0].target.tabId, 7);
  assert.equal(await w.context.yandexCurrentTrack({ tab: { id: 8, url: 'https://example.org' } }), null);
  assert.equal(w.injections.length, 1);
});

test('GitHub app release tag is never used as the extension version', async () => {
  const w = worker();
  w.context.fetch = async () => ({ ok: true, json: async () => ({
    tag_name: 'v1.5.1', assets: [{ name: 'TubeSave-Extension.zip', browser_download_url: 'https://example.org/ext.zip' }],
  }) });
  const result = await w.context.fetchLatestReleaseManifest();
  assert.equal(result.app, '1.5.1');
  assert.equal(result.extension, '');
});

test('app release and extension metadata are merged independently', () => {
  const w = worker();
  const result = w.context.newerManifest(
    { app: '1.5.1', extension: '1.4.5', extension_zip: 'extension.zip' },
    { app: '1.5.2', app_zip: 'app.zip', extension: '' });
  assert.equal(result.app, '1.5.2');
  assert.equal(result.extension, '1.4.5');
  assert.equal(result.app_zip, 'app.zip');
  assert.equal(result.extension_zip, 'extension.zip');
});

test('music handoff carries session to the bridge and forces audio mode', async () => {
  const w = worker(); const sent = [];
  w.context.chrome.cookies = { async getAll() { return [
    { name: 'Session_id', value: 'fake-session', domain: '.yandex.ru' },
    { name: 'unneeded', value: 'discard', domain: '.yandex.ru' },
  ]; } };
  w.context.fetch = async (url, options) => {
    sent.push({ url, data: JSON.parse(options.body) });
    return { ok: true, json: async () => ({ ok: true }) };
  };
  await w.context.sendToApp('https://music.yandex.ru/track/2', true, false);
  assert.equal(sent[0].data.audio_only, true);
  assert.equal(sent[0].data.auto_start, true);
  assert.equal(sent[0].data.cookies, 'Session_id=fake-session');
});

test('extension startup injects into already open music tabs', async () => {
  const w = worker();
  w.context.chrome.tabs.query = async () => [{ id: 7 }];
  await w.context.restoreYandexButtons();
  assert.equal(w.injections.at(-1).target.tabId, 7);
  assert.ok(w.injections.at(-1).files.includes('content-yandex-music.js'));
});
