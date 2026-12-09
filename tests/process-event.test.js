import assert from 'node:assert/strict';
import { createProcessEvent } from '../utils/process-event.js';
import { parseStravaJson } from '../utils/strava-id.js';

suite('Production webhook handler', () => {
  test('passes exact activity IDs to renaming and ignores unrelated events', async () => {
    const renamed = [];
    const handler = createProcessEvent({ subscriptionId: '42', rename: async id => { renamed.push(id); } });
    const ids = ['12345678901', '9007199254740992', '9007199254740993', '9223372036854775807'];
    async function send(id, aspect = 'create', type = 'activity', subscription = 42) {
      const body = parseStravaJson('{"object_id":' + id + ',"aspect_type":"' + aspect + '","object_type":"' + type + '","subscription_id":' + subscription + '}');
      let status, response;
      await handler({ body, query: {} }, { status(code) { status = code; return this; }, send(value) { response = value; } });
      assert.equal(status, 200);
      assert.equal(response, 'EVENT_RECEIVED');
    }
    for (const id of ids) await send(id);
    await send(ids[0], 'update');
    await send(ids[0], 'create', 'athlete');
    await send(ids[0], 'create', 'activity', 43);
    assert.deepEqual(renamed, ids);
  });
});
