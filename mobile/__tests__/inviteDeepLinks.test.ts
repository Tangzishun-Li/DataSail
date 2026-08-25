/**
 * X3 单测：组织邀请深链解析（datasail://invite/{token} 与 http 兜底）。
 */
import {extractInviteTokenFromUrl} from '../src/navigation/inviteDeepLinks';

describe('extractInviteTokenFromUrl', () => {
  it.each([
    // 自定义 scheme（Android/iOS 扫码唤起）
    ['datasail://invite/abc123', 'abc123'],
    ['datasail://invite/Tok_9-x', 'Tok_9-x'],
    ['datasail://invite/tok?src=qr', 'tok'],
    // http(s) 兜底（Web 落地页同 token 域；HashRouter 形状 #/invite/{token}）
    ['https://ds.example.com/#/invite/Tok_9-x', 'Tok_9-x'],
    ['http://192.168.1.5:5173/#/invite/abc123', 'abc123'],
    ['http://host:8000/invite/tok/', 'tok'],
    // 非邀请链接 / 异常输入
    ['datasail://form/abc', null],
    ['http://host:8000/form/tok', null],
    ['http://host:8000/api/auth/me', null],
    ['not a url', null],
    [null, null],
    ['', null],
  ])('%j → %j', (url, expected) => {
    expect(extractInviteTokenFromUrl(url)).toBe(expected);
  });

  it('token 字符集与表单深链一致：字母数字下划线连字符', () => {
    // token_urlsafe 产物 = [A-Za-z0-9_-]
    expect(
      extractInviteTokenFromUrl('datasail://invite/-_x42'),
    ).toBe('-_x42');
    // 遇到字符集外的分隔符（如点号）不匹配整段——严格优于误匹配
    expect(extractInviteTokenFromUrl('datasail://invite/a.b.c')).toBeNull();
  });
});
