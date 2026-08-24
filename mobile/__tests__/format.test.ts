/**
 * A2 单测 — format.ts（相对时间/字节）+ secureStore + auth.ts 域函数。
 */

import {formatBytes, formatRelativeTime, parseServerTime} from '../src/utils/format';
import {
  DEFAULT_BASE_URL,
  getBaseUrl,
  getToken,
  setBaseUrl,
  setToken,
} from '../src/storage/secureStore';

describe('parseServerTime（naive UTC 补 Z 解析）', () => {
  it('无时区后缀的 naive ISO 按 UTC 解析（+Z）', () => {
    const d = parseServerTime('2026-08-10T03:43:04');
    expect(d).not.toBeNull();
    // UTC 时间戳比对：本地时区无关
    expect((d as Date).getTime()).toBe(Date.UTC(2026, 7, 10, 3, 43, 4));
  });

  it('带 Z / 偏移后缀的原样解析', () => {
    expect(parseServerTime('2026-08-10T03:43:04Z')!.getTime()).toBe(
      Date.UTC(2026, 7, 10, 3, 43, 4),
    );
    expect(parseServerTime('2026-08-10T11:43:04+08:00')!.getTime()).toBe(
      Date.UTC(2026, 7, 10, 3, 43, 4),
    );
  });

  it('空值/非法串返回 null', () => {
    expect(parseServerTime(null)).toBeNull();
    expect(parseServerTime(undefined)).toBeNull();
    expect(parseServerTime('')).toBeNull();
    expect(parseServerTime('not-a-date')).toBeNull();
  });
});

describe('formatRelativeTime', () => {
  const NOW = Date.now();
  const isoAgo = (ms: number): string => new Date(NOW - ms).toISOString();

  it('60 秒内 → 刚刚', () => {
    expect(formatRelativeTime(isoAgo(30_000))).toBe('刚刚');
  });

  it('1 小时内 → N 分钟前', () => {
    expect(formatRelativeTime(isoAgo(5 * 60_000))).toBe('5 分钟前');
    expect(formatRelativeTime(isoAgo(59 * 60_000))).toBe('59 分钟前');
  });

  it('24 小时内 → N 小时前', () => {
    expect(formatRelativeTime(isoAgo(3 * 3_600_000))).toBe('3 小时前');
  });

  it('更早 → 绝对时间 YYYY-MM-DD HH:MM', () => {
    const out = formatRelativeTime(isoAgo(48 * 3_600_000));
    expect(out).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
  });

  it('空值/非法 → —', () => {
    expect(formatRelativeTime(null)).toBe('—');
    expect(formatRelativeTime('garbage')).toBe('—');
  });
});

describe('formatBytes', () => {
  it('B / KB / MB / GB 分段进位', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1024)).toBe('1.0 KB');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(1024 ** 2)).toBe('1.0 MB');
    expect(formatBytes(117 * 1024 ** 2)).toBe('117.0 MB'); // A1 首个 APK 体量
    expect(formatBytes(2.5 * 1024 ** 3)).toBe('2.5 GB');
  });
});

describe('secureStore（AsyncStorage 封装语义，走官方 jest mock）', () => {
  beforeEach(async () => {
    // 清空官方 mock 的内存存储，保证用例独立
    // （jest.setup.js 的工厂直接返回 mock 对象，无 __esModule/.default 包装）
    const AsyncStorage = require('@react-native-async-storage/async-storage');
    await AsyncStorage.clear();
  });

  it('setToken/getToken 往返一致；null 清除键', async () => {
    await setToken('abc');
    await expect(getToken()).resolves.toBe('abc');
    await setToken(null);
    await expect(getToken()).resolves.toBeNull();
  });

  it('getBaseUrl 无值返回默认占位；setBaseUrl 去尾部斜杠', async () => {
    await expect(getBaseUrl()).resolves.toBe(DEFAULT_BASE_URL);
    await setBaseUrl('http://192.168.3.21:8000///');
    await expect(getBaseUrl()).resolves.toBe('http://192.168.3.21:8000');
  });
});
