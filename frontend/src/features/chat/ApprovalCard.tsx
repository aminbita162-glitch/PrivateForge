/** Approval of one sanitized picture (Phase 12 D7, D8). What is shown is what would be sent:
 * the bytes come from the server through an authenticated request and a blob: address. */

import { useEffect, useState, type JSX } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { fileContent } from "../../lib/files.js";

async function sha256(content: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await content.arrayBuffer());
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function ApprovalCard({ approvalId }: { approvalId: string }): JSX.Element | null {
  const { t } = useTranslation();
  const [address, setAddress] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [decided, setDecided] = useState(false);
  const approval = useQuery({
    queryKey: ["approval", approvalId],
    queryFn: () => api.getApproval(approvalId),
    gcTime: 0,
  });
  const fileId = approval.data?.file_id;
  const expected = approval.data?.sanitized_sha256;

  useEffect(() => {
    if (fileId === undefined) {
      return undefined;
    }
    let created: string | null = null;
    let left = false;
    const load = async (): Promise<void> => {
      const content = await fileContent(fileId);
      if ((await sha256(content)) !== expected) {
        throw new Error("the picture is not the one that would be sent");
      }
      if (!left) {
        created = URL.createObjectURL(content);
        setAddress(created);
      }
    };
    load().catch(() => {
      setFailed(true);
    });
    return () => {
      left = true;
      if (created !== null) {
        URL.revokeObjectURL(created);
      }
    };
  }, [fileId, expected]);

  const decide = (approve: boolean): void => {
    setDecided(true);
    api.decideApproval(approvalId, approve).catch(() => {
      setFailed(true);
      setDecided(false);
    });
  };

  if (decided && !failed) {
    return null;
  }
  const hidden = Object.entries(approval.data?.hidden ?? {});
  return (
    <section className="approval" aria-label={t("approval.title")} data-testid="approval">
      <h2>{t("approval.title")}</h2>
      <p>{t("approval.explain")}</p>
      {(failed || approval.isError) && (
        <p className="error" role="alert">
          {t("approval.failed")}
        </p>
      )}
      {address !== null && <img src={address} alt={t("approval.imageAlt")} />}
      <p className="hint">
        {hidden.length === 0 ? (
          t("approval.nothingHidden")
        ) : (
          <>
            {t("approval.hidden")}{" "}
            <bdi dir="ltr">
              {hidden.map(([kind, number]) => `${kind} × ${String(number)}`).join(", ")}
            </bdi>
          </>
        )}
      </p>
      <button
        type="button"
        className="primary"
        disabled={address === null || decided}
        onClick={() => {
          decide(true);
        }}
      >
        {t("approval.approve")}
      </button>
      <button
        type="button"
        className="secondary"
        disabled={approval.data === undefined || decided}
        onClick={() => {
          decide(false);
        }}
      >
        {t("approval.reject")}
      </button>
    </section>
  );
}
