#!/usr/bin/env node
// Check the locked local TypeScript and Jest installations on every platform.
import {spawnSync} from 'node:child_process';
import {createRequire} from 'node:module';
import process from 'node:process';

const require = createRequire(import.meta.url);
for (const [entry, ...args] of [
  ['typescript/bin/tsc', '--noEmit'],
  ['jest/bin/jest', '--silent', '--runInBand'],
]) {
  console.log(`[gate] > ${entry} ${args.join(' ')}`);
  const result = spawnSync(process.execPath, [require.resolve(entry), ...args], {
    stdio: 'inherit',
  });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
console.log('[gate] PASS');
