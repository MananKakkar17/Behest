// Records from the microphone and hands back 16 kHz mono WAV, which every browser can make this way
// and which the server can measure exactly.

export const MAX_SECONDS = 60;
const RATE = 16_000;

export type Recording = {
  /** How loud it is right now, from 0 to 1. */
  level: () => number;
  stop: () => Promise<Blob>;
  cancel: () => void;
};

/** Call straight from a tap: phones only start audio that the person asked for. */
export async function startRecording(): Promise<Recording> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Voice needs https or localhost. Type your command instead.");
  }
  const context = new AudioContext();
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch (error) {
    void context.close();
    throw new Error(
      error instanceof DOMException && error.name === "NotAllowedError"
        ? "The microphone is blocked. Allow it in your browser's site settings, or type instead."
        : "No microphone could be used. Type your command instead.",
    );
  }
  void context.resume();
  const analyser = context.createAnalyser();
  analyser.fftSize = 512;
  context.createMediaStreamSource(stream).connect(analyser);
  const wave = new Uint8Array(analyser.fftSize);
  const recorder = new MediaRecorder(stream);
  const parts: Blob[] = [];
  recorder.ondataavailable = (event) => parts.push(event.data);
  recorder.start();

  const release = () => stream.getTracks().forEach((track) => track.stop()); // the mic light goes out

  return {
    level() {
      analyser.getByteTimeDomainData(wave);
      let peak = 0;
      for (const value of wave) peak = Math.max(peak, Math.abs(value - 128));
      return Math.min(1, peak / 64);
    },
    async stop() {
      await new Promise((resolve) => {
        recorder.onstop = resolve;
        recorder.stop();
      });
      release();
      try {
        const bytes = await new Blob(parts, { type: recorder.mimeType }).arrayBuffer();
        return await toWav(await context.decodeAudioData(bytes));
      } catch {
        throw new Error("That recording could not be read. Try again.");
      } finally {
        void context.close();
      }
    },
    cancel() {
      recorder.stop();
      release();
      void context.close();
    },
  };
}

async function toWav(audio: AudioBuffer): Promise<Blob> {
  const length = Math.max(1, Math.round(Math.min(audio.duration, MAX_SECONDS) * RATE));
  const offline = new OfflineAudioContext(1, length, RATE); // one channel, resampled
  const source = offline.createBufferSource();
  source.buffer = audio;
  source.connect(offline.destination);
  source.start();
  const samples = (await offline.startRendering()).getChannelData(0);

  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (at: number, value: string) => [...value].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true); // size of this block
  view.setUint16(20, 1, true); // plain samples
  view.setUint16(22, 1, true); // one channel
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true); // bytes per second
  view.setUint16(32, 2, true); // bytes per sample
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, samples.length * 2, true);
  samples.forEach((value, i) => view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, value)) * 0x7fff, true));
  return new Blob([view.buffer], { type: "audio/wav" });
}
