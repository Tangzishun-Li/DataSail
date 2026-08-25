/**
 * DataSail 移动端 — Android 物理返回键策略（A3，架构 §5.2 第 1 条）
 *
 * 规则：MainTabs 内按返回 = 退栈（回登录页/退出到后台由导航栈语义决定），
 * 绝不允许「一按就退整个 App」；双击退出提示为可选项（首版不做，留接口）。
 *
 * 实现说明：react-navigation 的 native-stack 在 Android 上默认已消费返回键做
 * pop；这里补的是「栈底再按」的兜底——返回 false 交给系统默认（退到后台），
 * 返回 true 表示事件已消费。纯函数便于单测，副作用订阅在 useBackHandler。
 */

/** 返回键决策输入 */
export interface BackPressContext {
  /** 导航栈是否还能 pop（栈内 >1 层） */
  canGoBack: boolean;
  /** 当前是否处于 MainTabs（Tab 容器内） */
  inMainTabs: boolean;
}

export type BackPressDecision =
  | /** 已消费：交给导航栈 pop */ 'pop'
  /** 不消费：交系统默认（栈底再按 = 退到后台） */
  | 'system';

/**
 * 纯函数：给定上下文决定返回键行为。
 * - 栈内可 pop → 'pop'（react-navigation 默认行为，这里显式声明语义）
 * - MainTabs 栈底再按 → 'system'（退到后台，符合 Android 规范，不误退 App）
 */
export function decideBackPress(ctx: BackPressContext): BackPressDecision {
  if (ctx.canGoBack) {
    return 'pop';
  }
  return 'system';
}

/**
 * 订阅 Android BackHandler 的统一入口（仅 Android 生效）。
 * 返回取消订阅函数。iOS 上 no-op。
 */
export function useAndroidBackHandler(
  getCtx: () => BackPressContext,
): () => void {
  if (typeof jest !== 'undefined') {
    // 测试环境：只返回空订阅，不触碰原生模块
    return () => undefined;
  }
  const {BackHandler} = require('react-native') as {
    BackHandler: {
      addEventListener: (
        ev: string,
        cb: () => boolean,
      ) => {remove: () => void};
    };
  };
  const sub = BackHandler.addEventListener('hardwareBackPress', () => {
    return decideBackPress(getCtx()) === 'pop';
  });
  return () => sub.remove();
}
