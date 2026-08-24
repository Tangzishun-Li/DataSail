/**
 * DataSail 移动端 — 表单公开填答 API（D1）
 *
 * 路由核对来源：backend/app/routers/form_public.py（prefix="/form"，
 * form_public.py:30 —— 公开域不带 /api 前缀；main.py:114 挂载）。
 * 该域无需鉴权（token 哈希匹配 form_shares，form_public.py:83-92），
 * 全部请求 auth:false —— 不注入 Bearer、401 不触发全局登出事件。
 *
 *   - getPublicForm     GET  /form/{token}            form_public.py:741
 *   - submitResponse    POST /form/{token}/responses   form_public.py:832
 *       · x-idempotency-key 幂等键头（form_public.py:849-860）：同 key 重放
 *         返回首次结果不重复计数——网络失败重试用同一 nonce 防重复提交
 *       · 400 detail={"errors": [...]}（form_public.py:898）→ 归一为
 *         FormSubmitError 携带逐条文案数组
 *   - getCaptcha        GET  /form/{token}/captcha    form_public.py:1001
 */

import {request} from './client';
import type {
  FormCaptcha,
  PublicFormDefinition,
  ResponseCreated,
  ResponseSubmitRequest,
} from './types';

/** 提交被后端字段级校验拒绝（400 + detail.errors 数组）。 */
export class FormSubmitError extends Error {
  /** 后端逐条校验文案（form_public.py:898 detail.errors） */
  errors: string[];

  constructor(errors: string[]) {
    super(errors[0] ?? '提交失败');
    this.name = 'FormSubmitError';
    this.errors = errors;
  }
}

/** 获取表单公开定义。来源: form_public.py:741-829 */
export function getPublicForm(token: string): Promise<PublicFormDefinition> {
  return request<PublicFormDefinition>(
    `/form/${encodeURIComponent(token)}`,
    {auth: false},
  );
}

/**
 * 提交表单回复。来源: form_public.py:832-998。
 *
 * @param idempotencyKey 幂等键（≤64 字符，form_public.py:849 截断）：
 *   同一次「意图提交」的重试必须复用同一 key，成功后才换新。
 */
export async function submitResponse(
  token: string,
  body: ResponseSubmitRequest,
  idempotencyKey: string,
): Promise<ResponseCreated> {
  try {
    return await request<ResponseCreated>(
      `/form/${encodeURIComponent(token)}/responses`,
      {
        method: 'POST',
        body: JSON.stringify(body),
        headers: {'x-idempotency-key': idempotencyKey},
        auth: false,
      },
    );
  } catch (e) {
    // 400 + detail.errors → 结构化校验错误（保留原文案给 UI 逐条展示）
    if (
      e instanceof Error &&
      'kind' in e &&
      (e as {kind?: string; status?: number}).status === 400
    ) {
      const raw = (e as unknown as {message: string}).message;
      throw new FormSubmitError([raw]);
    }
    throw e;
  }
}

/** 获取图形验证码（仅 require_captcha=true 的表单）。来源: form_public.py:1001-1015 */
export function getCaptcha(token: string): Promise<FormCaptcha> {
  return request<FormCaptcha>(`/form/${encodeURIComponent(token)}/captcha`, {
    auth: false,
  });
}
