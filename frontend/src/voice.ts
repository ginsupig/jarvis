/**
 * Voice input (Web Speech API) and audio output (AudioContext) for JARVIS.
 *
 * The microphone keeps listening while JARVIS speaks — the server decides what
 * is echo and what is a barge-in. Playback is a strictly ordered queue of
 * chunks; each one is acknowledged to the server when it finishes.
 */

// ---------------------------------------------------------------------------
// Voice Input
// ---------------------------------------------------------------------------

export interface VoiceInput {
  start(): void;
  stop(): void;
  pause(): void;
  resume(): void;
  /** Tear the recogniser down and build a new one, now. For when it is
   *  provably deaf: capturing audio and returning nothing. */
  restart(reason: string): void;
}

const INTERIM_THROTTLE_MS = 200;
const RETRY_MAX_MS = 30000;

// How often the watchdog looks, and how long the engine may be stopped while
// we believe we are listening before it is treated as dead. Chrome ends a
// continuous session on its own routinely — `onend` restarts it in
// milliseconds — so the grace period only has to outlast a healthy restart.
const WATCHDOG_EVERY_MS = 2000;
const STALL_AFTER_MS = 4000;

// A session that has started but never attached audio is the failure that
// looks like nothing at all: Chrome reports `listening`, fires no error, and
// simply never hears again. Observed live — `no-speech` -> `end` -> `start`,
// then silence for the rest of the session. `audiostart` normally follows
// `start` within a few hundred milliseconds, so a couple of seconds without
// it means the capture never attached.
const AUDIO_ATTACH_MS = 2500;

// Chrome hands `onend` back before it is ready to start again, and restarting
// inside that callback is what produces the deaf session above. A short pause
// costs nothing audible and lets the engine finish tearing down. It is only
// used for RECOVERY now — the normal path never waits, because it never lets
// the microphone stop in the first place (see ROTATE_AFTER_MS).
const RESTART_DELAY_MS = 250;

// Chrome ends a `continuous` session on its own after roughly eight seconds
// without speech, and every end->start leaves a hole with no microphone in
// it. Measured in this app: ~250ms per cycle, landing after a pause — which
// is exactly when someone starts talking again.
//
// So do not wait to be torn down. A second recogniser is started BEFORE the
// running one is stopped, and the old one is only stopped once the new one
// reports that it has audio. There is always at least one live capture, so
// there is no hole to fall into. Both may transcribe the overlap, which is
// what `recentlySent` is for.
const ROTATE_AFTER_MS = 6000;
const DEDUPE_WINDOW_MS = 2500;

// Chrome allows exactly ONE live SpeechRecognition. Starting a second does
// not overlap with the first — it ABORTS it, and an aborted session never
// emits the final result for whatever was being said. Measured: interims for
// "Jarvis why can't you fucking hear me" arrived in full, rotation fired 17ms
// after the last one, and the sentence was destroyed before it could be
// finalised. So a rotation is only ever safe in silence, and this is how much
// silence it needs.
const QUIET_BEFORE_ROTATE_MS = 1500;

// RMS above this is someone talking rather than room tone. Measured on a
// laptop microphone at normal speaking distance; background hum sits an order
// of magnitude below it.
const SPEECH_LEVEL = 0.02;

// Sound going in with nothing coming out for this long is the recogniser
// failing, not the user being quiet.
const DEAF_AFTER_MS = 3000;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
declare const webkitSpeechRecognition: any;

/**
 * Watch the microphone itself, independently of speech recognition.
 *
 * SpeechRecognition tells you what it UNDERSTOOD. It says nothing at all when
 * it is capturing and returning nothing, which is indistinguishable in a log
 * from the user simply not talking — so "he could not hear me" left no trace
 * anywhere and could not be told apart from silence.
 *
 * This holds its own getUserMedia stream open for the life of the page and
 * measures the actual signal. It never stops, it is not a session, and it has
 * no timeout. If the level is up and no transcript follows, the microphone is
 * live and the recogniser is the problem — which is exactly the case that
 * used to be invisible.
 */
export function createMicMonitor(
  onLevel: (level: number) => void,
  onEvent: (event: string) => void
): { sawSpeech(): void } {
  let lastLoudAt = 0;
  let lastResultAt = Date.now();
  let complainedAt = 0;

  navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
    const ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    source.connect(analyser);
    const buf = new Uint8Array(analyser.fftSize);
    onEvent("mic monitor attached");

    setInterval(() => {
      analyser.getByteTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) {
        const v = (buf[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / buf.length);
      onLevel(rms);

      const now = Date.now();
      if (rms > SPEECH_LEVEL) lastLoudAt = now;

      // Sound went into the microphone and nothing came back out of the
      // recogniser. This is the report that could not be made before.
      if (lastLoudAt && now - lastLoudAt < 500 &&
          now - lastResultAt > DEAF_AFTER_MS &&
          now - complainedAt > 15000) {
        complainedAt = now;
        onEvent(`DEAF: mic is hearing sound (level ${rms.toFixed(3)}) but the ` +
                `recogniser has returned nothing for ${Math.round((now - lastResultAt) / 1000)}s`);
      }
    }, 200);
  }).catch((e) => {
    onEvent(`mic monitor could not open the microphone: ${e && e.name}`);
  });

  return {
    sawSpeech() { lastResultAt = Date.now(); },
  };
}

export function createVoiceInput(
  onTranscript: (text: string) => void,
  onInterim: (text: string) => void,
  onError: (msg: string) => void,
  onMicEvent: (event: string) => void = () => {}
): VoiceInput {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const SR = (window as any).SpeechRecognition || (typeof webkitSpeechRecognition !== "undefined" ? webkitSpeechRecognition : null);
  if (!SR) {
    onError("Speech recognition not supported in this browser");
    onMicEvent("no SpeechRecognition in this browser");
    return { start() {}, stop() {}, pause() {}, resume() {}, restart() {} };
  }

  let shouldListen = false;
  let paused = false;
  let waitingForRetry = false;
  let retryDelay = 1000;
  let lastInterimAt = 0;
  let pendingInterim: string | null = null;
  let interimFlush: ReturnType<typeof setTimeout> | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let stallNoticeAt = 0;
  // Any sign the user is mid-sentence. A rotation during one loses it.
  let lastHeardAt = 0;

  const mark = (what: string) => {
    console.info(`[voice] ${new Date().toLocaleTimeString()} ${what}`);
    onMicEvent(what);
  };

  // ── the pair ──────────────────────────────────────────────────────────
  // Chrome tears a session down on its own and every end->start leaves a
  // hole. So we run two, and hand over while the outgoing one is still
  // listening: `live` is the one we trust, `spare` is the one warming up.
  // Neither is ever stopped until the other has audio.
  interface Engine {
    sr: any;                         // eslint-disable-line @typescript-eslint/no-explicit-any
    running: boolean;
    audio: boolean;
    startedAt: number;
    stoppedAt: number;
    retired: boolean;                // handed over; its results are stale
  }

  const engines: Engine[] = [];
  let liveIdx = 0;
  let rotateTimer: ReturnType<typeof setTimeout> | null = null;

  // The overlap means the same words can arrive twice, from both engines.
  const recentlySent: { text: string; at: number }[] = [];

  function isDuplicate(text: string): boolean {
    const now = Date.now();
    while (recentlySent.length && now - recentlySent[0].at > DEDUPE_WINDOW_MS) {
      recentlySent.shift();
    }
    const norm = text.trim().toLowerCase();
    if (recentlySent.some((r) => r.text === norm)) return true;
    recentlySent.push({ text: norm, at: now });
    return false;
  }

  function emitInterim(text: string) {
    lastInterimAt = Date.now();
    pendingInterim = null;
    onInterim(text);
  }

  function dropPendingInterim() {
    pendingInterim = null;
    if (interimFlush) { clearTimeout(interimFlush); interimFlush = null; }
  }

  function cancelRetry() {
    waitingForRetry = false;
    if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  }

  function anyoneListening(): boolean {
    return engines.some((e) => e.running && !e.retired);
  }

  function makeEngine(): Engine {
    const sr = new SR();
    sr.continuous = true;
    sr.interimResults = true;
    sr.lang = "en-US";
    const e: Engine = { sr, running: false, audio: false, startedAt: 0, stoppedAt: 0, retired: false };

    sr.onstart = () => {
      e.running = true;
      e.startedAt = Date.now();
      retryDelay = 1000;
      mark("listening");
    };
    sr.onaudiostart = () => {
      e.audio = true;
      mark("audio attached");
      // We are live. Whoever we replaced can go.
      retireOthers(e);
    };
    sr.onaudioend = () => { e.audio = false; };
    sr.onend = () => {
      e.running = false;
      e.audio = false;
      e.stoppedAt = Date.now();
      // Only worth saying when it was the one we were relying on.
      if (!e.retired) mark("engine ended");
      // Never restart from inside onend — that is what produced sessions
      // that report "listening" and never hear. The watchdog picks it up.
      if (shouldListen && !paused && !waitingForRetry && !anyoneListening()) {
        setTimeout(() => {
          if (shouldListen && !paused && !waitingForRetry && !anyoneListening()) startSpare();
        }, RESTART_DELAY_MS);
      }
    };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    sr.onresult = (event: any) => {
      if (e.retired) return;              // its overlap twin is authoritative
      handleResult(event);
    };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    sr.onerror = (event: any) => handleError(event, e);
    return e;
  }

  function retireOthers(keep: Engine) {
    for (const other of engines) {
      if (other === keep || other.retired || !other.running) continue;
      other.retired = true;
      try {
        other.sr.stop();                  // stop, not abort: let its last result land
      } catch {
        // already stopping
      }
    }
  }

  function startSpare() {
    // Reap anything finished so the array cannot grow without bound.
    for (let i = engines.length - 1; i >= 0; i--) {
      if (!engines[i].running && engines[i].retired) engines.splice(i, 1);
    }
    const e = makeEngine();
    engines.push(e);
    liveIdx = engines.length - 1;
    try {
      e.sr.start();
    } catch {
      // Between states. Nothing else retries this — the watchdog does.
      mark("start() refused; watchdog will retry");
      e.running = false;
    }
  }

  // Hand over BEFORE Chrome decides to. The spare is started while the
  // current one is still capturing, and only once the spare reports audio is
  // the old one stopped, so the microphone is never unattended.
  function scheduleRotate() {
    if (rotateTimer) clearTimeout(rotateTimer);
    rotateTimer = setTimeout(() => {
      const quietFor = Date.now() - lastHeardAt;
      if (!shouldListen || paused || waitingForRetry) {
        scheduleRotate();
        return;
      }
      if (quietFor < QUIET_BEFORE_ROTATE_MS) {
        // He is talking. Rotating now would abort the session and throw the
        // sentence away — the exact failure this was meant to prevent. Wait.
        rotateTimer = setTimeout(() => scheduleRotate(), QUIET_BEFORE_ROTATE_MS - quietFor);
        return;
      }
      mark("rotating (quiet; pre-empting the no-speech timeout)");
      startSpare();
      scheduleRotate();
    }, ROTATE_AFTER_MS);
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  function handleResult(event: any) {
    lastHeardAt = Date.now();
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const result = event.results[i];
      if (result.isFinal) {
        const text = result[0].transcript.trim();
        dropPendingInterim();
        if (text && !isDuplicate(text)) onTranscript(text);
      } else {
        interim += result[0].transcript;
      }
    }
    interim = interim.trim();
    if (!interim) return;
    const wait = INTERIM_THROTTLE_MS - (Date.now() - lastInterimAt);
    if (wait <= 0) {
      if (interimFlush) { clearTimeout(interimFlush); interimFlush = null; }
      emitInterim(interim);
    } else {
      pendingInterim = interim;
      if (!interimFlush) {
        interimFlush = setTimeout(() => {
          interimFlush = null;
          if (pendingInterim) emitInterim(pendingInterim);
        }, wait);
      }
    }
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  function handleError(event: any, e: Engine) {
    if (event.error === "not-allowed") {
      onError("Microphone blocked — retrying. Check this origin's mic permission.");
      waitingForRetry = true;
      const delay = retryDelay;
      retryDelay = Math.min(retryDelay * 2, RETRY_MAX_MS);
      if (retryTimer) clearTimeout(retryTimer);
      retryTimer = setTimeout(() => {
        retryTimer = null;
        waitingForRetry = false;
        if (shouldListen && !paused) startSpare();
      }, delay);
    } else if (event.error === "no-speech" || event.error === "aborted") {
      // Routine. With rotation running there is normally a live twin already.
    } else if (event.error === "audio-capture") {
      onError("Another app has taken the microphone — quit it, then reload.");
    } else if (event.error === "network") {
      onError("Speech recognition lost its connection — that sentence was dropped.");
    } else {
      onError(`Speech recognition error: ${event.error}`);
    }
    if (!e.retired) mark(`error: ${event.error}`);
  }

  // ── watchdog ──────────────────────────────────────────────────────────
  // Everything above hangs off an event. This is the only thing that runs
  // when no event fires — which is the shape of every failure seen so far.
  setInterval(() => {
    if (!shouldListen || paused || waitingForRetry) return;

    // Nobody is listening at all.
    if (!anyoneListening()) {
      const idle = Date.now() - Math.max(0, ...engines.map((e) => e.stoppedAt));
      if (idle < STALL_AFTER_MS) return;
      if (Date.now() - stallNoticeAt > 30000) {
        stallNoticeAt = Date.now();
        onError("Microphone stalled — restarting it.");
      }
      mark("watchdog: nothing listening; restarting");
      startSpare();
      return;
    }

    // Started, but capture never attached: reports "listening" for ever and
    // hears nothing. Only the absence of `audiostart` gives it away.
    for (const e of engines) {
      if (e.running && !e.retired && !e.audio && Date.now() - e.startedAt > AUDIO_ATTACH_MS) {
        mark("watchdog: listening but no audio; replacing");
        e.retired = true;
        try {
          e.sr.abort();
        } catch {
          // nothing to abort
        }
        startSpare();
        return;
      }
    }
  }, WATCHDOG_EVERY_MS);

  function stopAll(hard: boolean) {
    if (rotateTimer) { clearTimeout(rotateTimer); rotateTimer = null; }
    for (const e of engines) {
      e.retired = true;
      try {
        if (hard) e.sr.abort(); else e.sr.stop();
      } catch {
        // not running
      }
    }
  }

  return {
    start() {
      shouldListen = true;
      paused = false;
      cancelRetry();
      if (!anyoneListening()) startSpare();
      scheduleRotate();
    },
    stop() {
      shouldListen = false;
      paused = false;
      cancelRetry();
      dropPendingInterim();
      stopAll(false);
    },
    pause() {
      paused = true;
      dropPendingInterim();
      stopAll(false);
    },
    resume() {
      paused = false;
      // Do not cancel a pending retry: the server's status frames call resume()
      // constantly, and that would turn the backoff into a hammer.
      if (shouldListen && !waitingForRetry) {
        if (!anyoneListening()) startSpare();
        scheduleRotate();
      }
    },
    restart(reason: string) {
      if (!shouldListen || paused) return;
      mark(`restarting recogniser: ${reason}`);
      // abort, not stop: a deaf session has nothing worth waiting for, and
      // stop() on one can hang instead of ending.
      stopAll(true);
      lastHeardAt = Date.now();          // do not immediately rotate the new one
      setTimeout(() => {
        if (shouldListen && !paused) startSpare();
      }, RESTART_DELAY_MS);
    },
  };
}

// Playback is independent of microphone capture so its timeline and cancellation
// rules can be tested without a browser or a live microphone.
export { createAudioPlayer } from "./audio-player";
export type { AudioPlayer } from "./audio-player";
