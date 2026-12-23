/** External link with a confirmation dialog (Phase 8 D4): `rel=noopener
 * noreferrer` always; an absolute URL opens only after the owner confirms. */

import type { JSX } from "react";
import { useTranslation } from "react-i18next";

export interface ConfirmLinkProps {
  href?: string | undefined;
  title?: string | undefined;
  children?: React.ReactNode;
}

function isExternal(url: string): boolean {
  try {
    const parsed = new URL(url, window.location.origin);
    return parsed.origin !== window.location.origin;
  } catch {
    return false;
  }
}

export function ConfirmLink({ href, title, children }: ConfirmLinkProps): JSX.Element {
  const { t } = useTranslation();
  const url = href ?? "";
  if (url.length === 0) {
    // The sanitizer dropped the target: plain text, not a link to the current page.
    return <span>{children}</span>;
  }
  const onClick = (event: React.MouseEvent<HTMLAnchorElement>): void => {
    if (isExternal(url) && !window.confirm(t("chat.confirmLink", { url }))) {
      event.preventDefault();
    }
  };
  return (
    <a href={url} title={title} rel="noopener noreferrer" onClick={onClick}>
      {children}
    </a>
  );
}
