/**
 * Jest 全局 setup：
 * 1) AsyncStorage 官方 jest mock —— 原生模块在 node 环境不可用，
 *    mock 为内存实现后 secureStore 的真实逻辑照常受测；
 * 2) 导航库测试替身（A3）—— @react-navigation/* 是 ESM 包 + 依赖原生模块，
 *    node/jest 无法直接加载；用「最小行为模拟器」整体替换：
 *    NavigationContainer 直通；Navigator 真实调用 Screen 的 children() 函数
 *    或 component 组件（与真库语义一致：Screen 自己不渲染）。
 *    这样 App 壳在三种登录阶段都能渲染出可断言的树。
 *    注意：jest.mock 工厂内只允许引用 mock* 前缀变量，故全部延迟 require。
 */
import mockAsyncStorage from '@react-native-async-storage/async-storage/jest/async-storage-mock';

jest.mock('@react-native-async-storage/async-storage', () =>
  mockAsyncStorage,
);

const mockMakeNavigatorModule = () => {
  const React = require('react');
  const {View} = require('react-native');
  const MockScreen = () => null;
  const MockNavigator = props => {
    const kids = React.Children.toArray(props.children ?? []).filter(Boolean);
    const rendered = kids.map((child, i) => {
      if (!React.isValidElement(child)) {
        return null;
      }
      const p = child.props || {};
      let content = null;
      if (typeof p.children === 'function') {
        content = p.children();
      } else if (p.component) {
        content = React.createElement(p.component, {});
      }
      return React.createElement(View, {key: i}, content);
    });
    return React.createElement(View, {testID: 'nav-emulator'}, rendered);
  };
  const stack = () => ({Navigator: MockNavigator, Screen: MockScreen});
  return {
    createNativeStackNavigator: stack,
    createBottomTabNavigator: stack,
  };
};

jest.mock('@react-navigation/native', () => ({
  NavigationContainer: props => (props ? props.children : null) ?? null,
  // B1 追加（卡内报备的最小 mock 扩展）：Dashboard「全部›」跳监控 Tab 消费
  useNavigation: () => ({navigate: jest.fn()}),
}));
jest.mock('@react-navigation/native-stack', () =>
  mockMakeNavigatorModule(),
);
jest.mock('@react-navigation/bottom-tabs', () =>
  mockMakeNavigatorModule(),
);
