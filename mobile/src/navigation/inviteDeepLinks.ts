/**
 * DataSail 移动端 — 组织邀请深链解析（X3）
 *
 * 二维码/分享链接唤起 App 的入口形状（与 Web InviteAcceptPage 同一 token 域）：
 *   - 自定义 scheme：datasail://invite/{token}（app.json scheme:"datasail"）
 *   - http(s) 兜底：{base}/#/invite/{token}（微信内置浏览器等不认自定义
 *     scheme 的场景，扫码后先落 Web 落地页，页内再引导打开 App）
 *
 * 与 D1 deepLinks.ts 同款约束：RN Linking 在 jest/node 环境不可用 → 全部
 * try/catch 归 null，调用方回退常规登录分流。纯函数部分可单测。
 */

const INVITE_PATH_RE = /[#/]invite\/([A-Za-z0-9_\-]+)(?:[/?#]|$)/;

/** 从任意 URL 提取组织邀请 token；非邀请链接返回 null */
export function extractInviteTokenFromUrl(url: string | null): string | null {
  if (!url) {
    return null;
  }
  const m = INVITE_PATH_RE.exec(url);
  return m ? (m[1] ?? null) : null;
}

/**
 * 冷启动 URL → 邀请 token。Linking 不可达（测试/受限环境）返回 null。
 * 热启动（App 已在后台）的 onLink 事件订阅同 initialInviteToken 一并挂，
 * 首版与 D1 口径一致：只处理冷启动。
 */
export async function initialInviteToken(): Promise<string | null> {
  try {
    // 延迟 require：避免 jest 环境加载 react-native 的 Linking 原生模块
    const {Linking} = require('react-native');
    const url: string | null = await Linking.getInitialURL();
    return extractInviteTokenFromUrl(url);
  } catch {
    return null;
  }
}
