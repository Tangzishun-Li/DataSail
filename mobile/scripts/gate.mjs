#!/usr/bin/env node
/**
 * DataSail mobile 统一验收门禁（轨道文本 §五）：
 *   1) npx tsc --noEmit     类型零错误
 *   2) npx jest --silent    单测全绿
 * 任一步非零退出 → 整体 exit 1。后续所有执行卡与 INTEG 的统一入口。
 */
import {spawnSync} from 'node:child_process';
import process from 'node:process';

const steps = [
  {name: 'tsc --noEmit', cmd: 'npx', args: ['tsc', '--noEmit']},
  {name: 'jest --silent', cmd: 'npx', args: ['jest', '--silent']},
];

for (const step of steps) {
  console.log(`[gate] > ${step.name}`);
  const res = spawnSync(step.cmd, step.args, {
    stdio: 'inherit',
    shell: process.platform === 'win32',
  });
  if (res.status !== 0) {
    console.error(`[gate] FAIL ${step.name} (exit ${res.status})`);
    process.exit(1);
  }
}

console.log('[gate] PASS');
