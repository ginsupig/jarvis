import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const input = await readFile(new URL("../src/audio-player.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(input, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.ESNext },
});
const { createAudioPlayer } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

function harness() {
  const sources = [];
  const decoding = [];
  const context = {
    state: "running", currentTime: 10, destination: {},
    createAnalyser: () => ({ connect() {} }),
    resume: async () => { context.state = "running"; },
    decodeAudioData: () => new Promise((resolve, reject) => decoding.push({ resolve, reject })),
    createBufferSource() {
      const source = {
        onended: null, stopped: false, connect() {}, disconnect() {},
        start(at) { this.startAt = at; },
        stop() { this.stopped = true; },
        end() { this.onended?.(); },
      };
      sources.push(source);
      return source;
    },
  };
  globalThis.AudioContext = class { constructor() { return context; } };
  const player = createAudioPlayer();
  const acks = [];
  let finishes = 0;
  player.onPlayed((utt, idx) => acks.push([utt, idx]));
  player.onFinished(() => finishes++);
  async function enqueue(idx, duration = 1) {
    const promise = player.enqueue("AA==", 7, idx);
    await Promise.resolve();
    decoding.at(-1).resolve({ duration });
    await promise;
  }
  return { player, context, sources, decoding, acks, enqueue, finishes: () => finishes };
}

test("ready audio is scheduled contiguously before any ended callback", async () => {
  const h = harness();
  await h.enqueue(0, 2);
  await h.enqueue(1, 3);
  assert.equal(h.sources.length, 2);
  assert.equal(h.sources[1].startAt, h.sources[0].startAt + 2);
  assert.deepEqual(h.acks, []);
  h.sources[0].end();
  assert.deepEqual(h.acks, [[7, 0]]);
  assert.equal(h.finishes(), 0);
  h.sources[1].end();
  assert.deepEqual(h.acks, [[7, 0], [7, 1]]);
  assert.equal(h.finishes(), 1);
});

test("out-of-order decodes never reorder speech", async () => {
  const h = harness();
  const first = h.player.enqueue("AA==", 7, 0);
  const second = h.player.enqueue("AA==", 7, 1);
  await Promise.resolve();
  h.decoding[1].resolve({ duration: 2 });
  await second;
  assert.equal(h.sources.length, 0);
  h.decoding[0].resolve({ duration: 1 });
  await first;
  assert.equal(h.sources.length, 2);
  assert.equal(h.sources[1].startAt, h.sources[0].startAt + 1);
});

test("ACKs remain ordered when audio callbacks arrive out of order", async () => {
  const h = harness();
  await h.enqueue(0);
  await h.enqueue(1);
  h.sources[1].end();
  assert.deepEqual(h.acks, []);
  h.sources[0].end();
  assert.deepEqual(h.acks, [[7, 0], [7, 1]]);
});

test("barge-in stops both audible and future scheduled audio without ACKs", async () => {
  const h = harness();
  await h.enqueue(0);
  await h.enqueue(1);
  const lateCallback = h.sources[0].onended;
  h.player.stop();
  assert.ok(h.sources.every((source) => source.stopped));
  lateCallback();
  assert.deepEqual(h.acks, []);
  assert.equal(h.finishes(), 0);
});

test("urgent speech drops future audio but retains the first expected ACK", async () => {
  const h = harness();
  await h.enqueue(0, 2);
  await h.enqueue(1);
  h.player.dropQueued();
  assert.equal(h.sources[0].stopped, false);
  assert.equal(h.sources[1].stopped, true);
  await h.enqueue(2);
  assert.equal(h.sources[2].startAt, h.sources[0].startAt + 2);
  h.sources[0].end();
  h.sources[2].end();
  assert.deepEqual(h.acks, [[7, 0], [7, 2]]);
});

test("stop during decoding cannot resurrect cancelled audio", async () => {
  const h = harness();
  const pending = h.player.enqueue("AA==", 7, 0);
  await Promise.resolve();
  h.player.stop();
  h.decoding[0].resolve({ duration: 1 });
  await pending;
  assert.equal(h.sources.length, 0);
  assert.deepEqual(h.acks, []);
  assert.equal(h.finishes(), 0);
});

test("drop during decoding preserves only the head", async () => {
  const h = harness();
  const first = h.player.enqueue("AA==", 7, 0);
  const second = h.player.enqueue("AA==", 7, 1);
  await Promise.resolve();
  h.player.dropQueued();
  h.decoding[1].resolve({ duration: 1 });
  h.decoding[0].resolve({ duration: 1 });
  await Promise.all([first, second]);
  assert.equal(h.sources.length, 1);
  h.sources[0].end();
  assert.deepEqual(h.acks, [[7, 0]]);
});

test("a failed decode is acknowledged only after preceding audio", async () => {
  const h = harness();
  await h.enqueue(0);
  const pending = h.player.enqueue("AA==", 7, 1);
  await Promise.resolve();
  h.decoding[1].reject(new Error("invalid audio"));
  await pending;
  assert.deepEqual(h.acks, []);
  h.sources[0].end();
  assert.deepEqual(h.acks, [[7, 0], [7, 1]]);
});

test("an underrun restarts on the current audio clock", async () => {
  const h = harness();
  await h.enqueue(0);
  h.sources[0].end();
  h.context.currentTime = 20;
  await h.enqueue(1);
  assert.ok(h.sources[1].startAt >= 20);
});


test("a suspended context waits for the gesture before decoding or scheduling", async () => {
  const h = harness();
  h.context.state = "suspended";
  let resume;
  h.context.resume = () => new Promise((resolve) => { resume = resolve; });
  const pending = h.player.enqueue("AA==", 7, 0);
  await Promise.resolve();
  assert.equal(h.sources.length, 0);
  assert.equal(h.decoding.length, 0);
  h.context.state = "running";
  resume();
  // Resume, Promise.race, and ensureRunning each cross a microtask boundary.
  while (!h.decoding.length) await Promise.resolve();
  h.decoding[0].resolve({ duration: 1 });
  await pending;
  assert.equal(h.sources.length, 1);
});

test("stop while waiting for a gesture cannot revive old speech", async () => {
  const h = harness();
  h.context.state = "suspended";
  let resume;
  h.context.resume = () => new Promise((resolve) => { resume = resolve; });
  const pending = h.player.enqueue("AA==", 7, 0);
  h.player.stop();
  h.context.state = "running";
  resume();
  await pending;
  assert.equal(h.decoding.length, 0);
  assert.equal(h.sources.length, 0);
  assert.deepEqual(h.acks, []);
});
