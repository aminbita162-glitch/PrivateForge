/** Incremental SSE frame parser (spec: WHATWG server-sent events).
 *
 * Fed arbitrary chunks of a `text/event-stream` body, it yields complete
 * frames only: `event:`, `data:` (multi-line joined with \n) and `id:` are
 * kept, `retry` is ignored, `: comment` lines (the backend ping) are dropped,
 * and CR/LF/CRLF line endings are all accepted. The last unterminated line
 * stays buffered until its newline arrives (Phase 8 D3).
 */

export interface SseFrame {
  /** SSE event name; "message" when the stream sent no `event:` field. */
  event: string;
  /** Joined data lines. */
  data: string;
  /** Last seen `id:` field value (kept across frames), null if none yet. */
  id: string | null;
}

export type FeedFrames = (chunk: string) => SseFrame[];

export function createFrameParser(): FeedFrames {
  let buffer = "";
  let eventName = "";
  let dataLines: string[] = [];
  let lastId: string | null = null;
  // The last chunk ended with a CR: an LF at the start of the next one belongs to it.
  let afterCr = false;

  const dispatch = (): SseFrame | null => {
    if (dataLines.length === 0) {
      eventName = "";
      return null;
    }
    const frame: SseFrame = {
      event: eventName.length === 0 ? "message" : eventName,
      data: dataLines.join("\n"),
      id: lastId,
    };
    eventName = "";
    dataLines = [];
    return frame;
  };

  return (chunk: string): SseFrame[] => {
    if (chunk.length === 0) {
      return [];
    }
    buffer += afterCr && chunk.startsWith("\n") ? chunk.slice(1) : chunk;
    afterCr = chunk.endsWith("\r");
    const frames: SseFrame[] = [];
    for (;;) {
      // Lines end at LF, or at CR (consuming a following LF: CRLF).
      const cr = buffer.indexOf("\r");
      const lf = buffer.indexOf("\n");
      let end: number;
      let skip: number;
      if (cr !== -1 && (lf === -1 || cr < lf)) {
        end = cr;
        skip = buffer[cr + 1] === "\n" ? 2 : 1;
      } else if (lf !== -1) {
        end = lf;
        skip = 1;
      } else {
        break;
      }
      const line = buffer.slice(0, end);
      buffer = buffer.slice(end + skip);
      if (line.length === 0) {
        const frame = dispatch();
        if (frame !== null) {
          frames.push(frame);
        }
        continue;
      }
      if (line.startsWith(":")) {
        continue;
      }
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) {
        value = value.slice(1);
      }
      if (field === "data") {
        dataLines.push(value);
      } else if (field === "event") {
        eventName = value;
      } else if (field === "id") {
        lastId = value;
      }
    }
    return frames;
  };
}