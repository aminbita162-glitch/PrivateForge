/** The temporary chat of this tab (Phase 13 D7). Its id is only here: no list of the server
 * names it, and it ends together with the page. */

import { create } from "zustand";
import * as api from "../../lib/api/endpoints.js";

interface TemporaryState {
  id: string | null;
  set: (id: string | null) => void;
}

export const useTemporary = create<TemporaryState>()((set) => ({
  id: null,
  set: (id) => {
    set({ id });
  },
}));

/** Ends the chat; the server may have done that already. */
export async function endTemporary(leaving = false): Promise<void> {
  const { id, set } = useTemporary.getState();
  if (id === null) {
    return;
  }
  set(null);
  await api.deleteConversation(id, leaving).catch(() => undefined);
}

export async function startTemporary(sensitivity: string): Promise<string> {
  await endTemporary();
  const made = await api.createConversation({ temporary: true, sensitivity });
  useTemporary.getState().set(made.id);
  return made.id;
}

/** A closed tab, a reload and a new address all end the page, and the chat with it. */
export function endWithPage(): () => void {
  const onHide = (): void => {
    void endTemporary(true);
  };
  window.addEventListener("pagehide", onHide);
  return () => {
    window.removeEventListener("pagehide", onHide);
  };
}
