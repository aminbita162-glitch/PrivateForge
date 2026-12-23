/** Copy-to-clipboard button (message content and code blocks, Phase 8 D4). */

import { useState, type JSX } from "react";
import { useTranslation } from "react-i18next";

export interface CopyButtonProps {
  text: string;
  className?: string;
}

export function CopyButton({ text, className }: CopyButtonProps): JSX.Element {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);

  const onCopy = async (): Promise<void> => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => {
        setCopied(false);
      }, 1500);
    } catch {
      setCopied(false);
    }
  };

  return (
    <button type="button" className={className} onClick={() => void onCopy()}>
      {copied ? t("common.copied") : t("common.copy")}
    </button>
  );
}