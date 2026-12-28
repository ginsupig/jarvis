/** Ordered, ahead-of-time audio scheduling. ACK only after playback finishes. */
export interface AudioPlayer {
  enqueue(base64: string, utt: number, idx: number): Promise<void>;
  onNeedsGesture(cb: () => void): void;
  stop(): void;
  dropQueued(): void;
  getAnalyser(): AnalyserNode;
  onPlayed(cb: (utt: number, idx: number) => void): void;
  onFinished(cb: () => void): void;
}

interface Chunk {
  utt: number;
  idx: number;
  buffer: AudioBuffer | null;
  source: AudioBufferSourceNode | null;
  end: number;
  complete: boolean;
  cancelled: boolean;
}

export function createAudioPlayer(): AudioPlayer {
  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.8;
  analyser.connect(ctx.destination);
  const queue: Chunk[] = [];
  let nextStart = 0;
  let busy = false;
  let played: ((utt: number, idx: number) => void) | null = null;
  let finished: (() => void) | null = null;
  let needsGesture: (() => void) | null = null;
  let gestureNoticeShown = false;

  async function ensureRunning(): Promise<void> {
    if (ctx.state === "running") return;
    const resumed = ctx.resume();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      await Promise.race([resumed, new Promise<void>((resolve) => {
        timer = setTimeout(resolve, 1500);
      })]);
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
    const state: string = ctx.state;
    if (state !== "running") {
      if (!gestureNoticeShown) {
        gestureNoticeShown = true;
        needsGesture?.();
      }
      await resumed;
    }
  }

  function drainCompleted(): void {
    while (queue.length && queue[0].complete) {
      const item = queue.shift()!;
      if (!item.cancelled) played?.(item.utt, item.idx);
    }
    if (!queue.length && busy) {
      busy = false;
      nextStart = 0;
      finished?.();
    }
  }

  function schedule(): void {
    drainCompleted();
    for (const item of queue) {
      if (item.complete || item.source) continue;
      if (!item.buffer) break; // a later decode must never overtake this slot
      const source = ctx.createBufferSource();
      source.buffer = item.buffer;
      source.connect(analyser);
      item.source = source;
      // Only a fresh/underrun timeline needs a small scheduling margin. Ready
      // follow-on audio starts at the previous buffer's exact audio-clock end,
      // independent of JavaScript onended callback latency.
      const start = nextStart > ctx.currentTime ? nextStart : ctx.currentTime + 0.01;
      item.end = start + item.buffer.duration;
      nextStart = item.end;
      source.onended = () => {
        if (item.cancelled) return;
        source.disconnect();
        item.complete = true;
        drainCompleted(); // preserves ACK order even if callbacks arrive late
      };
      try {
        source.start(start);
      } catch (error) {
        source.onended = null;
        source.disconnect();
        item.complete = true;
        nextStart = start;
        console.error("[audio] could not schedule chunk:", error);
      }
    }
    drainCompleted();
  }

  function discard(item: Chunk): void {
    item.cancelled = true;
    if (item.source) {
      item.source.onended = null;
      try { item.source.stop(); } catch { /* already stopped */ }
      item.source.disconnect();
    }
  }

  return {
    async enqueue(base64, utt, idx) {
      // Reserve before awaits: decoder completion order is not speech order.
      const item: Chunk = { utt, idx, buffer: null, source: null, end: 0,
                            complete: false, cancelled: false };
      queue.push(item);
      busy = true;
      try {
        await ensureRunning();
        if (item.cancelled) return;
        const binary = atob(base64);
        const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
        const decoded = await ctx.decodeAudioData(bytes.buffer);
        if (item.cancelled) return; // stop/drop may have raced with decoding
        item.buffer = decoded;
      } catch (error) {
        if (item.cancelled) return;
        console.error("[audio] chunk unplayable:", error);
        item.complete = true; // ACK in sequence, after earlier audio finishes
      }
      schedule();
    },
    stop() {
      for (const item of queue) discard(item);
      queue.length = 0;
      nextStart = 0;
      busy = false;
    },
    dropQueued() {
      // The server retains exactly the first unacknowledged chunk. Cancel
      // future scheduled sources too: clearing undecoded buffers is not enough.
      for (const item of queue.splice(1)) discard(item);
      nextStart = queue[0]?.source ? queue[0].end : 0;
    },
    getAnalyser() { return analyser; },
    onPlayed(callback) { played = callback; },
    onFinished(callback) { finished = callback; },
    onNeedsGesture(callback) { needsGesture = callback; },
  };
}
