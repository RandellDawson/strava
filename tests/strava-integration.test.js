import assert from 'node:assert/strict';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import express from 'express';
import bodyParser from 'body-parser';
import { createApi, downloadActivities } from '../scripts/fitness-analysis/download-activities.js';
import { parseStravaJson, normalizeStravaId } from '../utils/strava-id.js';

suite('64-bit integration', () => {
  test('raw API responses, distinct cache files, paths and cache reuse', async () => {
    const root = await mkdtemp(join(tmpdir(), 'strava-64bit-'));
    const ids = ['9007199254740992', '9007199254740993'];
    const calls = [];
    const api = createApi({
      auth: async () => 'mock',
      request: async url => {
        const path = url.pathname.replace('/api/v3/', '');
        calls.push(path);
        return new Response(path === 'athlete/activities' ?
          '[{"id":9007199254740992,"sport_type":"Run","start_date_local":"2020-01-01T00:00:00Z"},{"id":9007199254740993,"id_str":"9007199254740993","sport_type":"Run","start_date_local":"2020-01-02T00:00:00Z"}]' :
          '{"mock":true}');
      }
    });
    try {
      const options = { month: '2020-01' };
      const manifest = await downloadActivities(options, { root, api, log: () => {} });
      assert.deepEqual(manifest.activityIds, ids);
      assert.deepEqual(manifest.runIds, ids);
      for (const dir of ['summaries', 'details', 'streams'])
        assert.deepEqual((await readdir(join(root, 'data', dir))).sort(), ids.map(id => id + '.json'));
      for (const id of ids) {
        assert.ok(calls.includes('activities/' + id));
        assert.ok(calls.includes('activities/' + id + '/streams'));
      }
      calls.length = 0;
      await downloadActivities(options, { root, api, log: () => {} });
      assert.deepEqual(calls, ['athlete/activities']);
    } finally { await rm(root, { recursive: true, force: true }); }
  });
  test('HTTP webhook parsing preserves consecutive large IDs', async () => {
    const app = express();
    const received = [];
    app.post('/webhook', bodyParser.text({ type: 'application/json' }), (req, res) => {
      try {
        received.push(normalizeStravaId(parseStravaJson(req.body).object_id));
        res.sendStatus(200);
      } catch { res.sendStatus(400); }
    });
    const server = app.listen(0, '127.0.0.1');
    await once(server, 'listening');
    try {
      const url = 'http://127.0.0.1:' + server.address().port + '/webhook';
      const ids = ['12345678901', '9007199254740992', '9007199254740993', '9223372036854775807'];
      for (const id of ids) {
        const response = await fetch(url, { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{"object_id":' + id + '}' });
        assert.equal(response.status, 200);
        await response.text();
      }
      assert.deepEqual(received, ids);
      const invalid = await fetch(url, { method: 'POST', headers: {'Content-Type':'application/json'}, body: '{"object_id":' });
      assert.equal(invalid.status, 400);
      await invalid.text();
    } finally { await new Promise(resolve => server.close(resolve)); }
  });
});
