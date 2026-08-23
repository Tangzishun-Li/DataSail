/**
 * DataSail 移动端 — 启动登录态判定（A3，架构 §3）
 *
 * 流程：读 token → GET /api/auth/me 校验 → 有效进 MainTabs / 失效清 token 进 AuthStack。
 * 抽成纯异步函数供单测与 RootNavigator 复用；401 全局拦截由 client.ts authEvents
 * 承担（RootNavigator 订阅后切回 anonymous）。
 */

import {me} from '../api/auth';
import {getToken, setToken} from '../storage/secureStore';
import {nextAuthPhase} from '../screens/auth/loginLogic';
import type {AuthPhase} from '../screens/auth/loginLogic';

/**
 * 启动分流判定。永不 throw——任何异常都归为未登录（首启无后端可达时也能进登录页）。
 * token 存在但 me() 校验失败时顺带清掉失效 token。
 */
export async function resolveInitialAuthPhase(): Promise<AuthPhase> {
  let token: string | null = null;
  try {
    token = await getToken();
  } catch {
    return 'anonymous';
  }
  if (!token) {
    return 'anonymous';
  }
  try {
    await me();
    return nextAuthPhase(token, true);
  } catch {
    try {
      await setToken(null);
    } catch {
      // 清理失败也照常回登录页：下次请求会再次触发 401 清理
    }
    return 'anonymous';
  }
}
