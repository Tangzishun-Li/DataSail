// Run46-D 密码复杂度策略：改密页 / 用户管理建号表单的动态规则提示与即时校验。
// 与后端 settings_store.validate_password 同口径（最小长度 + 四类字符至少 3 类），
// 后端为最终裁决（422 detail），前端仅做即时反馈与提交拦截。
import type { PasswordPolicy } from '../types'

/** 规则提示文案（标签行 / 表单下方灰字提示用；复杂要求开启时叠加说明） */
export function passwordRuleText(policy: PasswordPolicy | null | undefined): string {
  const min = policy?.password_min_length ?? 8
  const base = `密码至少 ${min} 位`
  if (policy?.password_require_complex) {
    return `${base}，需包含大写字母、小写字母、数字、符号中的至少 3 类`
  }
  return base
}

/** 即时校验：通过返回 null，否则返回红字错误文案（与后端 422 detail 对齐） */
export function validatePasswordPolicy(
  policy: PasswordPolicy | null | undefined,
  pwd: string
): string | null {
  const min = policy?.password_min_length ?? 8
  if (pwd.length < min) {
    return `密码至少 ${min} 位`
  }
  if (pwd.length > 128) {
    return '密码最长 128 位'
  }
  if (policy?.password_require_complex) {
    const classes = [
      /[A-Z]/.test(pwd),
      /[a-z]/.test(pwd),
      /\d/.test(pwd),
      /[^A-Za-z0-9]/.test(pwd),
    ].filter(Boolean).length
    if (classes < 3) {
      return '密码需包含大写字母、小写字母、数字、符号中的至少 3 类'
    }
  }
  return null
}
