import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, lstat, readFile, open, rename, unlink } from 'node:fs/promises';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

export async function withTokenLock(directory, action) {
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const info = await lstat(directory);
  if (!info.isDirectory() || info.uid !== process.getuid() || (info.mode & 0o077)) {
    throw new Error('Strava token directory must be private and owned by the current user');
  }
  const lock = join(directory, 'tokens.lock');
  const handle = await open(lock, 'a', 0o600);
  const lockInfo = await handle.stat();
  await handle.close();
  if (!lockInfo.isFile() || lockInfo.uid !== process.getuid() || (lockInfo.mode & 0o077)) {
    throw new Error('Unsafe Strava lock file');
  }
  // The child holds the kernel lock until stdin closes, including on parent exit.
  const child = spawn('flock', ['-x', '-w', '60', lock, 'sh', '-c',
    'printf "locked\\n"; cat >/dev/null'], { stdio: ['pipe', 'pipe', 'ignore'] });
  child.stdin.on('error', () => {});
  const exited = new Promise(resolve => {
    child.once('close', resolve);
    child.once('error', () => resolve(-1));
  });
  try {
    const acquired = await Promise.race([
      once(child.stdout, 'data').then(([data]) => data.toString().startsWith('locked')),
      exited.then(() => false)
    ]);
    if (!acquired) throw new Error('Could not acquire Strava token lock');
    return await action();
  } finally {
    child.stdin.end();
    await exited;
  }
}

export async function readTokens(directory) {
  const path = join(directory, 'tokens.json');
  try {
    const info = await lstat(path);
    if (!info.isFile() || info.uid !== process.getuid() || (info.mode & 0o077)) {
      throw new Error('Unsafe Strava token file');
    }
    return JSON.parse(await readFile(path, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
}

export async function writeTokens(directory, tokens) {
  const temporary = join(directory, '.tokens-' + randomUUID());
  try {
    const file = await open(temporary, 'wx', 0o600);
    try {
      await file.writeFile(JSON.stringify(tokens) + '\n');
      await file.sync();
    } finally {
      await file.close();
    }
    await rename(temporary, join(directory, 'tokens.json'));
    const parent = await open(directory, 'r');
    try { await parent.sync(); } finally { await parent.close(); }
  } finally {
    await unlink(temporary).catch(error => {
      if (error.code !== 'ENOENT') throw error;
    });
  }
}
