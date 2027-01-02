import { renderToStaticMarkup } from "react-dom/server";
import type { JSX } from "react";
import { I18nextProvider } from "react-i18next";
import { beforeAll, describe, expect, it } from "vitest";

import { DashboardView, type DashboardViewProps } from "../src/features/dashboard/DashboardPage";
import { MessageList } from "../src/features/chat/MessageList";
import { Gallery, unfinished } from "../src/features/library/FilesPage";
import i18n from "../src/i18n/index";
import type { FileItem, MessageItem, ModelItem } from "../src/lib/api/schema";
import { pathForRoute, routeFromPath } from "../src/lib/router";

function render(element: JSX.Element): string {
  return renderToStaticMarkup(<I18nextProvider i18n={i18n}>{element}</I18nextProvider>);
}

beforeAll(async () => {
  await i18n.changeLanguage("en");
});

const MODEL: ModelItem = {
  id: "m",
  display_name: "Local",
  provider: "local",
  is_enabled: true,
  supports_vision: null,
  context_window: 4096,
  max_output_tokens: 1024,
  price_in: null,
  price_out: null,
};

const READY: DashboardViewProps = {
  settings: { default_sensitivity: "SENSITIVE" },
  models: { models: [MODEL], active_id: "m" },
  reachable: true,
  hasFiles: false,
};

const FILE: FileItem = {
  id: "f",
  mime: "text/plain",
  size: 1,
  scan_status: "CLEAN",
  parse_status: "COMPLETED",
  original_name: "notes.txt",
  created_at: "2027-01-01T00:00:00Z",
};

describe("dashboard", () => {
  it("shows mode, model and state", () => {
    const html = render(<DashboardView {...READY} />);
    expect(html).toContain("Privacy Gateway");
    expect(html).not.toContain("LOCAL_ONLY");
    expect(html).toContain("Local");
    expect(html).toContain("Backend reachable");
    const local = { default_sensitivity: "LOCAL_ONLY" } as const;
    expect(render(<DashboardView {...READY} settings={local} />)).toContain("LOCAL_ONLY");
  });

  it("claims nothing that it does not know", () => {
    const html = render(
      <DashboardView settings={undefined} models={undefined} reachable={false} hasFiles={false} />,
    );
    expect(html).toContain("Backend not reachable");
    expect(html.match(/Unknown/g)).toHaveLength(2);
    expect(render(<DashboardView {...READY} reachable={null} />)).toContain("Checking");
    const none = { models: [MODEL], active_id: null };
    expect(render(<DashboardView {...READY} models={none} />)).toContain("No model is enabled");
  });

  it("offers the gallery only when there are files", () => {
    expect(render(<DashboardView {...READY} />).match(/<button/g)).toHaveLength(1);
    expect(render(<DashboardView {...READY} hasFiles />)).toContain("Open files and images");
  });

  it("lists recent recovery point identifiers", () => {
    const point = {
      id: "saved-reply",
      conversation_id: "saved-chat",
      completed_at: "2027-01-02T00:00:00Z",
    };
    const html = render(<DashboardView {...READY} recovery={{ points: [point] }} />);
    expect(html).toContain("Recovery");
    expect(html).toContain(point.id);
    expect(html).toContain(point.completed_at);
  });

  it("has addresses for both pages", () => {
    for (const path of ["/dashboard", "/files"]) {
      expect(pathForRoute(routeFromPath(path))).toBe(path);
    }
  });
});

describe("gallery", () => {
  it("lists file names and shows when an upload is still processing", () => {
    expect(render(<Gallery files={[FILE]} />)).toContain("notes.txt");
    const pending = { ...FILE, scan_status: "PENDING", parse_status: "PENDING" };
    expect([unfinished([FILE]), unfinished([FILE, pending])]).toEqual([false, true]);
    expect(render(<Gallery files={[]} />)).toContain("No files yet.");
  });
});

it("says under a question that files were attached", () => {
  const question: MessageItem = {
    attachments: 2,
    branch_index: 0,
    completed_at: null,
    content: "q",
    cost_usd: null,
    created_at: "2027-01-01T00:00:00Z",
    error_code: null,
    id: "q",
    model_profile_id: null,
    parent_id: null,
    role: "user",
    status: "COMPLETED",
    tokens_in: null,
    tokens_out: null,
  };
  const list = (message: MessageItem): string =>
    render(
      <MessageList
        messages={[message]}
        allMessages={[message]}
        activeLeafId={null}
        busy={false}
        streamingContent={null}
        onBranch={() => undefined}
        onEdit={() => undefined}
        onRegenerate={() => undefined}
      />,
    );
  expect(list(question)).toContain("Attached files: 2");
  expect(list({ ...question, attachments: 0 })).not.toContain("Attached files");
});
