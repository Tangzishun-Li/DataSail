/**
 * DataSail — 安卓客户端入口（A3 接管）
 *
 * M0 起挂载导航壳（AuthStack ↔ MainTabs）；品牌色取自 theme token 冻结值。
 * A1 的最小占位壳已完成使命，由本文件替换。
 */

import React from 'react';
import {SafeAreaView, StatusBar, StyleSheet} from 'react-native';

import {RootNavigator} from './src/navigation/RootNavigator';
import {colors} from './src/theme';

function App(): React.JSX.Element {
  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="dark-content" />
      <RootNavigator />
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
