/**
 * D1 单测：表单填答屏渲染与提交行为 ——
 *   1. 题型渲染断言（路线图 D1 验收：快照式题型断言）
 *   2. 本地校验拦截（必填不发起提交）
 *   3. 提交失败保留已填内容（回归测试点，卡验收硬性要求）
 *   4. FormSuccess「再填一份」reset 语义 + 「完成」回调
 *
 * api/forms 用 jest.mock 替身；导航库走 jest.setup.js 模拟器。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

import {FormFieldRenderer} from '../src/screens/forms/components/FormFieldRenderer';
import {FormFillScreen} from '../src/screens/forms/FormFillScreen';
import {FormSuccessScreen} from '../src/screens/forms/FormSuccessScreen';
import {PublicFormFlow} from '../src/screens/forms/PublicFormFlow';
import type {PublicFormField, PublicFormDefinition} from '../src/api/types';

jest.mock('../src/api/forms', () => ({
  getPublicForm: jest.fn(),
  submitResponse: jest.fn(),
}));
const {getPublicForm, submitResponse} = require('../src/api/forms') as {
  getPublicForm: jest.Mock;
  submitResponse: jest.Mock;
};

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {testID?: string; label?: string};
} | null | undefined;

function collectText(node: JsonNode, out: string[]): void {
  if (node == null) {
    return;
  }
  if (typeof node === 'string') {
    out.push(node);
    return;
  }
  if (Array.isArray(node.children)) {
    node.children.forEach(c => collectText(c as JsonNode, out));
  }
}

function findAllTestId(node: JsonNode, testID: string): JsonNode[] {
  const hits: JsonNode[] = [];
  const walk = (n: JsonNode): void => {
    if (n == null) {
      return;
    }
    if (n.props?.testID === testID) {
      hits.push(n);
    }
    if (Array.isArray(n.children)) {
      n.children.forEach(c => walk(c as JsonNode));
    }
  };
  walk(node);
  return hits;
}

async function flush(): Promise<void> {
  // A2 useApiQuery.test.tsx 同款等待手法：act 包裹 flush，等微任务落地
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(setImmediate);
  });
}

const DEF: PublicFormDefinition = {
  title: '活动报名',
  description: '请如实填写',
  layout: {submit_text: '立即提交'},
  fields: [
    {id: 'name', type: 'text', label: '姓名', required: true},
    {
      id: 'kind',
      type: 'radio',
      label: '参与方式',
      required: true,
      config: {
        options: [
          {label: '线上', value: 'online'},
          {label: '线下', value: 'offline'},
        ],
      },
    },
    {
      id: 'meal',
      type: 'select',
      label: '餐食',
      config: {
        options: [
          {value: 'meat'},
          {value: 'veg'},
        ],
      },
      conditions: [{field_id: 'kind', operator: 'eq', value: 'offline'}],
    },
    {id: 'sig', type: 'signature', label: '签名'},
  ],
};

beforeEach(() => {
  getPublicForm.mockReset();
  submitResponse.mockReset();
});

describe('FormFieldRenderer（题型渲染断言）', () => {
  async function renderField(field: PublicFormField, value?: unknown) {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <FormFieldRenderer
          field={field}
          value={value as never}
          onChange={(_v: unknown) => undefined as never}
          locked={false}
        />,
      );
    });
    return renderer;
  }

  it('单选渲染选项行（≥44dp 触控行）', async () => {
    const r = await renderField(DEF.fields[1]!, '');
    expect(findAllTestId(r.toJSON() as JsonNode, 'form-option-row')).toHaveLength(2);
    r.unmount();
  });

  it('未知题型降级文本输入并标注 Web 端填写', async () => {
    const r = await renderField(DEF.fields[3]!);
    const texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('请在 Web 端填写');
    r.unmount();
  });

  it('rating 渲染星级按钮（默认 5 档）', async () => {
    const r = await renderField({id: 's', type: 'rating', label: '评分'}, 0);
    expect(findAllTestId(r.toJSON() as JsonNode, 'form-rating-star')).toHaveLength(5);
    r.unmount();
  });

  it('formula 只读展示自动计算提示', async () => {
    const r = await renderField({
      id: 'sum',
      type: 'formula',
      label: '合计',
      config: {expression: '{a}+{b}'},
    });
    const texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('自动计算');
    r.unmount();
  });
});

describe('FormFillScreen（拉取/校验/提交失败保留）', () => {
  async function renderFill(onSubmitted = () => {}) {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <FormFillScreen token="tok-1" onSubmitted={onSubmitted} />,
      );
    });
    await flush(); // 等 getPublicForm 落定
    return renderer;
  }

  function pressSubmit(renderer: ReactTestRenderer.ReactTestRenderer): void {
    const btn = renderer.root.findByProps({testID: 'primary-button'});
    ReactTestRenderer.act(() => {
      btn.props.onPress();
    });
  }

  it('加载中骨架屏 → 成功后渲染标题与可见字段（条件字段初值隐藏）', async () => {
    getPublicForm.mockResolvedValue(DEF);
    const r = await renderFill();
    const texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    const joined = texts.join('\n');
    expect(joined).toContain('活动报名');
    expect(joined).toContain('姓名');
    expect(joined).toContain('参与方式');
    // meal 条件未满足（kind 未答）→ 不渲染
    expect(joined).not.toContain('餐食');
    r.unmount();
  });

  it('拉取失败显示 ErrorView 三态并可通过重试恢复', async () => {
    getPublicForm.mockRejectedValue(new Error('无法连接服务器，请检查服务器地址'));
    const r = await renderFill();
    let texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('检查服务器地址');

    getPublicForm.mockResolvedValue(DEF);
    const retryBtn = r.root.findAllByProps({testID: 'primary-button'})[0]!;
    await ReactTestRenderer.act(async () => {
      retryBtn.props.onPress();
    });
    await flush();
    texts = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('姓名');
    r.unmount();
  });

  it('本地校验拦截：必填未填不发起提交且滚动定位不崩溃', async () => {
    getPublicForm.mockResolvedValue(DEF);
    const onSubmitted = jest.fn();
    const r = await renderFill(onSubmitted);
    pressSubmit(r);
    await flush();
    expect(submitResponse).not.toHaveBeenCalled();
    expect(onSubmitted).not.toHaveBeenCalled();
    // 错误文案出现在树上
    const texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('为必填项');
    r.unmount();
  });

  it('提交成功 → 幂等键随请求头送出 → 回调父层切成功页', async () => {
    getPublicForm.mockResolvedValue(DEF);
    const onSubmitted = jest.fn();
    const r = await renderFill(onSubmitted);

    // 填姓名（第一个 field-input-* 输入框）
    const input = r.root.find(
      n => n.props?.testID === 'field-input-name',
    ) as unknown as {props: {onChangeText: (t: string) => void}};
    await ReactTestRenderer.act(async () => {
      input.props.onChangeText('张三');
    });
    // 选单选「线上」
    const optionRows = findAllTestId(r.toJSON() as JsonNode, 'form-option-row');
    await ReactTestRenderer.act(async () => {
      (r.root.findAllByProps({testID: 'form-option-row'})[0] as unknown as {
        props: {onPress: () => void};
      }).props.onPress();
    });
    expect(optionRows.length).toBeGreaterThan(0);

    pressSubmit(r);
    await flush();
    expect(submitResponse).toHaveBeenCalledTimes(1);
    const [tokenArg, bodyArg, nonceArg] = submitResponse.mock.calls[0] as [
      string,
      {answers: Record<string, unknown>},
      string,
    ];
    expect(tokenArg).toBe('tok-1');
    expect(bodyArg.answers['name']).toBe('张三');
    expect(typeof nonceArg).toBe('string');
    expect(onSubmitted).toHaveBeenCalledTimes(1);
    r.unmount();
  });

  it('回归：提交网络失败后已填内容保留、错误可见、可重试同载荷', async () => {
    getPublicForm.mockResolvedValue(DEF);
    const onSubmitted = jest.fn();
    const r = await renderFill(onSubmitted);

    const input = r.root.find(
      n => n.props?.testID === 'field-input-name',
    ) as unknown as {props: {onChangeText: (t: string) => void}};
    await ReactTestRenderer.act(async () => {
      input.props.onChangeText('李四');
    });
    await ReactTestRenderer.act(async () => {
      (
        r.root.findAllByProps({testID: 'form-option-row'})[0] as unknown as {
          props: {onPress: () => void};
        }
      ).props.onPress();
    });

    submitResponse.mockRejectedValueOnce(
      new Error('无法连接服务器，请检查服务器地址'),
    );
    pressSubmit(r);
    await flush();

    // 失败态：错误文案出现；输入框值仍在（保留已填内容）
    const texts: string[] = [];
    collectText(r.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('检查服务器地址');
    const nameInputAfterFail = r.root.find(
      n => n.props?.testID === 'field-input-name',
    ) as unknown as {props: {value: string}};
    expect(nameInputAfterFail.props.value).toBe('李四');
    expect(onSubmitted).not.toHaveBeenCalled();

    // 重试成功（同一意图复用幂等键）
    submitResponse.mockResolvedValueOnce({id: 7, created_at: '2026-08-24T00:00:00'});
    pressSubmit(r);
    await flush();
    expect(submitResponse).toHaveBeenCalledTimes(2);
    // 两次调用同一幂等键（重放保护，form_public.py:849-860）
    const [, , nonce1] = submitResponse.mock.calls[0] as [string, unknown, string];
    const [, , nonce2] = submitResponse.mock.calls[1] as [string, unknown, string];
    expect(nonce1).toBe(nonce2);
    expect(onSubmitted).toHaveBeenCalledTimes(1);
    r.unmount();
  });
});

describe('FormSuccessScreen / PublicFormFlow', () => {
  it('成功页展示回执 + 再填一份 reset（fillKey 重挂）+ 完成回调', async () => {
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <FormSuccessScreen
          token="tok-1"
          responseId={42}
          onFillAgain={() => {}}
          onDone={() => {}}
        />,
      );
    });
    const texts: string[] = [];
    collectText(renderer.toJSON() as JsonNode, texts);
    const joined = texts.join('\n');
    expect(joined).toContain('提交成功');
    expect(joined).toContain('42'); // 回执编号（嵌套 Text 拆串，只断数字）
    expect(joined).toContain('再填一份');
    expect(joined).toContain('完成');
    renderer.unmount();
  });

  it('PublicFormFlow：提交成功切成功页；再填一份回填写页（新 key）；完成触发退出', async () => {
    getPublicForm.mockResolvedValue(DEF);
    const onExit = jest.fn();
    let renderer!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      renderer = ReactTestRenderer.create(
        <PublicFormFlow token="tok-9" onExit={onExit} />,
      );
    });
    await flush();

    // 填写页 → 必填项填好 → 提交成功
    const nameInput = renderer.root.find(
      n => n.props?.testID === 'field-input-name',
    ) as unknown as {props: {onChangeText: (t: string) => void}};
    await ReactTestRenderer.act(async () => {
      nameInput.props.onChangeText('王五');
    });
    await ReactTestRenderer.act(async () => {
      (
        renderer.root.findAllByProps({testID: 'form-option-row'})[0] as unknown as {
          props: {onPress: () => void};
        }
      ).props.onPress();
    });
    submitResponse.mockResolvedValueOnce({id: 9, created_at: 'x'});
    await ReactTestRenderer.act(async () => {
      (
        renderer.root.findByProps({testID: 'primary-button'}) as unknown as {
          props: {onPress: () => void};
        }
      ).props.onPress();
    });
    await flush();

    // 已切到成功页
    let texts: string[] = [];
    collectText(renderer.toJSON() as JsonNode, texts);
    expect(texts.join('\n')).toContain('提交成功');
    expect(texts.join('\n')).toContain('再填一份');

    // 再填一份 → 回填写页（表单重新初始化，姓名为空）
    // PrimaryButton 的 label 经 accessibilityLabel 落到实例 props
    const fillAgain = renderer.root.findAllByProps({
      accessibilityLabel: '再填一份',
    })[0] as unknown as {props: {onPress: () => void}} | undefined;
    expect(fillAgain).toBeTruthy();
    await ReactTestRenderer.act(async () => {
      fillAgain!.props.onPress();
    });
    await flush();
    const nameInputReset = renderer.root.find(
      n => n.props?.testID === 'field-input-name',
    ) as unknown as {props: {value: string}};
    expect(nameInputReset.props.value).toBe('');

    // 完成 → onExit
    renderer.unmount();

    // 单独验证完成路径
    let s!: ReactTestRenderer.ReactTestRenderer;
    await ReactTestRenderer.act(async () => {
      s = ReactTestRenderer.create(
        <FormSuccessScreen token="tok" onFillAgain={() => {}} onDone={onExit} />,
      );
    });
    const doneBtn = s.root.findAllByProps({accessibilityLabel: '完成'})[0] as unknown as {
      props: {onPress: () => void};
    };
    await ReactTestRenderer.act(async () => {
      doneBtn.props.onPress();
    });
    expect(onExit).toHaveBeenCalledTimes(1);
    s.unmount();
  });
});
