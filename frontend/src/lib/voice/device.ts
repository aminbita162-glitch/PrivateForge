/** Voices of the device (Phase 14 D4, ADR-015): only those that work without a network service.
 * The browser marks the others with localService === false; they would send the text away. */

import { splitSources } from "../citations.js";

export type SpokenLanguage = "fa" | "en";

type VoiceInfo = Pick<SpeechSynthesisVoice, "lang" | "localService">;

/** The text without code blocks and marks; the server does the same for its own voices. */
export function readable(content: string): string {
  return splitSources(content)
    .text.replace(/^(```|~~~)[^\n]*\n[\s\S]*?(?:^\1[^\n]*$|$(?![\s\S]))/gm, "")
    .replace(/!?\[([^[\]]*)\]\([^()]*\)/g, "$1")
    .replace(/\[SECRET:[^[\]]*\]|\[\d{1,2}\]|https?:\/\/\S+/g, "")
    .replace(/[*`~#>|_]+/g, " ")
    .replace(/[ \t]+/g, " ")
    .trim();
}

export function languageOf(text: string): SpokenLanguage {
  const persian = (text.match(/[\u0600-\u06ff]/g) ?? []).length;
  const latin = (text.match(/[A-Za-z]/g) ?? []).length;
  return persian > 0 && 2 * persian >= latin ? "fa" : "en";
}

/** A missing or unknown mark counts as remote. */
export function localVoice<V extends VoiceInfo>(
  voices: readonly V[],
  language: SpokenLanguage,
): V | null {
  const local = voices.filter((voice) => (voice.localService as unknown) === true);
  return local.find((voice) => voice.lang.toLowerCase().split(/[-_]/)[0] === language) ?? null;
}

/** Chrome fills the list after the first question for it. */
async function installedVoices(speech: SpeechSynthesis): Promise<SpeechSynthesisVoice[]> {
  if (speech.getVoices().length === 0) {
    await new Promise<void>((resolve) => {
      const timer = setTimeout(resolve, 1000);
      speech.addEventListener(
        "voiceschanged",
        () => {
          clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
    });
  }
  return speech.getVoices();
}

/** Reads with a local voice; false when the device has none for the language. */
export async function speakOnDevice(
  content: string,
  signal: AbortSignal,
  onStart: () => void,
): Promise<boolean> {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    return false;
  }
  const speech = window.speechSynthesis;
  const text = readable(content);
  const voice = localVoice(await installedVoices(speech), languageOf(text));
  if (voice === null) {
    return false;
  }
  if (signal.aborted || text.length === 0) {
    return true;
  }
  const utterance = new SpeechSynthesisUtterance(text);
  // Without a voice of its own the browser could choose a remote one.
  utterance.voice = voice;
  utterance.lang = voice.lang;
  await new Promise<void>((resolve) => {
    const finish = (): void => {
      resolve();
    };
    utterance.addEventListener("end", finish);
    utterance.addEventListener("error", finish);
    signal.addEventListener("abort", () => {
      speech.cancel();
      resolve();
    });
    speech.speak(utterance);
    onStart();
  });
  return true;
}
