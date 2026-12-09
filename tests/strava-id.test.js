import assert from 'node:assert/strict';
import { normalizeStravaId, parseStravaJson, stravaId } from '../utils/strava-id.js';

suite('Strava identifiers', () => {
  test('preserves distinct 64-bit IDs from raw JSON', () => {
    const data = parseStravaJson('[{"id":9007199254740992},{"id":9007199254740993},{"id":9223372036854775807}]');
    assert.deepEqual(data.map(stravaId), ['9007199254740992','9007199254740993','9223372036854775807']);
    assert.equal(parseStravaJson('{"object_id":9007199254740993,"distance":123.45}').object_id, '9007199254740993');
    assert.equal(parseStravaJson('{"distance":123.45}').distance, 123.45);
  });
  test('prefers string ID and supports legacy IDs', () => {
    assert.equal(stravaId({ id: 9007199254740992, id_str: '9007199254740993' }), '9007199254740993');
    assert.equal(stravaId({ id: 123 }), '123');
  });
  test('rejects unsafe numbers and invalid strings', () => {
    for (const id of [9007199254740992, -1, 0, 'abc', '../1', '9223372036854775808'])
      assert.throws(() => normalizeStravaId(id));
  });
});
