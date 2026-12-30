import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { MAX_SECONDS, type Recording, startRecording } from "../lib/record";
import { Button, Notice } from "./ui";

type Stage = "idle" | "starting" | "listening" | "writing";

/** Speak a command. The words are handed to the command box, where they can be read and changed. */
export function Voice({ disabled, onWords }: { disabled: boolean; onWords: (words: string) => void }) {
  const [stage, setStage] = useState<Stage>("idle");
  const [seconds, setSeconds] = useState(0);
  const [problem, setProblem] = useState("");
  const recording = useRef<Recording | null>(null);
  const meter = useRef<HTMLSpanElement>(null);
  const alive = useRef(true);

  // Leaving the page switches the microphone off.
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      recording.current?.cancel();
      recording.current = null;
    };
  }, []);

  async function start() {
    setProblem("");
    setStage("starting");
    try {
      const started = await startRecording();
      if (!alive.current) return started.cancel();
      recording.current = started;
      setSeconds(0);
      setStage("listening");
    } catch (error) {
      setProblem((error as Error).message);
      setStage("idle");
    }
  }

  async function finish() {
    const current = recording.current;
    if (!current) return;
    recording.current = null;
    setStage("writing");
    try {
      const { text } = await api<{ text: string }>("/transcriptions", "POST", await current.stop());
      if (alive.current) onWords(text);
    } catch (error) {
      setProblem((error as Error).message);
    }
    setStage("idle");
  }

  function cancel() {
    recording.current?.cancel();
    recording.current = null;
    setStage("idle");
  }

  useEffect(() => {
    if (stage !== "listening") return;
    const began = Date.now();
    let frame = 0;
    const draw = () => {
      const current = recording.current;
      if (!current) return;
      if (meter.current) meter.current.style.transform = `scaleX(${current.level()})`;
      const elapsed = Math.floor((Date.now() - began) / 1000);
      setSeconds(elapsed);
      if (elapsed >= MAX_SECONDS) return void finish();
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    const escape = (event: KeyboardEvent) => event.key === "Escape" && cancel();
    window.addEventListener("keydown", escape);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("keydown", escape);
    };
    // finish and cancel only read refs and setters, so they cannot go stale.
  }, [stage]);

  return (
    <div className="grid grid-cols-1 gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {stage === "listening" ? (
          <>
            <Button type="button" onClick={() => void finish()} autoFocus>
              Stop and make cards
            </Button>
            <Button type="button" tone="secondary" onClick={cancel}>
              Cancel
            </Button>
          </>
        ) : (
          <Button type="button" tone="secondary" disabled={disabled || stage !== "idle"} onClick={() => void start()}>
            Speak
          </Button>
        )}
        {stage === "listening" && (
          <span className="tabular-nums text-quiet" aria-hidden="true">
            0:{String(seconds).padStart(2, "0")} of 1:00
          </span>
        )}
      </div>
      {stage === "listening" && (
        <div className="h-2 overflow-hidden rounded-full bg-line" aria-hidden="true">
          <span ref={meter} className="block h-full origin-left scale-x-0 rounded-full bg-accent" />
        </div>
      )}
      <p role="status" className="font-medium empty:hidden">
        {stage === "starting" && "Waiting for the microphone…"}
        {stage === "listening" && "Listening. Press Stop when you are done."}
        {stage === "writing" && "Turning your words into text…"}
      </p>
      <Notice>{problem}</Notice>
      <p className="text-sm text-quiet">
        Your recording goes to Groq to be turned into text. Behest does not keep it.
      </p>
    </div>
  );
}
