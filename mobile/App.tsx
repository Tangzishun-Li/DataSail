/**
 * DataSail — 安卓客户端入口（A3 接管；D1 增量：公开表单深链分流）
 *
 * M0 起挂载导航壳（AuthStack ↔ MainTabs）；品牌色取自 theme token 冻结值。
 * D1：分享链接 /form/{token} 唤起 App 时直接进入公开填答流（免登录），
 * 其余场景维持原登录态分流。
 */

import React, {useEffect, useState} from 'react';
import {SafeAreaView, StatusBar, StyleSheet} from 'react-native';

import {RootNavigator} from './src/navigation/RootNavigator';
import {initialFormToken} from './src/navigation/deepLinks';
import {colors} from './src/theme';

function App(): React.JSX.Element {
  // 冷启动深链：/form/{token} → 公开表单流（null = 常规启动）
  const [formToken, setFormToken] = useState<string | null | undefined>(
    undefined,
  );

  useEffect(() => {
    let alive = true;
    initialFormToken().then(token => {
      if (alive) {
        setFormToken(token);
      }
    });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="dark-content" />
      {formToken === undefined ? (
        // 深链探测是纯本地异步（无网络），毫秒级落定；期间保持品牌底色
        <SafeAreaView style={styles.container} />
      ) : (
        <RootNavigator
          initialPhase={formToken ? 'form-flow' : undefined}
          initialFormToken={formToken ?? undefined}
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
