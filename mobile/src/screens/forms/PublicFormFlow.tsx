/**
 * DataSail 移动端 — 公开表单流导航宿主（D1）
 *
 * 轨道文本 §4.3：FormFill(params:{token}) / FormSuccess(params:{token}) 是
 * RootNavigator 根栈的独立路由（公开流，不在 MainTabs 内）。本组件作为
 * 这两条路由的共享屏幕容器，内部维护「填写 → 成功」的阶段切换：
 *
 *   - 提交成功：切 FormSuccess（记录后端 responseId）；
 *   - 再填一份：fillKey++ 强制 FormFill 重挂载（答案/错误/滚动位置全量
 *     reset 回 schema 初值），同 token 不重新拉取逻辑变化（拉取在屏内）；
 *   - 完成：onExit 回调（父层决定退栈或回初始路由）。
 *
 * 单文件承载两路由内容的好处：FormFill 的 answers 状态提升到本层之外
 * 仍不丢——阶段切换不经过导航器 push/pop，避免 Android 物理返回键在
 * Fill↔Success 间来回穿梭导致重复提交入口。
 */

import React, {useState} from 'react';
import {StyleSheet, View} from 'react-native';

import {FormFillScreen} from './FormFillScreen';
import {FormSuccessScreen} from './FormSuccessScreen';
import {colors} from '../../theme';

export interface PublicFormFlowProps {
  token: string;
  /** 公开流结束（成功页点「完成」）后的收尾回调 */
  onExit: () => void;
}

type Stage = 'fill' | 'success';

export function PublicFormFlow({
  token,
  onExit,
}: PublicFormFlowProps): React.JSX.Element {
  const [stage, setStage] = useState<Stage>('fill');
  const [responseId, setResponseId] = useState<number | undefined>(undefined);
  /** 再填一份 = key 自增强制重挂 FormFill（reset 语义） */
  const [fillKey, setFillKey] = useState(0);

  if (stage === 'fill') {
    return (
      <View style={styles.flex}>
        <FormFillScreen
          key={fillKey}
          token={token}
          onSubmitted={() => setStage('success')}
        />
      </View>
    );
  }
  return (
    <View style={styles.flex}>
      <FormSuccessScreen
        token={token}
        responseId={responseId}
        onFillAgain={() => {
          setResponseId(undefined);
          setFillKey(k => k + 1);
          setStage('fill');
        }}
        onDone={onExit}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  flex: {
    flex: 1,
    backgroundColor: colors.bg,
  },
});
