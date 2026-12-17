import { Loader2, Mic, MicOff, Send, Waves, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import { cx } from "../util";

/** The three voice routes: English, Hinglish (Hindi-English), and Hindi. */
type Lang = "en" | "hinglish" | "hindi";
const LANGS: Array<{ id: Lang; label: string; tag: string; session: string }> = [
  { id: "en", label: "EN", tag: "en-US", session: "en" },
  { id: "hinglish", label: "Hinglish", tag: "en-IN", session: "hi-en" },
  { id: "hindi", label: "हिंदी", tag: "hi-IN", session: "hi" },
];

/* Web Speech API shapes, which the DOM lib does not ship. */
interface RecognitionAlternative {
  transcript: string;
  confidence: number;
}
interface RecognitionResult {
  isFinal: boolean;
  length: number;
  [index: number]: RecognitionAlternative;
}
interface RecognitionResults {
  length: number;
  [index: number]: RecognitionResult;
}
interface RecognitionEvent {
  resultIndex: number;
  results: RecognitionResults;
}
interface RecognitionError {
  error: string;
}
interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  start: () => void;
  stop: () => void;
  abort: () => void;
  onstart: (() => void) | null;
  onend: (() => void) | null;
  onerror: ((event: RecognitionError) => void) | null;
  onresult: ((event: RecognitionEvent) => void) | null;
}
type RecognitionCtor = new () => SpeechRecognitionLike;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

function speakable(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

/**
 * Live Voice: a floating mic in the authenticated shell. Speech in through the browser's
 * SpeechRecognition, a luminous orb that breathes with the microphone through an
 * AnalyserNode, answers spoken with speechSynthesis, and a typed fallback for browsers
 * (headless QA included) with no microphone. Barge-in cancels the answer and tells the
 * runtime `POST /api/quanti/voice/interrupt`; every turn goes through the runtime's
 * `/api/quanti/voice/session` and `/api/quanti/voice/turn`.
 */
export function QuantyLiveVoice() {
  const [open, setOpen] = useState(false);
  const [langIndex, setLangIndex] = useState(0);
  const [listening, setListening] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [reply, setReply] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [typing, setTyping] = useState("");

  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const finalBuf = useRef("");
  const langRef = useRef(0);
  const sessionRef = useRef<string | undefined>(undefined);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const rafRef = useRef(0);
  const orbRef = useRef<HTMLDivElement | null>(null);

  const supported = recognitionCtor() !== null;

  const stopMeter = useCallback(() => {
    if (rafRef.current) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = 0;
    }
    analyserRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    const ctx = audioCtxRef.current;
    audioCtxRef.current = null;
    if (ctx) void ctx.close().catch(() => undefined);
  }, []);

  const stopListening = useCallback(() => {
    const rec = recognitionRef.current;
    if (rec) {
      try {
        rec.stop();
      } catch {
        /* already stopped */
      }
    }
    setListening(false);
  }, []);

  const interrupt = useCallback(() => {
    if (speakable()) window.speechSynthesis.cancel();
    setSpeaking(false);
    // No session yet (the panel just opened): there is nothing to interrupt, and
    // an empty id would be a rejected request in the console.
    if (sessionRef.current) void api.voiceInterrupt(sessionRef.current).catch(() => undefined);
  }, []);

  const speak = useCallback((text: string, tag: string) => {
    if (!text.trim() || !speakable()) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = tag;
    const voices = window.speechSynthesis.getVoices();
    const voice = voices.find((v) => v.lang === tag) ?? voices.find((v) => v.lang.slice(0, 2) === tag.slice(0, 2));
    if (voice) utterance.voice = voice;
    utterance.onstart = () => setSpeaking(true);
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    window.speechSynthesis.speak(utterance);
  }, []);

  const ensureSession = useCallback(async (language: string) => {
    if (sessionRef.current) return;
    try {
      const session = await api.voiceSession(language);
      if (session.session_id) sessionRef.current = session.session_id;
    } catch {
      /* an older runtime has no voice routes: the turn below falls back on its own */
    }
  }, []);

  const sendTurn = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      interrupt();
      stopListening();
      setTranscript(trimmed);
      setReply("");
      setError(null);
      setBusy(true);
      const route = LANGS[langRef.current] ?? LANGS[0];
      await ensureSession(route.session);
      try {
        const res = await api.voiceTurn({ session_id: sessionRef.current, text: trimmed, language: route.session });
        const answer = (res.reply ?? res.text ?? "").trim();
        if (answer) {
          setReply(answer);
          speak(answer, route.tag);
        }
      } catch {
        setError("Live Voice routing is not available on this runtime yet. Type a message in the chat meanwhile.");
      } finally {
        setBusy(false);
      }
    },
    [interrupt, stopListening, ensureSession, speak],
  );

  const startMeter = useCallback(async () => {
    const media = navigator.mediaDevices;
    if (!media?.getUserMedia) return;
    try {
      const stream = await media.getUserMedia({ audio: true });
      streamRef.current = stream;
      const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      audioCtxRef.current = ctx;
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      ctx.createMediaStreamSource(stream).connect(analyser);
      analyserRef.current = analyser;
      const data = new Uint8Array(analyser.frequencyBinCount);
      const tick = () => {
        const live = analyserRef.current;
        if (!live) return;
        live.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i += 1) sum += data[i];
        const level = sum / data.length / 255;
        if (orbRef.current) orbRef.current.style.transform = `scale(${(1 + level * 0.5).toFixed(3)})`;
        rafRef.current = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      /* no meter access: the orb keeps its CSS pulse */
    }
  }, []);

  const onResult = useCallback(
    (event: RecognitionEvent) => {
      let finals = "";
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        const alt = result?.[0];
        if (!alt) continue;
        if (result.isFinal) finals += alt.transcript;
        else interim += alt.transcript;
      }
      if (finals) finalBuf.current = `${finalBuf.current} ${finals}`.trim();
      const shown = `${finalBuf.current} ${interim}`.trim();
      if (shown) setTranscript(shown);
      if (finals) {
        const text = finalBuf.current;
        finalBuf.current = "";
        void sendTurn(text);
      }
    },
    [sendTurn],
  );

  const startListening = useCallback(async () => {
    const Ctor = recognitionCtor();
    if (!Ctor) {
      setError("Speech recognition is unavailable in this browser. Type below instead.");
      return;
    }
    interrupt();
    setError(null);
    setReply("");
    finalBuf.current = "";
    await startMeter();
    // A fresh instance per start: react-hooks/immutability forbids mutating a
    // value that has passed through the ref, and interrupt() has stopped the
    // previous one already.
    const rec = new Ctor();
    const route = LANGS[langRef.current] ?? LANGS[0];
    rec.lang = route.tag;
    rec.continuous = true;
    rec.interimResults = true;
    rec.onstart = () => setListening(true);
    rec.onend = () => setListening(false);
    rec.onerror = (event) => {
      setListening(false);
      if (event.error !== "aborted" && event.error !== "no-speech") setError("The microphone is unavailable. Type below instead.");
    };
    rec.onresult = onResult;
    recognitionRef.current = rec;
    try {
      rec.start();
      setListening(true);
    } catch {
      setError("Could not start the microphone. Type below instead.");
    }
  }, [interrupt, onResult, startMeter]);

  const openPanel = useCallback(() => {
    setOpen(true);
    void ensureSession(LANGS[langRef.current]?.session ?? "en");
  }, [ensureSession]);

  const closePanel = useCallback(() => {
    stopListening();
    interrupt();
    stopMeter();
    setOpen(false);
  }, [stopListening, interrupt, stopMeter]);

  const onMic = useCallback(() => {
    if (!open) {
      openPanel();
      void startListening();
      return;
    }
    if (speaking) {
      interrupt();
      void startListening();
      return;
    }
    if (listening) stopListening();
    else void startListening();
  }, [open, speaking, listening, openPanel, startListening, interrupt, stopListening]);

  const onLang = useCallback(
    (index: number) => {
      langRef.current = index;
      setLangIndex(index);
      if (recognitionRef.current) recognitionRef.current.lang = LANGS[index].tag;
      if (speaking) interrupt();
      void ensureSession(LANGS[index].session);
    },
    [interrupt, ensureSession, speaking],
  );

  const onSubmit = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      const text = typing.trim();
      if (!text) return;
      setTyping("");
      void sendTurn(text);
    },
    [typing, sendTurn],
  );

  useEffect(() => {
    return () => {
      const rec = recognitionRef.current;
      if (rec) {
        try {
          rec.abort();
        } catch {
          /* already gone */
        }
      }
      if (speakable()) window.speechSynthesis.cancel();
      stopMeter();
    };
  }, [stopMeter]);

  const status = speaking ? "Speaking — tap the mic to barge in." : listening ? "Listening…" : busy ? "Thinking…" : "Tap the mic and talk.";

  return (
          <div className={cx("fixed z-30 flex flex-col items-end gap-2", "right-3 bottom-[calc(9.75rem+env(safe-area-inset-bottom))] wide:bottom-24 wide:right-4")}>
      {open && (
        <div
          role="dialog"
          aria-label="Live Voice"
          className="w-[min(22rem,calc(100vw-1.5rem))] rounded-3xl border border-border/60 bg-surface/95 p-3 shadow-2xl backdrop-blur-2xl"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-[13.5px] font-semibold">
              <Waves size={15} className="text-accent" /> Live Voice
            </div>
            <div className="flex items-center gap-0.5 rounded-full bg-surface-2 p-0.5 text-[11px]">
              {LANGS.map((route, index) => (
                <button
                  key={route.id}
                  type="button"
                  onClick={() => onLang(index)}
                  aria-pressed={index === langIndex}
                  className={cx("min-h-8 rounded-full px-2 font-medium", index === langIndex ? "bg-ink text-ink-fg" : "text-muted hover:text-fg")}
                >
                  {route.label}
                </button>
              ))}
              <button type="button" onClick={closePanel} aria-label="Close Live Voice" className="ml-0.5 flex h-8 w-8 items-center justify-center rounded-full text-muted hover:text-fg">
                <X size={14} />
              </button>
            </div>
          </div>

          <div className="my-3 flex items-center justify-center">
            <div
              ref={orbRef}
              className={cx("h-16 w-16 rounded-full", listening && "animate-pulse")}
              style={{
                background: "radial-gradient(circle at 35% 30%, #FF7A00 0%, #FF9A3D 38%, #38BDF8 100%)",
                boxShadow: speaking
                  ? "0 0 26px rgba(56,189,248,0.55), 0 0 44px rgba(255,122,0,0.38)"
                  : "0 0 22px rgba(255,122,0,0.42), 0 0 38px rgba(56,189,248,0.28)",
                transition: "transform 90ms linear, box-shadow 300ms ease",
              }}
            />
          </div>

          <div className="text-center text-[12px] text-muted">{status}</div>

          {(transcript || reply || error) && (
            <div className="mt-2 max-h-28 overflow-y-auto rounded-2xl bg-surface-2/70 px-3 py-2 text-[12.5px] leading-snug">
              {transcript && <p className="text-fg/85"><span className="text-muted">You: </span>{transcript}</p>}
              {reply && <p className="mt-1 text-fg"><span className="text-muted">Quanty: </span>{reply}</p>}
              {error && <p className="mt-1 text-rose-500">{error}</p>}
            </div>
          )}

          {speaking && (
            <button
              type="button"
              onClick={interrupt}
              className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-2xl bg-surface-2 px-3 py-2 text-[12.5px] font-medium hover:bg-surface-3"
            >
              <MicOff size={14} /> Barge in
            </button>
          )}

          <form onSubmit={onSubmit} className="mt-2 flex items-center gap-2">
            <input
              value={typing}
              onChange={(event) => setTyping(event.target.value)}
              aria-label="Talk or type"
              placeholder="Talk or type…"
              className="min-h-11 min-w-0 flex-1 rounded-2xl bg-surface-2 px-3 text-[14px] outline-none focus:ring-2 focus:ring-accent/40"
            />
            <button
              type="submit"
              disabled={!typing.trim() || busy}
              aria-label="Send"
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-accent text-accent-fg disabled:opacity-40"
            >
              {busy ? <Loader2 className="animate-spin" size={16} /> : <Send size={16} />}
            </button>
          </form>

          {!supported && <p className="mt-2 text-[11.5px] text-muted">This browser has no speech input; type below and Quanty still answers.</p>}
        </div>
      )}

      <button
        type="button"
        onClick={onMic}
        aria-label="Live Voice"
        aria-pressed={open}
        className={cx(
          "flex h-14 w-14 items-center justify-center rounded-full shadow-lg ring-1 ring-border/50 transition-transform active:scale-95",
          listening || speaking ? "bg-accent text-accent-fg" : "bg-ink text-ink-fg",
        )}
        style={{ minHeight: 44, minWidth: 44 }}
      >
        {listening ? <MicOff size={22} /> : <Mic size={22} />}
      </button>
    </div>
  );
}
