// Node.js 22+: run `glowtrace serve`, open http://localhost:4318,
// then run `node examples/websocket_run.mjs` from the repository root.
// This example sends only synthetic data, with no model calls or dependencies.
import { randomUUID } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';

const url = process.env.GLOWTRACE_URL || 'ws://localhost:4318/ws';
const prefix = randomUUID();
const session = `${prefix}-session`;
const agent = `${prefix}-agent`;
const tool = `${prefix}-tool`;
const ws = new WebSocket(url);

try {
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('Cannot connect to glowtrace; start glowtrace serve first.')), { once: true });
  });
  const emit = (event) => ws.send(JSON.stringify({ ...event, ts: Date.now() / 1000 }));

  emit({ type: 'node', id: session, kind: 'session', title: 'Node.js example', status: 'running', input: 'Count two items' });
  emit({ type: 'node', id: agent, kind: 'agent', parent: session, title: 'Counter', status: 'running' });
  await sleep(250);
  emit({ type: 'node', id: tool, kind: 'tool', parent: agent, title: 'count_items', status: 'running', args: { items: ['apple', 'pear'] } });
  await sleep(250);
  emit({ type: 'update', id: tool, status: 'done', result: 2 });
  emit({ type: 'update', id: agent, status: 'done', output: 'Two items' });
  emit({ type: 'update', id: session, status: 'done', output: 'Two items' });
  console.log('Sent a session, agent and tool call to glowtrace.');
} finally {
  ws.close();
}
