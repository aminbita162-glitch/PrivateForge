/** TOTP enrollment (Phase 8 D3): QR from the otpauth URI drawn with the
 * vendored QR library to an inline SVG (no remote service), two consecutive
 * codes to activate, recovery codes shown exactly once. */

import { useEffect, useState, type FormEvent, type JSX } from "react";
import { useTranslation } from "react-i18next";
import * as api from "../../lib/api/endpoints.js";
import { qrSvg } from "../../lib/qr/render.js";
import { CopyButton } from "../../components/CopyButton.js";
import { navigate } from "../../lib/router.js";
import { useAuth } from "../../app/stores.js";

export function EnrollPage(): JSX.Element {
  const { t } = useTranslation();
  const me = useAuth((state) => state.me);
  const [enrollment, setEnrollment] = useState<{ secret: string; uri: string } | null>(null);
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .totpEnroll()
      .then((reply) => {
        if (active) {
          setEnrollment({ secret: reply.secret, uri: reply.otpauth_uri });
        }
      })
      .catch(() => {
        if (active) {
          setError(t("common.error"));
        }
      });
    return () => {
      active = false;
    };
  }, [t]);

  const onSubmit = async (event: FormEvent): Promise<void> => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const reply = await api.totpVerify({
        first_code: first.trim(),
        second_code: second.trim(),
      });
      setCodes(reply.recovery_codes);
    } catch {
      setError(t("enroll.rejected"));
    } finally {
      setBusy(false);
    }
  };

  const qr = enrollment === null ? null : qrSvg(enrollment.uri);
  const done = (): void => {
    if (me !== null) {
      useAuth.getState().setMe({ ...me, totp_enabled: true });
    }
    navigate({ name: "chat", conversationId: null });
  };

  return (
    <main className="enroll-page">
      <h1>{t("enroll.title")}</h1>
      {error !== null && <p className="error" role="alert">{error}</p>}
      {codes === null && enrollment !== null && qr !== null && (
        <>
          <p>{t("enroll.scan")}</p>
          <svg
            className="qr"
            viewBox={`0 0 ${String(qr.size)} ${String(qr.size)}`}
            width="220"
            height="220"
            role="img"
            aria-label="TOTP enrollment QR code"
          >
            <path d={qr.path} />
          </svg>
          <p>
            {t("enroll.secretLabel")}: <code>{enrollment.secret}</code>
            <CopyButton text={enrollment.secret} />
          </p>
          <form onSubmit={(event) => void onSubmit(event)}>
            <label>
              {t("enroll.code1")}
              <input
                type="text"
                name="first_code"
                value={first}
                onChange={(event) => {
                  setFirst(event.target.value);
                }}
                required
              />
            </label>
            <label>
              {t("enroll.code2")}
              <input
                type="text"
                name="second_code"
                value={second}
                onChange={(event) => {
                  setSecond(event.target.value);
                }}
                required
              />
            </label>
            <button type="submit" disabled={busy}>
              {t("enroll.submit")}
            </button>
          </form>
        </>
      )}
      {codes !== null && (
        <section>
          <h2>{t("enroll.recoveryTitle")}</h2>
          <p>{t("enroll.recoveryHint")}</p>
          <ul className="recovery-codes">
            {codes.map((code) => (
              <li key={code}>
                <code>{code}</code>
              </li>
            ))}
          </ul>
          <CopyButton text={codes.join("\n")} />
          <button type="button" onClick={done}>
            {t("enroll.continue")}
          </button>
        </section>
      )}
    </main>
  );
}