/** Message tree helpers (Phase 8 D3): the active path and the branch navigator. */

import type { MessageItem } from "./api/schema.js";

/** Active path: the chain from the active leaf up to the root, in order. */
export function activePath(messages: MessageItem[], activeLeafId: string | null): MessageItem[] {
  const byId = new Map(messages.map((message) => [message.id, message]));
  const path: MessageItem[] = [];
  let cursor = activeLeafId;
  while (cursor !== null) {
    const message = byId.get(cursor);
    if (message === undefined) {
      break;
    }
    path.push(message);
    cursor = message.parent_id;
  }
  return path.reverse();
}

/** All versions of a message (same parent), oldest branch first. */
export function siblingsOf(messages: MessageItem[], message: MessageItem): MessageItem[] {
  return messages
    .filter((other) => other.parent_id === message.parent_id)
    .sort((a, b) => a.branch_index - b.branch_index);
}

/** The newest leaf below a message: the tree shows a whole branch, not its first message. */
export function newestLeaf(messages: MessageItem[], messageId: string): string {
  let leaf = messageId;
  for (;;) {
    const children = messages
      .filter((message) => message.parent_id === leaf)
      .sort((a, b) => b.branch_index - a.branch_index);
    const newest = children[0];
    if (newest === undefined) {
      return leaf;
    }
    leaf = newest.id;
  }
}

/** Leaf to activate when the navigator moves to the next version of a message. */
export function nextBranchLeaf(messages: MessageItem[], messageId: string): string | null {
  const message = messages.find((candidate) => candidate.id === messageId);
  if (message === undefined) {
    return null;
  }
  const siblings = siblingsOf(messages, message);
  const index = siblings.findIndex((sibling) => sibling.id === messageId);
  const next = siblings[(index + 1) % siblings.length];
  return next === undefined ? null : newestLeaf(messages, next.id);
}
