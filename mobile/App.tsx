/**
 * DataSail — 安卓客户端入口（A3 接管；D1 增量：公开表单深链分流；X3 增量：组织邀请深链）
 *
 * M0 起挂载导航壳（AuthStack ↔ MainTabs）；品牌色取自 theme token 冻结值。
 * D1：分享链接 /form/{token} 唤起 App 时直接进入公开填答流（免登录），
 * 其余场景维持原登录态分流。
 * X3：datasail://invite/{token}（扫码）唤起时进组织邀请接受屏；两种深链
 * 互斥，邀请链接优先级低于公开表单（同一 URL 不会同时匹配两者）。
 */

import React, {useEffect, useState} from 'react';
import {SafeAreaView, StatusBar, StyleSheet} from 'react-native';

import {RootNavigator} from './src/navigation/RootNavigator';
import {initialFormToken} from './src/navigation/deepLinks';
import {initialInviteToken} from './src/navigation/inviteDeepLinks';
import {colors} from './src/theme';

function App(): React.JSX.Element {
  // 冷启动深链探测：undefined=探测中 / null=常规启动 / string=对应流 token
  const [formToken, setFormToken] = useState<string | null | undefined>(
    undefined,
  );
  const [inviteToken, setInviteToken] = useState<string | null | undefined>(
    undefined,
  );

  useEffect(() => {
    let alive = true;
    // X3 邀请深链与 D1 表单深链并行探测（各自 try/catch 归 null，互不阻塞）
    initialInviteToken().then(token => {
      if (alive) {
        setInviteToken(token);
      }
    });
    initialFormToken().then(token => {
      if (alive) {
        setFormToken(token);
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  const booting = formToken === undefined || inviteToken === undefined;

  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="dark-content" />
      {booting ? (
        // 深链探测是纯本地异步（无网络），毫秒级落定；期间保持品牌底色
        <SafeAreaView style={styles.container} />
      ) : (
        <RootNavigator
          initialPhase={
            formToken
              ? 'form-flow'
              : inviteToken
                ? 'invite-flow'
                : undefined
          }
          initialFormToken={formToken ?? undefined}
          initialInviteToken={inviteToken ?? undefined}
        />
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.bg,
  },
});

export default App;
