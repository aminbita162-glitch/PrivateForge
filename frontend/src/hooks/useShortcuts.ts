/** Keyboard shortcuts (Phase 8 D5): Ctrl/Cmd+K focuses the chat search, Esc
 * stops a running stream. */

import { useEffect } from "react";

export interface ShortcutHandlers {
  onSearchFocus: () => void;
  onStop: () => void;
}

export function useShortcuts({ onSearchFocus, onStop }: ShortcutHandlers): void {
  useEffect(() => {
    const onKeydown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        onStop();
        return;
      }
      if (event.key.toLowerCase() === "k" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        onSearchFocus();
      }
    };
    window.addEventListener("keydown", onKeydown);
    return () => {
      window.removeEventListener("keydown", onKeydown);
    };
  }, [onSearchFocus, onStop]);
}

/** Focus the sidebar search input (data attribute selector, D5). */
export function focusSidebarSearch(): void {
  const input = document.querySelector<HTMLInputElement>("[data-sidebar-search]");
  input?.focus();
}