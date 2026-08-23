/**
 * D1 单测：表单填答纯逻辑（formLogic）——
 * 题型映射 / 答案初始化 / 条件显隐 / 本地校验 / 提交载荷过滤。
 * 校验规则镜像 backend/app/routers/form_public.py:205-426，
 * 用例覆盖路线图 D1 验收：必填、数字边界、题型渲染断言。
 */
import {
  buildSubmissionAnswers,
  initAnswers,
  isFieldVisible,
  makeNonce,
  renderKindOf,
  visibleRenderableFields,
} from '../src/screens/forms/formLogic';
import {validateAll, validateField} from '../src/screens/forms/formValidate';
import type {PublicFormField, PublicFormDefinition} from '../src/api/types';

function f(p: Partial<PublicFormField> & {id: string}): PublicFormField {
  return {type: 'text', label: p.id, ...p};
}

describe('renderKindOf（题型映射）', () => {
  it.each([
    ['text', 'known'],
    ['textarea', 'known'],
    ['number', 'known'],
    ['select', 'known'],
    ['radio', 'known'],
    ['checkbox', 'known'],
    ['multiselect', 'known'],
    ['date', 'known'],
    ['rating', 'known'],
    ['email', 'known'],
    ['url', 'known'],
    ['phone', 'known'],
    ['id_card', 'known'],
    ['money', 'known'],
    ['section', 'section'],
    ['divider', 'skip'],
    ['description', 'skip'],
    ['hidden', 'skip'],
    ['signature', 'fallback'],
    ['address', 'fallback'],
    ['file', 'fallback'],
    ['reference', 'fallback'],
    ['formula', 'formula'],
  ])('type=%s → %s', (type, kind) => {
    expect(renderKindOf({id: 'x', type, label: 'x'})).toBe(kind);
  });
});

describe('initAnswers（初值规则，镜像 FormFillPage.tsx:266-271）', () => {
  it('多选/勾选=空数组；rating=0；普通=空串；布局元素不建键', () => {
    const init = initAnswers([
      f({id: 'a'}),
      f({id: 'b', type: 'textarea'}),
      f({id: 'c', type: 'multiselect'}),
      f({id: 'd', type: 'checkbox'}),
      f({id: 'e', type: 'rating'}),
      f({id: 'sec', type: 'section'}),
      f({id: 'div', type: 'divider'}),
    ]);
    expect(init).toEqual({
      a: '',
      b: '',
      c: [],
      d: [],
      e: 0,
    });
  });
});

describe('条件显隐（form_public.py:428-477 镜像）', () => {
  const base = [f({id: 'q1'}), f({id: 'q2'})];
  const answers = {q1: 'yes', q2: 3};

  it.each([
    [{field_id: 'q1', operator: 'eq', value: 'yes'}, true],
    [{field_id: 'q1', operator: 'eq', value: 'no'}, false],
    [{field_id: 'q1', operator: 'neq', value: 'no'}, true],
    [{field_id: 'q1', operator: 'contains', value: 'es'}, true],
    [{field_id: 'q2', operator: 'gt', value: 2}, true],
    [{field_id: 'q2', operator: 'gt', value: 5}, false],
    [{field_id: 'q2', operator: 'lt', value: 5}, true],
  ] as const)('%j → %s', (cond, expected) => {
    expect(
      isFieldVisible({...f({id: 'target'}), conditions: [cond]}, answers),
    ).toBe(expected);
  });

  it('and 全满足才显示；or 任一满足即显示', () => {
    const conds = [
      {field_id: 'q1', operator: 'eq', value: 'yes'},
      {field_id: 'q2', operator: 'lt', value: 2},
    ] as const;
    expect(
      isFieldVisible(
        {...f({id: 't'}), conditions: [...conds], condition_logic: 'and'},
        answers,
      ),
    ).toBe(false);
    expect(
      isFieldVisible(
        {...f({id: 't'}), conditions: [...conds], condition_logic: 'or'},
        answers,
      ),
    ).toBe(true);
  });

  it('visible=false 恒隐藏（管理端手动隐藏字段）', () => {
    expect(isFieldVisible({...f({id: 't'}), visible: false}, answers)).toBe(
      false,
    );
  });

  it('visibleRenderableFields 保持 schema 原序并过滤隐藏/布局', () => {
    const condField: PublicFormField = {
      ...f({id: 'b'}),
      conditions: [{field_id: 'a', operator: 'eq', value: 'go'}],
    };
    const def: PublicFormDefinition = {
      title: 't',
      description: '',
      layout: {},
      fields: [f({id: 'a'}), f({id: 'sec', type: 'section'}), condField, f({id: 'c'})],
    };
    const vis = visibleRenderableFields(def, {a: 'go'});
    expect(vis.map(x => x.id)).toEqual(['a', 'sec', 'b', 'c']);
    expect(visibleRenderableFields(def, {a: ''}).map(x => x.id)).toEqual([
      'a',
      'sec',
      'c',
    ]);
  });
});

describe('validateAll / validateField（本地校验镜像后端规则）', () => {
  it('必填星标字段为空 → 「为必填项」；数组空同样拦截', () => {
    const fields = [f({id: 'name', required: true}), f({id: 'tags', type: 'checkbox', required: true})];
    const errs = validateAll(fields, initAnswers(fields));
    expect(errs.name).toBe('「name」为必填项');
    expect(errs.tags).toBe('「tags」为必填项');
  });

  it('数字边界：min/max 越界报错文案与后端一致', () => {
    const field = f({
      id: 'age',
      type: 'number',
      config: {min: 1, max: 120},
    });
    expect(validateField(field, 0)).toBe('「age」不能小于 1');
    expect(validateField(field, 121)).toBe('「age」不能大于 120');
    expect(validateField(field, 30)).toBeNull();
    expect(validateField(field, 'abc')).toBe('「age」需要是数字');
  });

  it('文本 max_length 与 pattern', () => {
    const field = f({
      id: 'code',
      config: {max_length: 4, pattern: '^A\\d+$'},
    });
    expect(validateField(field, 'ABCDEF')).toBe('「code」不能超过 4 个字符');
    expect(validateField(field, 'A12')).toBeNull();
    expect(validateField(field, 'B12')).toBe('「code」格式不正确');
  });

  it('单选非法值拦截；多选 min/max_select 拦截', () => {
    const radio = f({
      id: 'r',
      type: 'radio',
      config: {options: [{label: '是', value: 'yes'}, {label: '否', value: 'no'}]},
    });
    expect(validateField(radio, 'maybe')).toBe('「r」的选项无效');
    expect(validateField(radio, 'yes')).toBeNull();

    const multi = f({
      id: 'm',
      type: 'multiselect',
      config: {
        options: [{value: 'a'}, {value: 'b'}, {value: 'c'}],
        min_select: 2,
      },
    });
    expect(validateField(multi, ['a'])).toBe('「m」至少选择 2 项');
    expect(validateField(multi, ['a', 'b'])).toBeNull();
    expect(validateField(multi, ['a', 'zzz'] as never)).toContain('无效选项');
  });

  it('rating 区间默认 1-5；手机号/邮箱/身份证格式', () => {
    expect(validateField(f({id: 's', type: 'rating'}), 6)).toBe(
      '「s」需要在 1-5 之间',
    );
    expect(validateField(f({id: 'p', type: 'phone'}), '13800138000')).toBeNull();
    expect(validateField(f({id: 'p', type: 'phone'}), '123')).toContain(
      '格式不正确',
    );
    expect(validateField(f({id: 'e', type: 'email'}), 'a@b.co')).toBeNull();
    expect(validateField(f({id: 'e', type: 'email'}), 'a@b')).not.toBeNull();
    // GB 11643-1999 校验位：合法样例身份证
    expect(
      validateField(
        f({id: 'ic', type: 'id_card'}),
        '11010519491231002X',
      ),
    ).toBeNull();
    expect(validateField(f({id: 'ic', type: 'id_card'}, ), '110105194912310021')).toBe(
      '「ic」身份证校验位不正确',
    );
  });

  it('日期 YYYY-MM-DD 格式与 min/max 边界', () => {
    const d = f({id: 'd', type: 'date', config: {min_date: '2026-01-01', max_date: '2026-12-31'}});
    expect(validateField(d, '2026-06-01')).toBeNull();
    expect(validateField(d, '2025-06-01')).toBe('「d」不能早于 2026-01-01');
    expect(validateField(d, '2027-06-01')).toBe('「d」不能晚于 2026-12-31');
    expect(validateField(d, '06/01')).toBe('「d」日期格式不正确');
  });

  it('隐藏字段跳过校验（条件不满足时不因必填拦截提交）', () => {
    const condField: PublicFormField = {
      ...f({id: 'extra', required: true}),
      conditions: [{field_id: 'trigger', operator: 'eq', value: 'show'}],
    };
    const fields = [f({id: 'trigger'}), condField];
    expect(validateAll(fields, {trigger: '', extra: ''})).toEqual({});
    expect(Object.keys(validateAll(fields, {trigger: 'show', extra: ''}))).toEqual(['extra']);
  });
});

describe('buildSubmissionAnswers（只送可见非空答案）', () => {
  it('过滤空串/空数组/未作答/隐藏字段', () => {
    const condField: PublicFormField = {
      ...f({id: 'hid', required: true}),
      conditions: [{field_id: 'a', operator: 'eq', value: 'x'}],
    };
    const fields = [
      f({id: 'a'}),
      f({id: 'arr', type: 'checkbox'}),
      condField,
      f({id: 'sec', type: 'section'}),
    ];
    const answers = {a: 'ok', arr: [], hid: '', sec: undefined} as never;
    expect(buildSubmissionAnswers(fields, answers)).toEqual({a: 'ok'});
  });

  it('数字 0 与字符串 "0" 是有效值不被误删', () => {
    const fields = [f({id: 'n', type: 'number'})];
    expect(buildSubmissionAnswers(fields, {n: 0})).toEqual({n: 0});
    expect(buildSubmissionAnswers(fields, {n: '0'})).toEqual({n: '0'});
  });
});

describe('makeNonce（幂等键）', () => {
  it('同一次意图可复用；不同次生成不同 key；长度 ≤64', () => {
    const a = makeNonce();
    const b = makeNonce();
    expect(a).not.toBe(b);
    expect(a.length).toBeLessThanOrEqual(64);
    expect(a.startsWith('nonce-')).toBe(true);
  });
});
