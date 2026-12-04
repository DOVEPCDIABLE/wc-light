'use strict';
const $ = (id) => document.getElementById(id);
let polling = false;
let activeId = null;
let latestState = null;
const labels = { queued: 'Preparing your archive…', running: 'Collecting pages & assets…', rewriting: 'Connecting your local files…', packaging: 'Building your ZIP archive…', complete: 'Your archive is ready.', failed: 'Archive could not be completed.', blocked: 'Blocked by website rules.' };
const bytes = (n) => n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.ceil(n / 1024)} KB`;
function showError(message) { $('error').textContent = message; $('error').hidden = false; }
function resourceRow(event, active = false) {
  const row = document.createElement('div');
  const status = active ? 'fetching' : event.status;
  row.className = `log-row ${['copied', 'skipped', 'failed', 'fetching'].includes(status) ? status : ''}`;
  const badge = document.createElement('span');
  badge.className = 'resource-badge';
  badge.textContent = active ? '↓' : event.status === 'copied' ? '✓' : event.status === 'failed' ? '×' : '−';
  const detail = document.createElement('div');
  const meta = document.createElement('div'); meta.className = 'resource-meta';
  const kind = document.createElement('span'); kind.textContent = event.kind || 'Asset';
  const outcome = document.createElement('span'); outcome.textContent = active ? 'Fetching' : event.status;
  meta.append(kind, outcome);
  const url = document.createElement('div'); url.className = 'log-url'; url.textContent = event.url; url.title = event.url;
  detail.append(meta, url);
  if (!active) {
    const note = document.createElement('small'); note.textContent = event.message;
    detail.append(note);
  }
  row.append(badge, detail);
  return row;
}
function renderLogs() {
  const filter = $('log-filter').value;
  const events = (latestState?.logs || []).filter((event) => filter === 'all' || event.status === filter).slice(-80).reverse();
  if (events.length) {
    $('logs').replaceChildren(...events.map((event) => resourceRow(event)));
  } else {
    const empty = document.createElement('p'); empty.className = 'activity-empty';
    empty.textContent = filter === 'all' ? 'Completed resources will appear here as they finish.' : `No ${filter} resources in recent activity.`;
    $('logs').replaceChildren(empty);
  }
}
function display(state) {
  latestState = state;
  const done = ['complete', 'failed', 'blocked'].includes(state.status);
  const active = done ? [] : (state.active || []);
  const percent = state.status === 'complete' ? 100 : Math.max(0, Math.min(99, Number(state.progress_percent) || 0));
  $('idle').hidden = true;
  $('job').hidden = false;
  $('job-robots-mode').hidden = state.respect_robots !== false;
  $('job-robots-mode').textContent = state.respect_robots === false ? 'robots.txt ignored for this authorized archive' : '';
  $('state-tag').textContent = state.status.toUpperCase();
  $('state-tag').classList.toggle('blocked', state.status === 'blocked');
  $('job-title').textContent = labels[state.status] || state.status;
  $('copied').textContent = state.copied || 0;
  $('failed').textContent = state.failed || 0;
  $('skipped').textContent = state.skipped || 0;
  $('job-problem').hidden = !done || state.status === 'complete';
  $('job-problem').textContent = done && state.status !== 'complete' ? (state.error || 'The starting page could not be copied. Check recent activity below.') : '';
  $('size').textContent = bytes(state.bytes || 0);
  $('elapsed').textContent = `${Math.round(state.elapsed || 0)}s`;
  $('progress-label').textContent = state.status === 'complete' ? 'Archive complete' : state.status === 'blocked' ? 'No files copied' : state.status === 'failed' ? 'Archive stopped' : 'Estimated progress';
  $('progress-percent').textContent = `${percent}%`;
  $('activity').value = percent;
  $('activity').textContent = `${percent}%`;
  $('activity').classList.toggle('failed', state.status === 'failed');
  $('activity').classList.toggle('blocked', state.status === 'blocked');
  $('activity').setAttribute('aria-valuetext', `${percent}%${done ? '' : ' estimated'} — ${labels[state.status] || state.status}`);
  $('progress-detail').textContent = state.status === 'queued' ? 'Waiting for the crawler to start…'
    : state.status === 'running' ? `${state.processed || 0} of ${state.discovered || 0} discovered resources handled · ${state.queued || 0} queued. Estimate changes as new links are found.`
    : state.status === 'rewriting' ? 'Files collected. Updating links for offline browsing…'
    : state.status === 'packaging' ? 'Links updated. Compressing files into your ZIP…'
    : state.status === 'complete' ? `${state.processed || state.copied || 0} resources handled. Your ZIP is ready to download.`
    : state.status === 'blocked' ? 'Copying did not start because the website rules block this URL.'
    : 'Copying stopped. Check the reason above or the activity log below.';
  const stageIndex = { queued: 0, running: 0, rewriting: 1, packaging: 2, complete: 3, failed: -1, blocked: -1 }[state.status];
  ['stage-copy', 'stage-rewrite', 'stage-zip'].forEach((id, index) => {
    $(id).classList.toggle('current', index === stageIndex);
    $(id).classList.toggle('finished', index < stageIndex);
    if (index === stageIndex) $(id).setAttribute('aria-current', 'step');
    else $(id).removeAttribute('aria-current');
  });
  $('active-count').textContent = `${active.length} active`;
  if (active.length) {
    $('active-resources').replaceChildren(...active.map((item) => resourceRow(item, true)));
  } else {
    const empty = document.createElement('p'); empty.className = 'activity-empty';
    empty.textContent = state.status === 'rewriting' ? 'Rewriting local page and asset links…'
      : state.status === 'packaging' ? 'Building your downloadable ZIP…'
      : state.status === 'complete' ? 'All downloads have finished.'
      : (state.status === 'failed' || state.status === 'blocked') ? 'No downloads are running.' : 'Checking the website and preparing downloads…';
    $('active-resources').replaceChildren(empty);
  }
  renderLogs();
  $('download').hidden = state.status !== 'complete';
  if (done) {
    $('submit').disabled = false;
    sessionStorage.removeItem('wcl-job');
    $('result-note').textContent = state.status === 'complete'
      ? `${state.skipped || 0} skipped · ${state.failed || 0} failed. Extract the ZIP and open index.html. The crawl report includes any missing resources.`
      : state.error || 'The starting page was not available. Check the activity log.';
    if (state.status === 'complete') {
      $('download').href = `download.php?id=${encodeURIComponent(activeId)}`;
    }
  }
  return done;
}
$('log-filter').addEventListener('change', renderLogs);
async function poll() {
  if (polling || !activeId) return;
  polling = true;
  const polledId = activeId;
  try {
    const response = await fetch(`api.php?action=status&id=${encodeURIComponent(polledId)}`, { cache: 'no-store' });
    const state = await response.json();
    if (!response.ok) {
      const message = state.error || 'Could not retrieve archive status.';
      if ([400, 403, 404].includes(response.status)) {
        if (polledId === activeId) {
          display({ ...(latestState || {}), status: 'failed', error: `${message} Reload the page to start a new archive.` });
        }
        return;
      }
      throw new Error(message);
    }
    if (polledId !== activeId) return;
    $('error').hidden = true;
    if (!display(state)) setTimeout(poll, 750);
  } catch (error) {
    if (polledId !== activeId) return;
    showError(`${error.message} Reconnecting to your archive…`);
    setTimeout(poll, 3000);
  } finally { polling = false; }
}
$('archive-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('error').hidden = true; $('submit').disabled = true; $('download').hidden = true;
  $('result-note').textContent = '';
  const input = { csrf: document.querySelector('meta[name="csrf-token"]').content, url: $('url').value.trim(), depth: Number($('depth').value), max_resources: Number($('max-resources').value), delay: Number($('delay').value), user_agent: $('user-agent').value, authorized: $('authorized').checked, ignore_robots: $('ignore-robots').checked };
  try {
    const response = await fetch('api.php?action=start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not start archive.');
    activeId = data.id; sessionStorage.setItem('wcl-job', JSON.stringify({ id: activeId, url: input.url }));
    $('job-url').textContent = input.url; display({ status: 'queued', respect_robots: !input.ignore_robots }); poll();
  } catch (error) { showError(error.message); $('submit').disabled = false; }
});
try {
  const saved = JSON.parse(sessionStorage.getItem('wcl-job'));
  if (saved && /^[a-f0-9]{32}$/.test(saved.id)) {
    activeId = saved.id; $('job-url').textContent = saved.url; $('submit').disabled = true; display({ status: 'queued' }); poll();
  }
} catch { sessionStorage.removeItem('wcl-job'); }

const quitApp = $('desktop-stop');
if (quitApp) quitApp.addEventListener('click', async () => {
  try {
    const response = await fetch('api.php?action=shutdown', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ csrf: document.querySelector('meta[name="csrf-token"]').content }) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not stop the app.');
    quitApp.textContent = 'App stopped'; quitApp.disabled = true; $('submit').disabled = true;
    document.title = 'Web Copy Lite · Stopped';
  } catch (error) { showError(error.message); }
});

function showRobotsMode() {
  const ignored = $('ignore-robots').checked;
  $('robots-mode-note').textContent = ignored
    ? 'robots.txt will be ignored for this authorized archive. Rate limits and private-network blocking remain enabled.'
    : 'Public URLs only. robots.txt respected by default. Private networks blocked.';
  $('robots-mode-note').classList.toggle('robots-override', ignored);
}
$('ignore-robots').addEventListener('change', showRobotsMode);
$('url').addEventListener('input', () => { $('ignore-robots').checked = false; showRobotsMode(); });
showRobotsMode();
