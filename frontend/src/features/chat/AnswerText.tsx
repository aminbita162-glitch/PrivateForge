/** Text of a message with the list of its sources (Phase 13 D9). */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";
import { Markdown } from "../../components/Markdown.js";
import { splitSources } from "../../lib/citations.js";

export function AnswerText({ content }: { content: string }): JSX.Element {
  const { t } = useTranslation();
  const { text, sources } = splitSources(content);
  return (
    <>
      <Markdown source={text} sources={sources} />
      {sources.length > 0 && (
        <aside className="sources" aria-label={t("chat.sources")} data-testid="sources">
          <h3>{t("chat.sources")}</h3>
          <ol>
            {sources.map((source, index) => (
              <li key={index}>
                <bdi>{source}</bdi>
              </li>
            ))}
          </ol>
        </aside>
      )}
    </>
  );
}
