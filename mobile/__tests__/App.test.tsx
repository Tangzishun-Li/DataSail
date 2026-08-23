/**
 * A1 冒烟测试：App 壳可渲染且品牌文案为 DataSail。
 */
import React from 'react';
import ReactTestRenderer from 'react-test-renderer';
import App from '../App';

type JsonNode = {
  children?: JsonNode[] | string[];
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

test('app shell renders and shows the DataSail brand text', async () => {
  let renderer!: ReactTestRenderer.ReactTestRenderer;
  await ReactTestRenderer.act(async () => {
    renderer = ReactTestRenderer.create(<App />);
  });

  const texts: string[] = [];
  collectText(renderer.toJSON() as unknown as JsonNode, texts);
  expect(texts).toContain('DataSail');
});
