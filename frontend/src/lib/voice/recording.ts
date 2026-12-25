/** Recording for dictation (Phase 14 D4). The sound stays in memory and goes to this origin only. */

import { ApiError } from "../api/client.js";

/** The server takes ten minutes; the recorder stops before. */
export const MAX_RECORDING_MS = 10 * 60 * 1000;

/** WebM with Opus where it exists (Chrome, Edge, Firefox, Safari 18.4), else MP4 (older Safari). */
const TYPES = [
  "audio/webm;codecs=opus",
  "audio/webm",
  "audio/mp4;codecs=mp4a.40.2",
  "audio/mp4",
] as const;

export function recordingType(supported: (type: string) => boolean): string | null {
  return TYPES.find((type) => supported(type)) ?? null;
}

export interface Recording {
  /** Ends the recording and returns it. */
  stop: () => Promise<Blob>;
  /** Ends it and forgets the sound. */
  cancel: () => void;
}

/** Why the browser gave no sound, as a code of the error catalog. */
export function microphoneError(reason: unknown): ApiError {
  const name = reason instanceof Error ? reason.name : "";
  const code =
    name === "NotAllowedError" || name === "SecurityError"
      ? "MIC_DENIED"
      : name === "NotFoundError"
        ? "MIC_MISSING"
        : "MIC_UNSUPPORTED";
  return new ApiError(0, code, "", "");
}

export async function startRecording(): Promise<Recording> {
  const mimeType =
    typeof MediaRecorder === "undefined"
      ? null
      : recordingType((type) => MediaRecorder.isTypeSupported(type));
  if (mimeType === null) {
    throw new ApiError(0, "MIC_UNSUPPORTED", "", "");
  }
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch (reason) {
    throw microphoneError(reason);
  }
  // Without this the microphone light of the browser stays on.
  const release = (): void => {
    for (const track of stream.getTracks()) {
      track.stop();
    }
  };
  const chunks: Blob[] = [];
  let recorder: MediaRecorder;
  try {
    recorder = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32_000 });
    recorder.addEventListener("dataavailable", (event) => {
      chunks.push(event.data);
    });
    recorder.start();
  } catch (reason) {
    release();
    throw microphoneError(reason);
  }
  return {
    stop: () =>
      new Promise((resolve) => {
        const finish = (): void => {
          release();
          resolve(new Blob(chunks, { type: mimeType }));
        };
        // It ends by itself when the microphone is unplugged.
        if (recorder.state === "inactive") {
          finish();
          return;
        }
        recorder.addEventListener("stop", finish);
        recorder.stop();
      }),
    cancel: () => {
      if (recorder.state !== "inactive") {
        recorder.stop();
      }
      release();
      chunks.length = 0;
    },
  };
}
