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

/* ---------------- 组织上下文持久化（orgspace P4-J） ---------------- */

/**
 * 当前组织 id 的 AsyncStorage 键（与 Web 端 localStorage.current_org_id 同名同义，
 * 契约来源：frontend/src/api/client.ts CURRENT_ORG_KEY）。
 * client.request() 每次请求现读注入 X-Org-Id；切组织 = 改这里 + 刷新（00 文档 §7）。
 */
const CURRENT_ORG_KEY = 'current_org_id';

/**
 * 冻结签名：getCurrentOrgId(): Promise<number | null>
 *
 * 当前选中组织 id；null = 个人空间（不带 X-Org-Id 头，后端按个人空间裁决）。
 * 脏值/非正整数一律视为个人空间——本地手改存储不产生伪造头
 * （后端每次请求仍实查 org_members 校验成员资格，00 文档 §9）。
 */
export async function getCurrentOrgId(): Promise<number | null> {
  try {
    const raw = await AsyncStorage.getItem(CURRENT_ORG_KEY);
    if (!raw) {
      return null;
    }
    const n = Number(raw);
    return Number.isInteger(n) && n > 0 ? n : null;
  } catch {
    // 存储层异常不阻断业务：按个人空间处理（与 getToken 同兜底哲学）
    return null;
  }
}

/** 切换组织上下文：null = 回到个人空间并清除存储（语义对齐 setCurrentOrgId）。 */
export async function setCurrentOrgId(orgId: number | null): Promise<void> {
  try {
    if (orgId === null) {
      await AsyncStorage.removeItem(CURRENT_ORG_KEY);
    } else {
      await AsyncStorage.setItem(CURRENT_ORG_KEY, String(orgId));
    }
  } catch (e) {
    if (__DEV__) {
      console.warn('[secureStore] setCurrentOrgId failed', e);
    }
  }
}
