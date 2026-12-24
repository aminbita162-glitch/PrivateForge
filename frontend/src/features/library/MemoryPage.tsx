/** Memory (Phase 13 D4): the user writes every note; the assistant never does. */

import { useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import * as api from "../../lib/api/endpoints.js";

const MEMORY = ["memory"] as const;
const MAX_NOTE = 2000;

export function MemoryPage(): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const [text, setText] = useState("");
  const list = useQuery({ queryKey: MEMORY, queryFn: api.memory });
  const items = list.data?.items ?? [];

  const change = (work: () => Promise<unknown>): void => {
    run(async () => {
      await work();
      await queryClient.invalidateQueries({ queryKey: MEMORY });
    });
  };
  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (text.trim().length > 0) {
      change(async () => {
        await api.createMemory(text);
        setText("");
      });
    }
  };

  return (
    <main className="library-page">
      <h1>{t("memory.title")}</h1>
      <p className="hint">{t("memory.hint")}</p>
      <form onSubmit={onSubmit}>
        <textarea
          dir="auto"
          name="note"
          value={text}
          maxLength={MAX_NOTE}
          aria-label={t("memory.note")}
          placeholder={t("memory.note")}
          onChange={(event) => {
            setText(event.target.value);
          }}
        />
        <button type="submit" className="primary" disabled={busy}>
          {t("memory.add")}
        </button>
      </form>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {items.length === 0 && list.isSuccess && <p className="hint">{t("memory.empty")}</p>}
      <ul className="library">
        {items.map((item) => (
          <li key={item.id} className="library-row" data-testid="memory-item">
            <p dir="auto">{item.content}</p>
            <div className="actions">
              <label>
                <input
                  type="checkbox"
                  checked={item.enabled}
                  disabled={busy}
                  onChange={() => {
                    change(() => api.switchMemory(item.id, !item.enabled));
                  }}
                />
                {t("memory.enabled")}
              </label>
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => {
                  change(() => api.deleteMemory(item.id));
                }}
              >
                {t("common.delete")}
              </button>
            </div>
          </li>
        ))}
      </ul>
    </main>
  );
}
