/** Watchlist, glossary, default sensitivity (Phase 15 D6) and the escrow flag (Phase 16 D2). The server keeps them encrypted
 * and applies them; a change can weaken the protection, so it needs a re-authentication. */

import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ReauthForm } from "../../components/ReauthForm.js";
import * as api from "../../lib/api/endpoints.js";
import type { UserSettings, WatchItem } from "../../lib/api/schema.js";
import { errorText } from "../../lib/errors.js";

type Sensitivity = NonNullable<UserSettings["default_sensitivity"]>;

const SETTINGS = ["settings"] as const;
const LEVELS: readonly { value: Sensitivity; label: string }[] = [
  { value: "PUBLIC", label: "chat.sensitivityPublic" },
  { value: "SENSITIVE", label: "chat.sensitivitySensitive" },
  { value: "LOCAL_ONLY", label: "chat.sensitivityLocalOnly" },
];

/** One term per line; empty lines are no terms. */
export function lines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
}

export function PolicyForm({ saved }: { saved: UserSettings }): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [level, setLevel] = useState<Sensitivity>(saved.default_sensitivity ?? "SENSITIVE");
  const [watchlist, setWatchlist] = useState<WatchItem[]>(saved.watchlist ?? []);
  const [glossary, setGlossary] = useState((saved.glossary ?? []).join("\n"));
  const [escrow, setEscrow] = useState(saved.escrow_confirmed ?? false);
  const [state, setState] = useState<"edit" | "confirm" | "saved">("edit");

  const edited = (): void => {
    setState("edit");
  };
  const change = (index: number, item: WatchItem | null): void => {
    setWatchlist(watchlist.flatMap((old, at) => (at !== index ? [old] : item === null ? [] : [item])));
    edited();
  };
  const save = async (): Promise<void> => {
    await api.saveSettings({
      default_sensitivity: level,
      watchlist: watchlist.filter(({ text }) => text.trim().length > 0),
      glossary: lines(glossary),
      escrow_confirmed: escrow,
    });
    await queryClient.invalidateQueries({ queryKey: SETTINGS });
    setState("saved");
  };

  return (
    <>
      <section>
        <h2 id="default-sensitivity-title">{t("settings.defaultSensitivity")}</h2>
        <div>
          <select
            aria-labelledby="default-sensitivity-title"
            data-testid="default-sensitivity"
            value={level}
            onChange={(event) => {
              setLevel(event.target.value as Sensitivity);
              edited();
            }}
          >
            {LEVELS.map(({ value, label }) => (
              <option key={value} value={value}>
                {t(label)}
              </option>
            ))}
          </select>
        </div>
      </section>
      <section>
        <h2>{t("policy.watchlist")}</h2>
        <p className="hint">{t("policy.watchlistHint")}</p>
        <ul className="watchlist">
          {watchlist.map((item, index) => (
            <li key={index} data-testid="watch-item">
              <input
                type="text"
                dir="auto"
                maxLength={200}
                value={item.text}
                aria-label={t("policy.term", { index: index + 1 })}
                onChange={(event) => {
                  change(index, { ...item, text: event.target.value });
                }}
              />
              <label>
                <input
                  type="checkbox"
                  checked={item.is_regex ?? false}
                  onChange={(event) => {
                    change(index, { ...item, is_regex: event.target.checked });
                  }}
                />
                {t("policy.pattern")}
              </label>
              <button
                type="button"
                className="icon"
                aria-label={t("policy.remove", { index: index + 1 })}
                onClick={() => {
                  change(index, null);
                }}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
        <div>
          <button
            type="button"
            onClick={() => {
              setWatchlist([...watchlist, { text: "", is_regex: false }]);
              edited();
            }}
          >
            {t("policy.add")}
          </button>
        </div>
      </section>
      <section>
        <h2 id="glossary-title">{t("policy.glossary")}</h2>
        <p className="hint">{t("policy.glossaryHint")}</p>
        <textarea
          name="glossary"
          dir="auto"
          aria-labelledby="glossary-title"
          value={glossary}
          onChange={(event) => {
            setGlossary(event.target.value);
            edited();
          }}
        />
      </section>
      <section>
        <h2>{t("escrow.title")}</h2>
        <p className="hint">{t("escrow.hint")}</p>
        <label>
          <input
            type="checkbox"
            name="escrow_confirmed"
            checked={escrow}
            onChange={(event) => {
              setEscrow(event.target.checked);
              edited();
            }}
          />
          {t("escrow.confirm")}
        </label>
      </section>
      <section>
        {state === "confirm" ? (
          <ReauthForm scope="policy_change" action={save} onCancel={edited} />
        ) : (
          <div>
            <button
              type="button"
              className="primary"
              onClick={() => {
                setState("confirm");
              }}
            >
              {t("policy.save")}
            </button>
          </div>
        )}
        <p role="status" className="hint">
          {state === "saved" ? t("policy.saved") : ""}
        </p>
      </section>
    </>
  );
}

export function PolicySettings(): JSX.Element {
  const { t } = useTranslation();
  // Another tab may have changed them: an old copy must not be edited.
  const saved = useQuery({ queryKey: SETTINGS, queryFn: api.settings, gcTime: 0 });
  if (saved.data !== undefined) {
    return <PolicyForm saved={saved.data} />;
  }
  return saved.isError ? (
    <p className="error" role="alert">
      {errorText(t, saved.error)}
    </p>
  ) : (
    <p>{t("common.loading")}</p>
  );
}
