/** App shell (Phase 8 D3): bootstrap the session, route between the pages,
 * apply language/dir/theme from the persisted preferences. */

import { useEffect, useState, type JSX } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nextProvider, useTranslation } from "react-i18next";
import { me } from "../lib/api/endpoints.js";
import { ApiError } from "../lib/api/client.js";
import { navigate, pathForRoute, routeFromPath, type Route } from "../lib/router.js";
import { isAdmin, useAuth, usePrefs } from "./stores.js";
import i18n, { setLanguage } from "../i18n/index.js";
import { LockedGate } from "../components/LockedGate.js";
import { LoginPage } from "../features/auth/LoginPage.js";
import { PasswordPage } from "../features/auth/PasswordPage.js";
import { EnrollPage } from "../features/auth/EnrollPage.js";
import { ChatPage } from "../features/chat/ChatPage.js";
import { DashboardPage } from "../features/dashboard/DashboardPage.js";
import { SettingsPage } from "../features/settings/SettingsPage.js";
import { endWithPage } from "../features/chat/temporary.js";
import { DocumentsPage } from "../features/library/DocumentsPage.js";
import { FilesPage } from "../features/library/FilesPage.js";
import { MemoryPage } from "../features/library/MemoryPage.js";
import { ProjectsPage } from "../features/library/ProjectsPage.js";
import { EgressAuditPage } from "../features/egress/EgressAuditPage.js";
import { AlertBanner } from "../features/system/AlertBanner.js";
import { EscrowWarning } from "../features/system/EscrowWarning.js";
import { SystemPage } from "../features/system/SystemPage.js";
import { UsagePage } from "../features/usage/UsagePage.js";

const PAGES: readonly { route: Route; label: string; admin?: true }[] = [
  { route: { name: "dashboard" }, label: "dashboard.title" },
  { route: { name: "documents" }, label: "documents.title" },
  { route: { name: "memory" }, label: "memory.title" },
  { route: { name: "egress-audit" }, label: "egress.title" },
  { route: { name: "system" }, label: "system.title", admin: true },
];

const WORKSPACE_PAGES: readonly { route: Route; label: string }[] = [
  { route: { name: "projects" }, label: "projects.title" },
  { route: { name: "chat", conversationId: null }, label: "common.workspaceChats" },
  { route: { name: "settings" }, label: "settings.title" },
  { route: { name: "usage" }, label: "usage.title" },
];

function pageOf(route: Route): JSX.Element {
  switch (route.name) {
    case "dashboard":
      return <DashboardPage />;
    case "files":
      return <FilesPage />;
    case "projects":
      return <ProjectsPage />;
    case "documents":
      return <DocumentsPage />;
    case "memory":
      return <MemoryPage />;
    case "settings":
      return <SettingsPage />;
    case "usage":
      return <UsagePage />;
    case "system":
      return <SystemPage />;
    case "egress-audit":
      return <EgressAuditPage />;
    case "password":
      return <PasswordPage />;
    case "enroll":
      return <EnrollPage />;
    default:
      return <ChatPage />;
  }
}

function Shell(): JSX.Element {
  const { t } = useTranslation();
  const prefs = usePrefs((state) => {
    return state.prefs;
  });
  const [menuOpen, setMenuOpen] = useState(false);
  const [ready, setReady] = useState(false);
  const [route, setRoute] = useState(() => {
    return routeFromPath(typeof window === "undefined" ? "/" : window.location.pathname);
  });

  useEffect(() => {
    const onPop = (): void => {
      setRoute(routeFromPath());
    };
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
    };
  }, []);

  useEffect(endWithPage, []);

  useEffect(() => {
    setLanguage(prefs.language);
    document.documentElement.dataset["theme"] = prefs.theme;
  }, [prefs.language, prefs.theme]);

  useEffect(() => {
    let active = true;
    me()
      .then((reply) => {
        if (!active) {
          return;
        }
        useAuth.getState().setMe(reply);
        setReady(true);
      })
      .catch((error: unknown) => {
        if (!active) {
          return;
        }
        if (error instanceof ApiError) {
          if (error.status === 423) {
            useAuth.getState().setLocked(true);
          } else if (error.status === 401) {
            navigate({ name: "login" });
            setRoute({ name: "login" });
          }
        }
        setReady(true);
      });
    return () => {
      active = false;
    };
  }, []);

  const authed = useAuth((state) => {
    return state.me;
  });
  const locked = useAuth((state) => {
    return state.locked;
  });

  if (!ready) {
    return <p className="loading">{t("common.loading")}</p>;
  }

  const page = authed === null || route.name === "login" ? <LoginPage /> : pageOf(route);
  const go = (next: Route): void => {
    navigate(next);
    setRoute(next);
  };

  return (
    <div className="app">
      {locked ? <LockedGate /> : null}
      <nav className="topbar">
        {authed !== null && (
          <button
            type="button"
            className="icon"
            aria-label={t("common.workspaceMenu")}
            aria-expanded={menuOpen}
            aria-controls="workspace-menu"
            onClick={() => {
              setMenuOpen(!menuOpen);
            }}
          >
            <span aria-hidden="true">&#9776;</span>
          </button>
        )}
        <button
          type="button"
          className="brand"
          onClick={() => {
            go({ name: "chat", conversationId: null });
          }}
        >
          {t("common.appName")}
        </button>
        {authed !== null &&
          PAGES.filter(({ admin }) => admin !== true || isAdmin(authed)).map(({ route: target, label }) => (
            <button
              key={target.name}
              type="button"
              className="icon"
              aria-current={target.name === route.name ? "page" : undefined}
              onClick={() => {
                go(target);
              }}
            >
              {t(label)}
            </button>
          ))}
      </nav>
      {authed !== null && isAdmin(authed) && <AlertBanner path={pathForRoute(route)} />}
      {authed?.role === "owner" && <EscrowWarning />}
      <div className="workspace">
        {authed !== null && (
          <nav
            id="workspace-menu"
            className="workspace-menu"
            aria-label={t("common.workspaceMenu")}
            hidden={!menuOpen}
          >
            {WORKSPACE_PAGES.map(({ route: target, label }) => (
              <a
                key={target.name}
                href={pathForRoute(target)}
                aria-current={target.name === route.name ? "page" : undefined}
                onClick={(event) => {
                  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
                    return;
                  }
                  event.preventDefault();
                  setMenuOpen(false);
                  go(target);
                }}
              >
                {t(label)}
              </a>
            ))}
          </nav>
        )}
        {page}
      </div>
    </div>
  );
}

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false },
  },
});

export function App(): JSX.Element {
  return (
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={queryClient}>
        <Shell />
      </QueryClientProvider>
    </I18nextProvider>
  );
}
