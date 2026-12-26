/** Dual control (ADR-017, Phase 16 D5): request, wait a day, sign with the offline key, execute.
 * The server decides everything; this shows its answers and the line that has to be signed. */

import { useState, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CopyButton } from "../../components/CopyButton.js";
import { ReauthForm } from "../../components/ReauthForm.js";
import * as api from "../../lib/api/endpoints.js";
import type { Kind, OperationItem, OperationsReply } from "../../lib/api/schema.js";
import { errorText } from "../../lib/errors.js";

const OPERATIONS = ["operations"] as const;

interface Field {
  name: string;
  /** Numbers have a default, texts start empty. */
  value: string;
  number: boolean;
}

/** Parameters are typed again at the execution: the server keeps only their hash. */
const FIELDS: Partial<Record<Kind, readonly Field[]>> = {
  full_export: [{ name: "recipient", value: "", number: false }],
  backup_policy: [
    { name: "keep_daily", value: "14", number: true },
    { name: "keep_weekly", value: "8", number: true },
    { name: "keep_monthly", value: "12", number: true },
    { name: "offsite", value: "", number: false },
  ],
};

type Values = Record<string, string>;

export function paramsOf(kind: Kind, values: Values): Record<string, number | string> {
  return Object.fromEntries(
    (FIELDS[kind] ?? []).map(({ name, value, number }) => {
      const text = (values[name] ?? value).trim();
      return [name, number ? Number(text) : text];
    }),
  );
}

function Params(props: {
  kind: Kind;
  values: Values;
  change: (values: Values) => void;
}): JSX.Element {
  const { t } = useTranslation();
  const { kind, values, change } = props;
  return (
    <>
      {(FIELDS[kind] ?? []).map(({ name, value, number }) => (
        <label key={name}>
          {t(`operations.param.${name}`)}
          <input
            type={number ? "number" : "text"}
            dir="ltr"
            name={name}
            value={values[name] ?? value}
            onChange={(event) => {
              change({ ...values, [name]: event.target.value });
            }}
          />
        </label>
      ))}
    </>
  );
}

function RequestForm({ reply, done }: { reply: OperationsReply; done: () => Promise<void> }): JSX.Element {
  const { t } = useTranslation();
  const [kind, setKind] = useState<Kind>("global_purge");
  const [values, setValues] = useState<Values>({});
  const [typed, setTyped] = useState("");
  const [confirming, setConfirming] = useState(false);
  const phrase = reply.kinds.find((item) => item.kind === kind)?.phrase ?? "";
  const close = (): void => {
    setConfirming(false);
  };
  const send = async (): Promise<void> => {
    await api.requestOperation({ kind, params: paramsOf(kind, values), confirmation: typed });
    setTyped("");
    close();
    await done();
  };
  return (
    <div data-testid="operation-request">
      <label>
        {t("operations.kind")}
        <select
          value={kind}
          onChange={(event) => {
            setKind(event.target.value as Kind);
            setTyped("");
            close();
          }}
        >
          {reply.kinds.map((item) => (
            <option key={item.kind} value={item.kind}>
              {t(`operations.name.${item.kind}`)}
            </option>
          ))}
        </select>
      </label>
      <Params kind={kind} values={values} change={setValues} />
      <label>
        {t("operations.type", { phrase })}
        <input
          type="text"
          dir="ltr"
          name="confirmation"
          autoComplete="off"
          value={typed}
          onChange={(event) => {
            setTyped(event.target.value);
          }}
        />
      </label>
      {confirming ? (
        <ReauthForm scope="dual_control" action={send} onCancel={close} />
      ) : (
        <button
          type="button"
          disabled={typed !== phrase || reply.offline_key === null}
          onClick={() => {
            setConfirming(true);
          }}
        >
          {t("operations.request")}
        </button>
      )}
    </div>
  );
}

function ExecuteForm({ item, done }: { item: OperationItem; done: () => Promise<void> }): JSX.Element {
  const { t } = useTranslation();
  const [values, setValues] = useState<Values>({});
  const [signature, setSignature] = useState("");
  const [confirming, setConfirming] = useState(false);
  const close = (): void => {
    setConfirming(false);
  };
  const send = async (): Promise<void> => {
    await api.executeOperation(item.id, { params: paramsOf(item.kind, values), signature });
    close();
    await done();
  };
  return (
    <details>
      <summary>{t("operations.execute")}</summary>
      <p className="hint">{t("operations.signHint")}</p>
      <pre dir="ltr" tabIndex={0} data-testid="operation-line">
        {item.line}
      </pre>
      <CopyButton text={`${item.line}\n`} />
      <Params kind={item.kind} values={values} change={setValues} />
      <label>
        {t("operations.signature")}
        <textarea
          dir="ltr"
          name="signature"
          value={signature}
          onChange={(event) => {
            setSignature(event.target.value);
          }}
        />
      </label>
      {confirming ? (
        <ReauthForm scope="dual_control" action={send} onCancel={close} />
      ) : (
        <button
          type="button"
          disabled={signature.trim() === ""}
          onClick={() => {
            setConfirming(true);
          }}
        >
          {t("operations.execute")}
        </button>
      )}
    </details>
  );
}

const STATE_CLASS: Partial<Record<OperationItem["state"], string>> = {
  PENDING: "yellow",
  AUTHORIZED: "red",
};

export function OperationsView(props: {
  reply: OperationsReply;
  done: () => Promise<void>;
  cancel: (item: OperationItem) => void;
}): JSX.Element {
  const { t } = useTranslation();
  const { reply, done, cancel } = props;
  return (
    <section data-testid="operations">
      <h2>{t("operations.title")}</h2>
      <p className="hint">{t("operations.hint")}</p>
      <p className={reply.offline_key === null ? "error" : "hint"}>
        {reply.offline_key === null
          ? t("operations.noKey")
          : t("operations.key", { id: reply.offline_key })}
      </p>
      <ul className="library">
        {reply.items.map((item) => (
          <li key={item.id} className="library-row" data-testid="operation">
            <div>
              <span className={`badge ${STATE_CLASS[item.state] ?? ""}`}>
                {t(`operations.state.${item.state}`)}
              </span>
              <strong>{t(`operations.name.${item.kind}`)}</strong>
              {item.break_glass && <span className="badge red">{t("operations.breakGlass")}</span>}
            </div>
            <p className="hint">
              {t("operations.from", { time: item.executes_at.slice(0, 16).replace("T", " ") })}
            </p>
            {(item.state === "PENDING" || item.state === "AUTHORIZED") && (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  cancel(item);
                }}
              >
                {t("operations.cancel")}
              </button>
            )}
            {item.state === "PENDING" && <ExecuteForm item={item} done={done} />}
          </li>
        ))}
      </ul>
      <RequestForm reply={reply} done={done} />
    </section>
  );
}

export function Operations(): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [failure, setFailure] = useState<unknown>(null);
  const reply = useQuery({ queryKey: OPERATIONS, queryFn: api.operations });
  const done = (): Promise<void> => queryClient.invalidateQueries({ queryKey: OPERATIONS });
  const cancel = (item: OperationItem): void => {
    setFailure(null);
    api.cancelOperation(item.id).then(done).catch(setFailure);
  };
  const error = failure ?? reply.error;
  return (
    <>
      {error !== null && (
        <p className="error" role="alert">
          {errorText(t, error)}
        </p>
      )}
      {reply.data !== undefined && (
        <OperationsView reply={reply.data} done={done} cancel={cancel} />
      )}
    </>
  );
}
