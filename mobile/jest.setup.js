/**
 * Jest 全局 setup（A2）：
 * 1) AsyncStorage 官方 jest mock —— 原生模块在 node 环境不可用，
 *    mock 为内存实现后 secureStore 的真实逻辑照常受测；
 * 2) 统一静默 RN deprecation 噪音。
 */
import mockAsyncStorage from '@react-native-async-storage/async-storage/jest/async-storage-mock';

jest.mock('@react-native-async-storage/async-storage', () =>
  mockAsyncStorage,
);
