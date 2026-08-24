/**
 * D1 单测：深链解析（公开表单流入口）。
 */
import {extractFormTokenFromUrl} from '../src/navigation/deepLinks';

describe('extractFormTokenFromUrl', () => {
  it.each([
    ['http://192.168.1.5:8000/form/abc123', 'abc123'],
    ['https://ds.example.com/form/Tok_9-x?utm=qr', 'Tok_9-x'],
    ['http://host:8000/form/tok/', 'tok'],
    ['http://host:8000/api/auth/me', null],
    ['not a url', null],
    [null, null],
    ['', null],
  ])('%j → %j', (url, expected) => {
    expect(extractFormTokenFromUrl(url)).toBe(expected);
  });
});
