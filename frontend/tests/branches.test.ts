import { describe, expect, it } from "vitest";
import type { MessageItem } from "../src/lib/api/schema.js";
import { activePath, newestLeaf, nextBranchLeaf, siblingsOf } from "../src/lib/branches.js";

function message(id: string, parent: string | null, branch = 0): MessageItem {
  return {
    attachments: 0,
    branch_index: branch,
    completed_at: null,
    content: id,
    cost_usd: null,
    created_at: "2026-01-01T00:00:00Z",
    error_code: null,
    id,
    model_profile_id: null,
    parent_id: parent,
    role: id.startsWith("q") ? "user" : "assistant",
    status: "COMPLETED",
    tokens_in: null,
    tokens_out: null,
  };
}

/** q1 has two answers (a1, a2); the edited question q2 is a second root. */
const TREE = [
  message("q2", null, 1),
  message("a3", "q2"),
  message("q1", null, 0),
  message("a2", "q1", 1),
  message("a1", "q1", 0),
];

describe("message branches", () => {
  it("walks from the active leaf to the root", () => {
    expect(activePath(TREE, "a2").map((m) => m.id)).toEqual(["q1", "a2"]);
    expect(activePath(TREE, null)).toEqual([]);
    expect(activePath(TREE, "missing")).toEqual([]);
  });

  it("counts versions over the whole tree, not over the active path", () => {
    expect(siblingsOf(TREE, message("a2", "q1", 1)).map((m) => m.id)).toEqual(["a1", "a2"]);
    expect(siblingsOf(TREE, message("q2", null, 1)).map((m) => m.id)).toEqual(["q1", "q2"]);
  });

  it("activates the newest leaf of the next version and wraps around", () => {
    expect(newestLeaf(TREE, "q1")).toBe("a2");
    expect(nextBranchLeaf(TREE, "q1")).toBe("a3");
    expect(nextBranchLeaf(TREE, "q2")).toBe("a2");
    expect(nextBranchLeaf(TREE, "a3")).toBe("a3");
    expect(nextBranchLeaf(TREE, "missing")).toBeNull();
  });
});
