/**
 * DataSail 移动端 — token / 服务器地址持久化（A2）
 *
 * 冻结签名：docs/iterations/android-app/02-轨道文本.md §4.1。
 * M0 用 AsyncStorage（架构 §1：密钥类留接口，后续可换 expo-secure-store 等实现）。
 */

import AsyncStorage from '@react-native-async-storage/async-storage';

const TOKEN_KEY = 'datasail_token';
const BASE_URL_KEY = 'datasail_base_url';

/** 默认服务器地址占位（真机局域网直连 PC 后端；Settings/登录页可改） */
export const DEFAULT_BASE_URL = 'http://192.168.1.100:8000';

/** 冻结签名：getToken(): Promise<string | null> */
export async function getToken(): Promise<string | null> {
  try {
    return await AsyncStorage.getItem(TOKEN_KEY);
  } catch {
    // 存储层异常不阻断业务：视作未登录
    return null;
  }
}

/** 冻结签名：setToken(t: string | null): Promise<void> */
export async function setToken(t: string | null): Promise<void> {
  try {
    if (t === null) {
      await AsyncStorage.removeItem(TOKEN_KEY);
    } else {
      await AsyncStorage.setItem(TOKEN_KEY, t);
    }
  } catch (e) {
    if (__DEV__) {
      console.warn('[secureStore] setToken failed', e);
    }
  }
}

/** 冻结签名：getBaseUrl(): Promise<string> —— 无值返回默认占位 */
export async function getBaseUrl(): Promise<string> {
  try {
    const v = await AsyncStorage.getItem(BASE_URL_KEY);
    return v && v.trim() !== '' ? v : DEFAULT_BASE_URL;
  } catch {
    return DEFAULT_BASE_URL;
  }
}

/** 冻结签名：setBaseUrl(u: string): Promise<void> */
export async function setBaseUrl(u: string): Promise<void> {
  try {
    await AsyncStorage.setItem(BASE_URL_KEY, u.replace(/\/+$/, ''));
  } catch (e) {
    if (__DEV__) {
      console.warn('[secureStore] setBaseUrl failed', e);
    }
  }
}
