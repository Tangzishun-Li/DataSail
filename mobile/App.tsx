/**
 * DataSail — 安卓客户端入口（A1 工程脚手架）
 *
 * M0 阶段最小壳：仅展示品牌占位文案，验证 JS→原生渲染链路与门禁可用。
 * 导航壳 / 设计系统由 A3 接管；此处颜色字面量取自架构 §5.1 token 冻结值。
 */

import React from 'react';
import {
  SafeAreaView,
  StatusBar,
  StyleSheet,
  Text,
  View,
} from 'react-native';

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#f5f7fa',
  },
  center: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  brand: {
    fontSize: 34,
    fontWeight: '700',
    color: '#2563eb',
    letterSpacing: 1,
  },
  tagline: {
    marginTop: 8,
    fontSize: 14,
    color: '#6b7280',
  },
});

function App(): React.JSX.Element {
  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="dark-content" />
      <View style={styles.center}>
        <Text style={styles.brand}>DataSail</Text>
        <Text style={styles.tagline}>移动工作台 · 脚手架就绪</Text>
      </View>
    </SafeAreaView>
  );
}

export default App;
