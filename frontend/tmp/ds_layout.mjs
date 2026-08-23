// src/lib/layout.ts
var NODE_SIZE = {
  start: { w: 190, h: 76 },
  sql_source: { w: 210, h: 120 },
  constant: { w: 190, h: 110 },
  join: { w: 200, h: 110 },
  union: { w: 190, h: 90 },
  transform: { w: 200, h: 100 },
  script: { w: 200, h: 90 },
  window: { w: 200, h: 100 },
  branch: { w: 190, h: 92 },
  output: { w: 190, h: 76 },
  excel_source: { w: 200, h: 96 },
  validate: { w: 200, h: 96 },
  subflow: { w: 200, h: 96 },
  notify: { w: 200, h: 96 },
  note: { w: 224, h: 90 }
};
var GAP_X = 64;
var GAP_Y = 48;
var PAD = 48;
var MAX_STACK = 6;
var snapUp = (v) => Math.ceil(v / 16) * 16;
function sizeOf(node) {
  return NODE_SIZE[node.type] ?? { w: 200, h: 96 };
}
function sizeFor(id, node, sizes) {
  return sizes?.[id] ?? sizeOf(node);
}
function rectsOverlap(a, b) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}
function needsLayout(dsl, sizes) {
  if (!dsl.nodes.length) return false;
  const placed = dsl.nodes.filter((n) => n.position);
  if (placed.length !== dsl.nodes.length) return true;
  const rects = placed.map((n) => ({ id: n.id, x: n.position.x, y: n.position.y, ...sizeFor(n.id, n, sizes) }));
  const seen = /* @__PURE__ */ new Set();
  for (const r of rects) {
    const key = `${Math.round(r.x / 16)},${Math.round(r.y / 16)}`;
    if (seen.has(key)) return true;
    seen.add(key);
  }
  for (let i = 0; i < rects.length; i++) {
    for (let j = i + 1; j < rects.length; j++) {
      if (rectsOverlap(rects[i], rects[j])) return true;
    }
  }
  return false;
}
function autoLayout(dsl, sizes) {
  const byId = new Map(dsl.nodes.map((n) => [n.id, n]));
  const indegree = new Map(dsl.nodes.map((n) => [n.id, 0]));
  const adj = /* @__PURE__ */ new Map();
  for (const n of dsl.nodes) adj.set(n.id, []);
  for (const e of dsl.edges) {
    if (!byId.has(e.source) || !byId.has(e.target)) continue;
    adj.get(e.source).push(e.target);
    indegree.set(e.target, (indegree.get(e.target) ?? 0) + 1);
  }
  const order = [];
  const queue = [...indegree.entries()].filter(([, d]) => d === 0).map(([id]) => id).sort();
  while (queue.length) {
    const id = queue.shift();
    order.push(id);
    const next = [...adj.get(id) ?? []].sort();
    for (const t of next) {
      indegree.set(t, (indegree.get(t) ?? 0) - 1);
      if (indegree.get(t) === 0) queue.push(t);
    }
  }
  for (const n of dsl.nodes) if (!order.includes(n.id)) order.push(n.id);
  const topoIndex = new Map(order.map((id, i) => [id, i]));
  const layer = /* @__PURE__ */ new Map();
  for (const id of order) {
    const parents = dsl.edges.filter((e) => e.target === id);
    layer.set(id, parents.length ? Math.max(...parents.map((p) => layer.get(p.source) ?? 0)) + 1 : 0);
  }
  const layers = /* @__PURE__ */ new Map();
  for (const id of order) {
    const l = layer.get(id) ?? 0;
    if (!layers.has(l)) layers.set(l, []);
    layers.get(l).push(id);
  }
  for (const ids of layers.values()) {
    ids.sort((a, b) => (topoIndex.get(a) ?? 0) - (topoIndex.get(b) ?? 0));
  }
  const positions = {};
  let prevColRight = PAD;
  for (const [, ids] of [...layers.entries()].sort((a, b) => a[0] - b[0])) {
    const colStep = snapUp(Math.max(...ids.map((id) => sizeFor(id, byId.get(id), sizes).w)));
    let x = prevColRight;
    let colRight = x + colStep;
    let y = PAD;
    ids.forEach((id, i) => {
      const size = sizeFor(id, byId.get(id), sizes);
      if (i > 0 && i % MAX_STACK === 0) {
        x = colRight;
        colRight = x + colStep;
        y = PAD;
      }
      positions[id] = { x, y };
      y += snapUp(size.h) + GAP_Y;
    });
    prevColRight = colRight + GAP_X;
  }
  return positions;
}
function applyLayout(dsl, sizes) {
  const positions = autoLayout(dsl, sizes);
  return {
    ...dsl,
    nodes: dsl.nodes.map((n) => ({ ...n, position: positions[n.id] ?? n.position })),
    edges: dsl.edges
  };
}
function layoutSubgraph(dsl, nodeIds, sizes) {
  const idSet = new Set(nodeIds);
  const sub = {
    nodes: dsl.nodes.filter((n) => idSet.has(n.id)),
    edges: dsl.edges.filter((e) => idSet.has(e.source) && idSet.has(e.target))
  };
  if (!sub.nodes.length) return {};
  const pos = autoLayout(sub, sizes);
  const laid = Object.values(pos);
  const minX = Math.min(...laid.map((p) => p.x));
  const minY = Math.min(...laid.map((p) => p.y));
  const orig = dsl.nodes.filter((n) => idSet.has(n.id) && n.position);
  const origMinX = orig.length ? Math.min(...orig.map((n) => n.position.x)) : 0;
  const origMinY = orig.length ? Math.min(...orig.map((n) => n.position.y)) : 0;
  const dx = origMinX - minX;
  const dy = origMinY - minY;
  const out = {};
  for (const id of Object.keys(pos)) out[id] = { x: pos[id].x + dx, y: pos[id].y + dy };
  return out;
}
export {
  NODE_SIZE,
  applyLayout,
  autoLayout,
  layoutSubgraph,
  needsLayout
};
