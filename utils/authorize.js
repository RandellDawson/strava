import { parseStravaJson } from './strava-id.js';
import { homedir } from 'node:os';
import { join } from 'node:path';
import constants from './constants.js';
import { withTokenLock, readTokens, writeTokens } from './token-store.js';

export function createAuthorize({ directory, refresh, initialRefreshToken, now = Date.now }) {
  return () => withTokenLock(directory, async () => {
    const stored = await readTokens(directory);
    if (stored && typeof stored.access_token === 'string' &&
        stored.access_token && stored.expires_at > now() / 1000 + 120) {
      return stored.access_token;
    }
    const token = stored ? stored.refresh_token : initialRefreshToken;
    if (typeof token !== 'string' || !token) throw new Error('Missing Strava refresh token');
    const data = await refresh(token);
    if (!data || typeof data.access_token !== 'string' || !data.access_token ||
        typeof data.refresh_token !== 'string' || !data.refresh_token ||
        !Number.isFinite(data.expires_at)) {
      throw new Error('Invalid Strava OAuth response');
    }
    await writeTokens(directory, {
      access_token: data.access_token,
      refresh_token: data.refresh_token,
      expires_at: data.expires_at
    });
    return data.access_token;
  });
}

const authorize = createAuthorize({
  directory: join(homedir(), '.config', 'strava'),
  initialRefreshToken: constants.REFRESH_TOKEN,
  refresh: async token => {
    const response = await fetch('https://www.strava.com/oauth/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        client_id: constants.CLIENT_ID,
        client_secret: constants.CLIENT_SECRET,
        refresh_token: token,
        grant_type: 'refresh_token'
      }),
      signal: AbortSignal.timeout(20000)
    });
    if (!response.ok) throw new Error('Strava OAuth request failed: HTTP ' + response.status);
    return parseStravaJson(await response.text());
  }
});

export default authorize;
