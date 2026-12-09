import assert from 'node:assert/strict';
import { mkdtemp, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { resolveRange, createApi, downloadActivities } from '../scripts/fitness-analysis/download-activities.js';

suite('Fitness downloader', () => {
  test('inclusive dates and 28-day lookback', () => {
    assert.deepEqual(resolveRange({ from: '2026-11-04', through: '2026-12-04' }, '2026-12-04'),
      { from: '2026-11-04', through: '2026-12-04', summaryFrom: '2026-10-07' });
    assert.equal(resolveRange({ month: '2024-02' }, '2026-12-04').through, '2024-02-29');
    assert.throws(() => resolveRange({ month: '2026-02', days: '2' }));
    assert.throws(() => resolveRange({ from: '2026-02-30', through: '2026-03-01' }));
  });
  test('pagination and cache reuse', async () => {
    const root = await mkdtemp(join(tmpdir(), 'fitness-'));
    try {
      const calls = [];
      const api = async (path, params) => {
        calls.push(path);
        if (path === 'athlete/activities') {
          if (params.page === 1) return Array.from({ length: 200 }, (_, i) =>
            ({ id: i + 1, sport_type: 'Ride', start_date_local: '2020-01-01T00:00:00Z' }));
          return [{ id: 201, sport_type: 'Run', start_date_local: '2020-01-02T00:00:00Z' }];
        }
        return { mock: true };
      };
      const options = { month: '2020-01' };
      const first = await downloadActivities(options, { root, api, log: () => {} });
      assert.equal(first.activityIds.length, 201);
      assert.deepEqual(first.runIds, ['201']);
      assert.equal((await stat(join(root, 'data', 'streams', '201.json'))).mode & 0o777, 0o600);
      calls.length = 0;
      await downloadActivities(options, { root, api, log: () => {} });
      assert.deepEqual(calls, ['athlete/activities', 'athlete/activities']);
    } finally { await rm(root, { recursive: true, force: true }); }
  });
  test('rate limit stops without retrying', async () => {
    let calls = 0;
    const api = createApi({ auth: async () => 'mock', request: async () => {
      calls++;
      return { status: 429, ok: false };
    } });
    await assert.rejects(api('athlete/activities'), /rate limit/);
    assert.equal(calls, 1);
  });
});
