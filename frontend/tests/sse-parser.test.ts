import { describe, expect, it } from "vitest";
import { createFrameParser } from "../src/lib/sse/parser.js";

describe("createFrameParser", () => {
  it("parses one complete frame", () => {
    const feed = createFrameParser();
    const frames = feed('id: 7\nevent: token\ndata: {"delta":"hi"}\n\n');
    expect(frames).toEqual([
      { event: "token", data: '{"delta":"hi"}', id: "7" },
    ]);
  });

  it("joins multi-line data with newlines", () => {
    const feed = createFrameParser();
    const frames = feed("event: message\ndata: a\ndata: b\n\n");
    expect(frames).toEqual([{ event: "message", data: "a\nb", id: null }]);
  });

  it("keeps a partial line buffered until its newline arrives", () => {
    const feed = createFrameParser();
    expect(feed("event: token\nda")).toEqual([]);
    const frames = feed('ta: {"delta":"x"}\n\n');
    expect(frames).toEqual([{ event: "token", data: '{"delta":"x"}', id: null }]);
  });

  it("splits frames across chunks mid-field", () => {
    const feed = createFrameParser();
    expect(feed("id: 1\nev")).toEqual([]);
    expect(feed("ent: usage\nda")).toEqual([]);
    const frames = feed('ta: {"in":1,"out":2}\n\n');
    expect(frames).toEqual([{ event: "usage", data: '{"in":1,"out":2}', id: "1" }]);
  });

  it("drops comment (ping) lines", () => {
    const feed = createFrameParser();
    expect(feed(": ping\n\n")).toEqual([]);
  });

  it("defaults the event name to message", () => {
    const feed = createFrameParser();
    const frames = feed("data: plain\n\n");
    expect(frames[0]?.event).toBe("message");
  });

  it("accepts CRLF and lone CR line endings", () => {
    const feed = createFrameParser();
    const crlf = feed('event: a\r\ndata: 1\r\n\r\n');
    expect(crlf).toEqual([{ event: "a", data: "1", id: null }]);
    const cr = feed("event: b\rdata: 2\r\r");
    expect(cr).toEqual([{ event: "b", data: "2", id: null }]);
  });

  it("takes a CRLF that the network cut in two as one line end", () => {
    const feed = createFrameParser();
    expect(feed("event: a\r")).toEqual([]);
    expect(feed("\ndata: 1\r")).toEqual([]);
    expect(feed("\n\r")).toEqual([{ event: "a", data: "1", id: null }]);
    expect(feed("\ndata: 2\n\n")).toEqual([{ event: "message", data: "2", id: null }]);
  });

  it("keeps the last id across frames and ignores the field value space", () => {
    const feed = createFrameParser();
    feed("id: 5\ndata: x\n\n");
    const frames = feed("event: token\ndata: y\n\n");
    expect(frames[0]?.id).toBe("5");
  });

  it("ignores retry fields and dispatches without data", () => {
    const feed = createFrameParser();
    expect(feed("retry: 100\ndata: \n\n")).toEqual([
      { event: "message", data: "", id: null },
    ]);
    const again = createFrameParser();
    expect(again("retry: 100\nevent: token\ndata: x\n\n")).toEqual([
      { event: "token", data: "x", id: null },
    ]);
  });

  it("handles multiple frames in one chunk", () => {
    const feed = createFrameParser();
    const frames = feed(
      'id: 1\nevent: message.start\ndata: {"id":"m"}\n\nid: 2\nevent: message.end\ndata: {"status":"COMPLETED"}\n\n',
    );
    expect(frames).toEqual([
      { event: "message.start", data: '{"id":"m"}', id: "1" },
      { event: "message.end", data: '{"status":"COMPLETED"}', id: "2" },
    ]);
  });
});