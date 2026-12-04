'use strict';
const token = document.querySelector('meta[name=csrf-token]').content;
const $ = id => document.getElementById(id);
const STATUS = {powering_on: 'Powering on', running: 'Running', passed: 'Passed', failed: 'Failed', stopped: 'Stopped', error: 'Error'};
// The line break keeps the two halves together in the narrow "Console" box.
const STATE = {running_no_errors: 'Running,\nno errors', running_errors: 'Running,\nerrors found', finished_successfully: 'Completed,\npassed', finished_failed: 'Completed,\nfailed', unknown: 'Screen not recognised'};
const KIND = {periodic: 'Interval', errors: 'First errors', final: 'Final'};
const isActive = test => test.status === 'powering_on' || test.status === 'running';

let overview = null, detail = null, busy = false, timer = null, generation = 0;
let galleryKey = '', viewing = null, editing = null, clockOffset = 0;
// History rows are kept between refreshes, so that expanded ones stay open.
const rows = new Map();
let rowsTest = null;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}
const when = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : '—';
function duration(from, to) {
  const total = Math.max(0, Math.floor((to || Date.now() / 1000) - from));
  const hours = Math.floor(total / 3600), minutes = Math.floor(total % 3600 / 60);
  return hours ? `${hours} h ${minutes} min` : minutes ? `${minutes} min` : `${total} s`;
}
const percent = value => value == null ? '—' : value + '%';
function errorsText(item) {
  if (item.error_count != null && item.error_count > 0) return String(item.error_count);
  if (item.had_errors || item.state === 'running_errors' || item.state === 'finished_failed') return 'Detected';
  return item.error_count === 0 ? '0' : '—';
}
function badge(node, test) {
  const kind = isActive(test) ? 'running' : test.status;
  node.className = 'badge ' + (isActive(test) && test.had_errors ? 'failed' : kind);
  node.textContent = STATUS[test.status] + (isActive(test) && test.had_errors ? ' · errors' : '');
}
const name = test => `Test #${test.id}` + (test.label ? ` · ${test.label}` : '');
const route = () => { const match = location.hash.match(/^#\/test\/(\d+)$/); return match ? Number(match[1]) : null; };

function banner(text) { $('banner').textContent = text; $('banner').hidden = !text; }

async function api(path, options) {
  const response = await fetch(path, {cache: 'no-store', ...options});
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(Error(body.error || `Request failed (${response.status})`), {status: response.status});
  return body;
}

function renderPower(power) {
  $('power').textContent = 'Server power: ' + (power.state || (power.error ? 'unknown' : 'checking…'));
  $('power').title = power.error || '';
  $('power').className = 'power' + (power.state === 'On' ? ' good' : power.state || power.error ? ' bad' : '');
}

// Time left until a moment on the server's clock, which may differ from this one.
function countdown(until, test, busyText) {
  const left = Math.ceil(until - (Date.now() / 1000 + clockOffset));
  if (left <= 0) return test.message ? 'Waiting for console' : busyText;
  const hours = Math.floor(left / 3600), minutes = Math.floor(left % 3600 / 60);
  const pad = value => String(value).padStart(2, '0');
  return (hours ? `${hours}:${pad(minutes)}` : minutes) + ':' + pad(left % 60);
}

function screenshotCountdown(test) {
  return test.next_snapshot_at ? countdown(test.next_snapshot_at, test, 'Capturing…') : 'With first capture';
}

function liveCountdown(test) {
  if (!test.last_capture_at) return test.message ? 'Waiting for console' : 'Connecting…';
  // The next image is due one interval after the last, or sooner if a screenshot is due first.
  const next = Math.min(test.last_capture_at + overview.interval, test.next_snapshot_at || Infinity);
  return countdown(next, test, 'Updating…');
}

const COUNTDOWNS = [['live-countdown', 'Live view refresh', liveCountdown], ['countdown', 'Next screenshot', screenshotCountdown]];

function renderOverview() {
  const active = overview.tests.find(isActive);
  $('start').disabled = busy || Boolean(active);
  $('power-on').disabled = $('shut-down').disabled = Boolean(active);
  const minutes = Math.round(overview.snapshot_interval / 6) / 10;
  $('start-hint').textContent = active
    ? `${name(active)} is running. Stop it before starting another test.`
    : `The console is checked every ${overview.interval} s and a screenshot is kept every ${minutes} min. `
      + (overview.webhook_configured ? 'Home Assistant is notified on completion.' : 'No Home Assistant webhook is configured.');
  $('no-tests').hidden = overview.tests.length > 0;
  $('tests').replaceChildren(...overview.tests.map(test => {
    const mark = el('span');
    badge(mark, test);
    const parts = [when(test.started_at), duration(test.started_at, test.ended_at), 'Pass ' + percent(test.pass_percent),
      'Errors ' + errorsText(test), `${test.screenshot_count} screenshot${test.screenshot_count === 1 ? '' : 's'}`];
    const link = el('a', {href: `#/test/${test.id}`},
      el('span', {className: 'name', textContent: name(test)}), mark);
    if (test.description) link.append(el('span', {className: 'about', textContent: test.description}));
    link.append(el('span', {className: 'meta', textContent: parts.join(' · ')}));
    return el('li', {}, link);
  }));
}

function fact(title, value, className = '') {
  return el('div', {}, el('dt', {textContent: title}), el('dd', {textContent: value, className}));
}

function shotCaption(shot) {
  return `${when(shot.taken_at)} · ${KIND[shot.kind] || shot.kind} · pass ${percent(shot.pass_percent)}`;
}

function renderDetail() {
  const {test, screenshots, events} = detail;
  const active = isActive(test);
  $('title').textContent = name(test);
  badge($('badge'), test);
  $('stop').hidden = !active;
  $('delete').hidden = active;
  $('stop').disabled = $('delete').disabled = $('edit').disabled = $('save').disabled = busy;
  // The refresh never writes into the form, so typing is not overwritten.
  $('edit').hidden = $('about').hidden = editing === test.id;
  $('edit-form').hidden = editing !== test.id;
  $('about').textContent = test.description;
  if (!test.description) $('about').hidden = true;
  $('message').textContent = test.message || '';
  const bad = test.had_errors || test.status === 'failed';
  $('facts').replaceChildren(
    fact('Console', STATE[test.state] || 'No capture yet'),
    fact('Pass progress', percent(test.pass_percent)),
    fact('Errors', errorsText(test), bad ? 'bad' : test.error_count === 0 ? 'good' : ''),
    fact(active ? 'Running for' : 'Duration', duration(test.started_at, test.ended_at)));
  if (test.shut_down && active) $('facts').append(fact('When finished', 'Shut down server'));
  for (const [id, title, text] of active ? COUNTDOWNS : []) {
    const box = fact(title, text(test));
    box.lastChild.id = id;
    $('facts').append(box);
  }
  $('live').hidden = !(active && detail.has_latest);
  if (!$('live').hidden) {
    const source = `/api/tests/${test.id}/latest.png?t=${test.last_capture_at}`;
    if ($('live-image').getAttribute('src') !== source) $('live-image').src = source;
    $('live-caption').textContent = 'Live console, captured ' + when(test.last_capture_at);
  }
  $('shot-hint').textContent = 'No screenshots yet.';
  $('shot-hint').hidden = screenshots.length > 0;
  const shots = `${test.id}:` + screenshots.map(shot => shot.id).join(',');
  if (shots !== galleryKey) {
    galleryKey = shots;
    $('gallery').replaceChildren(...screenshots.map((shot, index) => {
      const button = el('button', {type: 'button', className: 'shot'},
        el('img', {src: `/api/screenshots/${shot.id}.png`, alt: 'Screenshot ' + (index + 1), loading: 'lazy'}),
        el('span', {textContent: shotCaption(shot)}));
      button.addEventListener('click', () => show(index));
      return el('li', {}, button);
    }));
  }
  renderHistory();
}

function shotTitle(shot) {
  const progress = shot.pass_percent == null ? 'Screen not recognised' : `Test ${shot.pass_percent}% progress`;
  if (shot.kind === 'errors') return 'First errors · ' + progress;
  if (shot.kind === 'final') return 'Final screenshot · ' + progress;
  return progress;
}

function entry(tag, time, text) {
  return el(tag, {className: 'entry'}, el('time', {textContent: when(time)}), el('span', {textContent: text}));
}

function shotRow(shot) {
  const details = el('details', {}, entry('summary', shot.taken_at, shotTitle(shot)));
  // The image is only fetched once the row is opened.
  details.addEventListener('toggle', () => {
    if (!details.open || details.children.length > 1) return;
    const button = el('button', {type: 'button', className: 'shot'},
      el('img', {src: `/api/screenshots/${shot.id}.png`, alt: shotTitle(shot)}));
    button.addEventListener('click', () => show(detail.screenshots.findIndex(item => item.id === shot.id)));
    details.append(button);
  });
  return el('li', {}, details);
}

function renderHistory() {
  const {test, screenshots, events} = detail;
  const list = $('timeline');
  $('history-title').textContent = 'History · ' + name(test);
  if (rowsTest !== test.id) {
    rowsTest = test.id;
    rows.clear();
    list.replaceChildren();
  }
  // Screenshots come first, so that one taken at the end precedes "finished".
  const items = [
    ...screenshots.map(shot => ({key: 's' + shot.id, time: shot.taken_at, make: () => shotRow(shot)})),
    ...events.map(event => ({key: 'e' + event.id, time: event.at, make: () => el('li', {}, entry('div', event.at, event.text))})),
  ].sort((a, b) => a.time - b.time);
  items.forEach((item, index) => {
    if (!rows.has(item.key)) rows.set(item.key, item.make());
    const row = rows.get(item.key);
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
  });
}

function show(index) {
  const shots = detail.screenshots;
  if (index < 0 || index >= shots.length) return;
  viewing = index;
  $('viewer-image').src = `/api/screenshots/${shots[index].id}.png`;
  $('viewer-caption').textContent = shotCaption(shots[index]);
  $('viewer-position').textContent = `${index + 1} of ${shots.length}`;
  $('viewer-previous').disabled = index === 0;
  $('viewer-next').disabled = index === shots.length - 1;
  $('viewer-previous').hidden = $('viewer-next').hidden = false;
  if (!$('viewer').open) $('viewer').showModal();
}

async function refresh() {
  clearTimeout(timer);
  const current = ++generation, id = route();
  try {
    const status = await api('/api/status');
    const data = id ? await api(`/api/tests/${id}`) : null;
    if (current !== generation) return;
    overview = status; detail = data;
    clockOffset = status.now - Date.now() / 1000;
    banner('');
    renderPower(overview.power);
    $('overview').hidden = Boolean(id);
    $('detail').hidden = !id;
    id ? renderDetail() : renderOverview();
  } catch (error) {
    if (current !== generation) return;
    if (id && error.status === 404) { location.hash = '#/'; return; }
    banner(error.status ? error.message : 'Cannot reach the web server.');
  }
  timer = setTimeout(refresh, 3000);
}

async function act(work) {
  if (busy) return;
  busy = true;
  $('start').disabled = $('stop').disabled = $('delete').disabled = $('edit').disabled = $('save').disabled = true;
  let failure = '';
  try { await work(); } catch (error) { failure = error.message; }
  busy = false;
  await refresh();
  if (failure) banner(failure);
}
const send = (method, path, body) => api(path, {method, headers: {'X-Monitor-Token': token, 'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
const post = (path, body) => send('POST', path, body);

$('start-form').addEventListener('submit', event => {
  event.preventDefault();
  const powerOn = $('power-on').checked, shutDown = $('shut-down').checked;
  act(async () => {
    const {id} = await post('/api/tests', {label: $('label').value, description: $('description').value,
      power_on: powerOn, shut_down: shutDown});
    $('label').value = $('description').value = '';
    $('power-on').checked = $('shut-down').checked = false;
    location.hash = `#/test/${id}`;
  });
});
$('stop').addEventListener('click', () => {
  const id = detail.test.id;
  if (confirm('Stop monitoring this test? The server itself keeps running.')) act(() => post(`/api/tests/${id}/stop`));
});
$('edit').addEventListener('click', () => {
  editing = detail.test.id;
  $('edit-label').value = detail.test.label;
  $('edit-description').value = detail.test.description;
  renderDetail();
  $('edit-label').focus();
});
$('cancel').addEventListener('click', () => { editing = null; renderDetail(); });
$('edit-form').addEventListener('submit', event => {
  event.preventDefault();
  const id = editing;
  const changes = {label: $('edit-label').value, description: $('edit-description').value};
  // On failure the form stays open with the typed text.
  act(async () => {
    await send('PATCH', `/api/tests/${id}`, changes);
    if (editing === id) editing = null;
  });
});
$('delete').addEventListener('click', () => {
  const id = detail.test.id;
  if (!confirm('Delete this test and its screenshots?')) return;
  act(async () => {
    await api(`/api/tests/${id}`, {method: 'DELETE', headers: {'X-Monitor-Token': token}});
    location.hash = '#/';
  });
});
$('live-button').addEventListener('click', () => {
  viewing = null;
  $('viewer-image').src = $('live-image').src;
  $('viewer-caption').textContent = $('live-caption').textContent;
  $('viewer-position').textContent = '';
  $('viewer-previous').hidden = $('viewer-next').hidden = true;
  $('viewer').showModal();
});
$('history-open').addEventListener('click', () => $('history').showModal());
$('history-close').addEventListener('click', () => $('history').close());
setInterval(() => {
  if (!detail || !isActive(detail.test)) return;
  for (const [id, , text] of COUNTDOWNS) if ($(id)) $(id).textContent = text(detail.test);
}, 1000);
$('viewer-close').addEventListener('click', () => $('viewer').close());
$('viewer-previous').addEventListener('click', () => show(viewing - 1));
$('viewer-next').addEventListener('click', () => show(viewing + 1));
$('viewer').addEventListener('keydown', event => {
  if (viewing === null) return;
  if (event.key === 'ArrowLeft') show(viewing - 1);
  if (event.key === 'ArrowRight') show(viewing + 1);
});
window.addEventListener('hashchange', () => {
  if ($('viewer').open) $('viewer').close();
  if ($('history').open) $('history').close();
  editing = null;
  $('overview').hidden = $('detail').hidden = true;
  window.scrollTo(0, 0);
  refresh();
});
refresh();
