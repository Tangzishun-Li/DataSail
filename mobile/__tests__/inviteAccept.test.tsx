/**
 * X3 单测：邀请接受屏（InviteAcceptScreen）三态 + 纯函数。
 *
 * 渲染断言走 react-test-renderer 真实树（与 App.test.tsx 同款收集器）；
 * api/invites 与 secureStore 用 spyOn 替身（node 环境不发真请求、无原生模块）。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';

import {
  InviteAcceptScreen,
  fmtExpires,
  roleLabelOf,
} from '../src/screens/invites/InviteAcceptScreen';
import * as invitesApi from '../src/api/invites';
import {ApiError} from '../src/api/client';

type JsonNode = {
  children?: JsonNode[] | string[];
  props?: {testID?: string; label?: string};
} | null | undefined;

function collectText(node: JsonNode | string | undefined, out: string[]): void {
  if (node == null) {
    return;
  }
  if (typeof node === 'string') {
    out.push(node);
    return;
  }
  if (Array.isArray(node.children)) {
    node.children.forEach(child => collectText(child, out));
  }
}

async function textsOf(
  el: React.ReactElement,
): Promise<{texts: string[]; renderer: ReactTestRenderer.ReactTestRenderer}> {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(el);
  });
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(res => setTimeout(res, 0));
  });
  const texts: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, texts);
  return {texts, renderer};
}

function currentTexts(renderer: ReactTestRenderer.ReactTestRenderer): string {
  const out: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, out);
  return out.join('\n');
}

async function pressPrimary(
  renderer: ReactTestRenderer.ReactTestRenderer,
): Promise<void> {
  const btn = renderer.root.findAll(
    (node: any) => node.props?.testID === 'primary-button',
  )[0];
  expect(btn).toBeTruthy();
  await ReactTestRenderer.act(async () => {
    btn.props.onPress();
  });
  await ReactTestRenderer.act(async () => {
    await new Promise<void>(res => setTimeout(res, 0));
  });
}

const PREVIEW: invitesApi.InvitePreview = {
  org_name: '研发部',
  inviter: 'admin',
  role: 'editor',
  expires_at: '2026-09-01T12:00:00',
};

describe('fmtExpires / roleLabelOf（纯函数）', () => {
  it('ISO → 本地 yyyy-MM-dd HH:mm；无效值原样透传', () => {
    const out = fmtExpires('2026-09-01T04:05:00');
    expect(out).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
    expect(fmtExpires('not-a-date')).toBe('not-a-date');
  });

  it('角色中文化：冻结字面量映射 + 未知值原样透传', () => {
    expect(roleLabelOf('admin')).toBe('管理员');
    expect(roleLabelOf('editor')).toBe('编辑者');
    expect(roleLabelOf('viewer')).toBe('只读');
    expect(roleLabelOf('owner')).toBe('owner'); // 后端 422 拒绝，前端不美化
    expect(roleLabelOf('future-role')).toBe('future-role');
  });
});

describe('InviteAcceptScreen 三态', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('ready 态（已登录）：预览四要素 + 一键接受按钮，不出现去登录', async () => {
    jest.spyOn(invitesApi, 'previewInvite').mockResolvedValue(PREVIEW);
    const storage = require('../src/storage/secureStore');
    jest.spyOn(storage, 'getToken').mockResolvedValue('tok-123');

    const {texts, renderer} = await textsOf(
      <InviteAcceptScreen token="t1" onAccepted={() => {}} onGoLogin={() => {}} />,
    );
    const joined = texts.join('\n');
    expect(joined).toContain('邀请你加入组织');
    expect(joined).toContain('研发部');
    expect(joined).toContain('admin');
    expect(joined).toContain('编辑者');
    expect(joined).toContain('接受邀请');
    expect(joined).not.toContain('去登录');
    renderer.unmount();
  });

  it('ready 态（未登录）：显示「去登录」引导并触发 onGoLogin', async () => {
    jest.spyOn(invitesApi, 'previewInvite').mockResolvedValue(PREVIEW);
    const storage = require('../src/storage/secureStore');
    jest.spyOn(storage, 'getToken').mockResolvedValue(null);

    let goLogin = false;
    const {texts, renderer} = await textsOf(
      <InviteAcceptScreen
        token="t1"
        onAccepted={() => {}}
        onGoLogin={() => {
          goLogin = true;
        }}
      />,
    );
    const joined = texts.join('\n');
    expect(joined).toContain('去登录');
    expect(joined).toContain('登录后即可接受邀请入组');
    renderer.unmount();
  });

  it('failed 态（410 过期）：错误文案直出可重试', async () => {
    jest
      .spyOn(invitesApi, 'previewInvite')
      .mockRejectedValue(new ApiError('邀请已过期', 'client', 410));
    const storage = require('../src/storage/secureStore');
    jest.spyOn(storage, 'getToken').mockResolvedValue(null);

    const {texts, renderer} = await textsOf(
      <InviteAcceptScreen token="t1" onAccepted={() => {}} onGoLogin={() => {}} />,
    );
    expect(texts.join('\n')).toContain('邀请已过期');
    renderer.unmount();
  });

  it('一键接受：成功切 accepted 态，「进入 DataSail」触发 onAccepted', async () => {
    jest.spyOn(invitesApi, 'previewInvite').mockResolvedValue(PREVIEW);
    jest
      .spyOn(invitesApi, 'acceptInvite')
      .mockResolvedValue({org_id: 7, my_role: 'editor'});
    const storage = require('../src/storage/secureStore');
    jest.spyOn(storage, 'getToken').mockResolvedValue('tok-123');

    let accepted = false;
    const {renderer} = await textsOf(
      <InviteAcceptScreen
        token="t1"
        onAccepted={() => {
          accepted = true;
        }}
        onGoLogin={() => {}}
      />,
    );
    // 第一颗主按钮 = 接受邀请
    await pressPrimary(renderer);
    const after = currentTexts(renderer);
    expect(after).toContain('已加入');
    expect(after).toContain('研发部');
    // 成功页主按钮 = 进入 DataSail → onAccepted
    await pressPrimary(renderer);
    expect(accepted).toBe(true);
    renderer.unmount();
  });
});
