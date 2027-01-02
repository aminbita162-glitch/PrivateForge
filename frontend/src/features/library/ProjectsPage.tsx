/** Projects (Phase 13 D5, D9): instructions, defaults, documents, repository, deletion. */

import { useState, type FormEvent, type JSX } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useAction } from "../../hooks/useAction.js";
import { PROJECTS, useDocuments, useProjects } from "../../hooks/useLibrary.js";
import * as api from "../../lib/api/endpoints.js";
import type { DocumentItem, ProjectItem } from "../../lib/api/schema.js";
import { ACCEPTED_DOCUMENTS } from "../../lib/files.js";
import { navigate } from "../../lib/router.js";
import { LEVEL_LABELS, LEVELS, type Level } from "../chat/SensitivitySwitch.js";
import { DOCUMENTS, DocumentTable } from "./DocumentTable.js";
import { ImportDialog } from "./ImportDialog.js";
import { UploadButton } from "./UploadButton.js";

const MAX_INSTRUCTIONS = 8000;

function levelOf(value: string): Level {
  return LEVELS.find((level) => level === value) ?? "LOCAL_ONLY";
}

function ProjectForm({ project }: { project: ProjectItem }): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  const [name, setName] = useState(project.name);
  const [instructions, setInstructions] = useState(project.instructions ?? "");
  const [sensitivity, setSensitivity] = useState(levelOf(project.default_sensitivity));
  const [profile, setProfile] = useState(project.default_profile_id ?? "");
  const [saved, setSaved] = useState(false);

  const save = async (): Promise<void> => {
    await api.patchProject(project.id, {
      name,
      instructions: instructions.trim().length === 0 ? null : instructions,
      default_sensitivity: sensitivity,
      default_profile_id: profile === "" ? null : profile,
    });
    setSaved(true);
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: PROJECTS }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
    ]);
  };
  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    setSaved(false);
    run(save);
  };

  return (
    <form className="project-form" onSubmit={onSubmit}>
      <label>
        {t("projects.name")}
        <input
          dir="auto"
          name="name"
          required
          maxLength={200}
          value={name}
          onChange={(event) => {
            setName(event.target.value);
          }}
        />
      </label>
      <label>
        {t("projects.instructions")}
        <textarea
          dir="auto"
          name="instructions"
          maxLength={MAX_INSTRUCTIONS}
          value={instructions}
          onChange={(event) => {
            setInstructions(event.target.value);
          }}
        />
      </label>
      <label>
        {t("projects.sensitivity")}
        <select
          name="sensitivity"
          value={sensitivity}
          onChange={(event) => {
            setSensitivity(levelOf(event.target.value));
          }}
        >
          {LEVELS.map((level) => (
            <option key={level} value={level}>
              {t(LEVEL_LABELS[level])}
            </option>
          ))}
        </select>
      </label>
      <p className="hint">{t("projects.sensitivityHint")}</p>
      <label>
        {t("chat.model")}
        <select
          name="profile"
          value={profile}
          onChange={(event) => {
            setProfile(event.target.value);
          }}
        >
          <option value="">{t("chat.modelDefault")}</option>
          {(models.data?.models ?? []).map((model) => (
            <option key={model.id} value={model.id}>
              {model.display_name}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className="primary" disabled={busy}>
        {t("common.save")}
      </button>
      {saved && !busy && error === null && <span role="status">{t("projects.saved")}</span>}
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

function DeleteProject(props: { project: ProjectItem; onDone: () => void }): JSX.Element {
  const { project, onDone } = props;
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const [asking, setAsking] = useState(false);
  const remove = (documents: "keep" | "delete"): void => {
    run(async () => {
      await api.deleteProject(project.id, documents);
      onDone();
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: PROJECTS }),
        queryClient.invalidateQueries({ queryKey: DOCUMENTS }),
        queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      ]);
    });
  };
  if (!asking) {
    return (
      <button
        type="button"
        className="secondary"
        onClick={() => {
          setAsking(true);
        }}
      >
        {t("projects.delete")}
      </button>
    );
  }
  return (
    <section className="purge" aria-label={t("projects.delete")}>
      <p>{t("projects.deleteArchive")}</p>
      <p>{t("projects.deleteExplain")}</p>
      <div className="actions">
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            remove("keep");
          }}
        >
          {t("projects.deleteKeep")}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            remove("delete");
          }}
        >
          {t("projects.deleteAll")}
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setAsking(false);
          }}
        >
          {t("common.cancel")}
        </button>
      </div>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function ProjectDetails(props: {
  project: ProjectItem;
  documents: DocumentItem[];
  onDeleted: () => void;
}): JSX.Element {
  const { project, documents, onDeleted } = props;
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { error, run } = useAction();
  const [importing, setImporting] = useState(false);
  const newChat = async (): Promise<void> => {
    const created = await api.createConversation({ project_id: project.id });
    await queryClient.invalidateQueries({ queryKey: ["conversations"] });
    navigate({ name: "chat", conversationId: created.id });
  };
  return (
    <section className="project" aria-label={project.name} data-testid="project">
      <div className="actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            run(newChat);
          }}
        >
          {t("projects.newChat")}
        </button>
        <button
          type="button"
          onClick={() => {
            setImporting(true);
          }}
        >
          {t("projects.import")}
        </button>
        <UploadButton
          label={t("documents.add")}
          accept={ACCEPTED_DOCUMENTS}
          path="/documents"
          fields={{ project_id: project.id }}
        />
      </div>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <ProjectForm project={project} />
      <h2>{t("documents.title")}</h2>
      <DocumentTable documents={documents} />
      <DeleteProject project={project} onDone={onDeleted} />
      {importing && (
        <ImportDialog
          projectId={project.id}
          onClose={() => {
            setImporting(false);
          }}
        />
      )}
    </section>
  );
}

export function ProjectsPage(): JSX.Element {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { busy, error, run } = useAction();
  const projects = useProjects();
  const documents = useDocuments();
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [sourcePrompt, setSourcePrompt] = useState("");
  const [createdProject, setCreatedProject] = useState<ProjectItem | null>(null);
  const open = projects.find((project) => project.id === openId);

  const create = async (): Promise<void> => {
    const made = createdProject ?? (await api.createProject(name));
    setCreatedProject(made);
    void queryClient.invalidateQueries({ queryKey: PROJECTS });
    const conversation = await api.createConversation({
      project_id: made.id,
      source_prompt: sourcePrompt,
    });
    void queryClient.invalidateQueries({ queryKey: ["conversations"] });
    navigate({ name: "chat", conversationId: conversation.id });
  };
  const onSubmit = (event: FormEvent): void => {
    event.preventDefault();
    if (name.trim().length > 0 && sourcePrompt.trim().length > 0) {
      run(create);
    }
  };

  return (
    <main className="library-page">
      <h1>{t("projects.title")}</h1>
      <button
        type="button"
        className="primary"
        aria-expanded={creating}
        aria-controls="new-project-form"
        onClick={() => {
          setCreating(!creating);
        }}
      >
        {t("projects.new")}
      </button>
      <div id="new-project-form" hidden={!creating}>
        <form className="project-form" onSubmit={onSubmit}>
          <label>
            {t("projects.name")}
            <input
              dir="auto"
              name="project"
              required
              maxLength={200}
              value={name}
              disabled={busy || createdProject !== null}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          </label>
          <label>
            {t("projects.sourcePrompt")}
            <textarea
              dir="auto"
              name="source_prompt"
              required
              rows={12}
              value={sourcePrompt}
              disabled={busy}
              onChange={(event) => {
                setSourcePrompt(event.target.value);
              }}
            />
          </label>
          <button type="submit" className="primary" disabled={busy}>
            {t("projects.create")}
          </button>
        </form>
      </div>
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <ul className="tabs">
        {projects.map((project) => (
          <li key={project.id}>
            <button
              type="button"
              aria-pressed={project.id === openId}
              onClick={() => {
                setOpenId(project.id);
              }}
            >
              <bdi>{project.name}</bdi>
            </button>
          </li>
        ))}
      </ul>
      {open !== undefined && (
        <ProjectDetails
          key={open.id}
          project={open}
          documents={documents.filter((item) => item.project_id === open.id)}
          onDeleted={() => {
            setOpenId(null);
          }}
        />
      )}
    </main>
  );
}
