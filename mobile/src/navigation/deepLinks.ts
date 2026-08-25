/**
 * DataSail 移动端 — 深链/分享链接解析（D1）
 *
 * 公开表单流入口：分享链接形状 = {base}/form/{token}（form_public.py:30
 * prefix="/form"，与 /api 前缀域不同）。App 被分享链接唤起（浏览器跳转/
 * 扫码）时从初始 intent URL 提取 token，直接进入公开填答流，无需登录。
 *
 * RN Linking.getInitialURL() 在 jest/node 环境不可用 → 全部 try/catch
 * 归 null，调用方回退常规登录分流。
 */

/** 从 URL 提取公开表单 token；非表单链接返回 null */
export function extractFormTokenFromUrl(url: string | null): string | null {
  if (!url) {
    return null;
  }
  // 兼容 http(s)://host[:port]/form/{token} 与 dataView 深链 path 形式
  const m = /\/form\/([A-Za-z0-9_\-]+)(?:[/?#]|$)/.exec(url);
  return m ? (m[1] ?? null) : null;
}

/**
 * 冷启动 URL → 表单 token。Linking 不可达（测试/受限环境）返回 null。
 * 热更新场景的 onLink 事件由后续卡按需订阅（首版只做冷启动入口）。
 */
export async function initialFormToken(): Promise<string | null> {
  try {
    // 延迟 require：避免 jest 环境加载 react-native 的 Linking 原生模块
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const {Linking} = require('react-native');
    const url: string | null = await Linking.getInitialURL();
    return extractFormTokenFromUrl(url);
  } catch {
    return null;
  }
}
