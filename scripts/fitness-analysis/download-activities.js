import { homedir } from 'node:os';
import { join } from 'node:path';
import { mkdir, lstat, readFile, writeFile, rename, unlink } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import authorize from '../../utils/authorize.js';

import { parseStravaJson, stravaId } from '../../utils/strava-id.js';

const day = 86400000;
const zone = 'America/Denver';
const localDate = date => new Intl.DateTimeFormat('en-CA', {
  timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'
}).format(date);
function parseDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) throw new Error('Expected YYYY-MM-DD');
  const date = new Date(value + 'T00:00:00Z');
  if (!Number.isFinite(+date) || date.toISOString().slice(0, 10) !== value)
    throw new Error('Invalid calendar date');
  return +date;
}
const iso = time => new Date(time).toISOString().slice(0, 10);
export function resolveRange(options, today = localDate(new Date())) {
  const modes = Number(!!options.month) + Number(!!options.days) +
    Number(!!(options.from || options.through));
  if (modes > 1) throw new Error('Choose one date range option');
  let from, through;
  if (options.month) {
    if (!/^\d{4}-\d{2}$/.test(options.month)) throw new Error('Expected YYYY-MM');
    from = parseDate(options.month + '-01');
    const next = new Date(from);
    next.setUTCMonth(next.getUTCMonth() + 1);
    through = +next - day;
  } else if (options.from || options.through) {
    from = parseDate(options.from);
    through = parseDate(options.through);
  } else {
    const days = Number(options.days ?? 31);
    if (!Number.isSafeInteger(days) || days < 1 || days > 3660)
      throw new Error('Days must be an integer from 1 to 3660');
    through = parseDate(today);
    from = through - (days - 1) * day;
  }
  if (from > through || through > parseDate(today)) throw new Error('Invalid or future date range');
  return { from: iso(from), through: iso(through), summaryFrom: iso(from - 28 * day) };
}
async function privateDir(path) {
  await mkdir(path, { recursive: true, mode: 0o700 });
  const info = await lstat(path);
  if (!info.isDirectory() || info.uid !== process.getuid() || (info.mode & 0o077))
    throw new Error('Data directory must be private and owned by current user');
}
async function save(path, value) {
  const temp = path + '.' + randomUUID();
  try {
    await writeFile(temp, JSON.stringify(value) + '\n', { mode: 0o600, flag: 'wx' });
    await rename(temp, path);
  } finally {
    await unlink(temp).catch(e => { if (e.code !== 'ENOENT') throw e; });
  }
}
async function cached(path) {
  try {
    const info = await lstat(path);
    if (!info.isFile() || info.uid !== process.getuid() || (info.mode & 0o077))
      throw new Error('Unsafe cached activity file');
    return JSON.parse(await readFile(path, 'utf8'));
  } catch (e) { if (e.code === 'ENOENT') return null; throw e; }
}
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
export function createApi({ auth = authorize, request = fetch, wait = sleep } = {}) {
  return async function api(path, params = {}) {
    const url = new URL('https://www.strava.com/api/v3/' + path);
    for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value);
    for (let attempt = 0; attempt < 4; attempt++) {
      const token = await auth();
      const response = await request(url, {
        headers: { Authorization: 'Bearer ' + token }, signal: AbortSignal.timeout(30000)
      });
      if (response.status === 429) {
        throw new Error('Strava rate limit reached; rerun after the limit resets. Cached downloads are retained.');
      }
      if (response.status >= 500 && attempt < 3) {
        await wait(1000 * 2 ** attempt);
        continue;
      }
      if (!response.ok) throw new Error('Strava API HTTP ' + response.status + ' for ' + path);
      return parseStravaJson(await response.text());
    }
  };
}
export async function downloadActivities(options, { api = createApi(),
  root = join(homedir(), 'strava-fitness-analysis'), log = console.log } = {}) {
  const range = resolveRange(options);
  await privateDir(root);
  const data = join(root, 'data');
  await privateDir(data);
  for (const dir of ['summaries', 'details', 'streams', 'ranges']) await privateDir(join(data, dir));
  const rangeFile = join(data, 'ranges', range.from + '_' + range.through + '.json');
  const summaries = new Map();
  // Pad UTC boundaries and filter by the activity's recorded local calendar date.
  const after = (parseDate(range.summaryFrom) - day) / 1000;
  const before = (parseDate(range.through) + 2 * day) / 1000;
  for (let page = 1; ; page++) {
    const batch = await api('athlete/activities', { after, before, page, per_page: 200 });
    if (!Array.isArray(batch)) throw new Error('Invalid activity list');
    for (const activity of batch) {
      const date = activity.start_date_local?.slice(0, 10);
      if (!date || date < range.summaryFrom || date > range.through) continue;
      const id = stravaId(activity);
      const normalized = { ...activity, id, id_str: id };
      summaries.set(id, normalized);
      await save(join(data, 'summaries', id + '.json'), normalized);
    }
    log('Summary page ' + page + ': ' + summaries.size + ' activities retained');
    if (batch.length < 200) break;
  }
  const runs = [...summaries.values()].filter(a =>
    ['Run', 'TrailRun', 'VirtualRun'].includes(a.sport_type || a.type) &&
    a.start_date_local.slice(0, 10) >= range.from);
  let completed = 0;
  for (const activity of runs) {
    const detail = join(data, 'details', activity.id + '.json');
    const streams = join(data, 'streams', activity.id + '.json');
    if (options.refresh || !(await cached(detail)))
      await save(detail, await api('activities/' + activity.id));
    if (options.refresh || !(await cached(streams))) {
      await save(streams, await api('activities/' + activity.id + '/streams', {
        keys: 'time,distance,velocity_smooth,heartrate,altitude,grade_smooth,cadence,moving,temp,watts',
        key_by_type: true
      }));
    }
    log('Running activity ' + (++completed) + '/' + runs.length + ' cached');
  }
  const manifest = { ...range, activityIds: [...summaries.keys()], runIds: runs.map(a => a.id),
    completedAt: new Date().toISOString() };
  await save(rangeFile, manifest);
  log('Download complete: ' + summaries.size + ' summaries, ' + runs.length + ' runs');
  return manifest;
}
