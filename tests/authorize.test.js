import assert from 'node:assert/strict';
import { mkdtemp, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createAuthorize } from '../utils/authorize.js';
import { readTokens } from '../utils/token-store.js';

suite('Shared Strava authorization', () => {
  let directory;
  setup(async () => { directory = await mkdtemp(join(tmpdir(), 'strava-auth-')); });
  teardown(async () => { await rm(directory, { recursive: true, force: true }); });

  test('concurrent callers reuse token and persist rotated refresh token', async () => {
    let calls = 0;
    let now = 1000000;
    const options = {
      directory, initialRefreshToken: 'initial', now: () => now,
      refresh: async token => {
        assert.equal(token, calls === 0 ? 'initial' : 'rotated-1');
        calls++;
        return { access_token: 'access-' + calls, refresh_token: 'rotated-' + calls,
          expires_at: now / 1000 + 3600 };
      }
    };
    assert.deepEqual(await Promise.all([createAuthorize(options)(), createAuthorize(options)()]),
      ['access-1', 'access-1']);
    assert.equal(calls, 1);
    assert.equal((await stat(join(directory, 'tokens.json'))).mode & 0o777, 0o600);
    now += 3600000;
    assert.equal(await createAuthorize(options)(), 'access-2');
    assert.equal((await readTokens(directory)).refresh_token, 'rotated-2');
  });

  test('failed refresh does not create token state', async () => {
    const authorize = createAuthorize({ directory, initialRefreshToken: 'initial',
      refresh: async () => { throw new Error('simulated failure'); } });
    await assert.rejects(authorize(), /simulated failure/);
    assert.equal(await readTokens(directory), null);
  });
});
