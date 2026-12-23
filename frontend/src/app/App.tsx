/** App shell (Phase 8 D3): bootstrap the session, route between the pages,
 * apply language/dir/theme from the persisted preferences. */

import { useEffect, useState, type JSX } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nextProvider, useTranslation } from "react-i18next";
import { me } from "../lib/api/endpoints.js";
import { ApiError } from "../lib/api/client.js";
import { navigate, routeFromPath } from "../lib/router.js";
import { useAuth, usePrefs } from "./stores.js";
import i18n, { setLanguage } from "../i18n/index.js";
import { LockedGate } from "../components/LockedGate.js";
import { LoginPage } from "../features/auth/LoginPage.js";
import { PasswordPage } from "../features/auth/PasswordPage.js";
import { EnrollPage } from "../features/auth/EnrollPage.js";
import { ChatPage } from "../features/chat/ChatPage.js";
import { SettingsPage } from "../features/settings/SettingsPage.js";
import { EgressAuditPage } from "../features/egress/EgressAuditPage.js";

function Shell(): JSX.Element {
  const { t } = useTranslation();
  const prefs = usePrefs((state) => {
    return state.prefs;
  });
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

  let page: JSX.Element;
  if (route.name === "settings") {
    page = authed === null ? <LoginPage /> : <SettingsPage />;
  } else if (route.name === "egress-audit") {
    page = authed === null ? <LoginPage /> : <EgressAuditPage />;
  } else if (route.name === "login") {
    page = <LoginPage />;
  } else if (route.name === "password") {
    page = authed === null ? <LoginPage /> : <PasswordPage />;
  } else if (route.name === "enroll") {
    page = authed === null ? <LoginPage /> : <EnrollPage />;
  } else {
    page = authed === null ? <LoginPage /> : <ChatPage />;
  }

  return (
    <div className="app">
      {locked ? <LockedGate /> : null}
      <nav className="topbar">
        <button
          type="button"
          className="brand"
          onClick={() => {
            navigate({ name: "chat", conversationId: null });
            setRoute({ name: "chat", conversationId: null });
          }}
        >
          {t("common.appName")}
        </button>
        {authed !== null && (
          <>
            <button
              type="button"
              className="icon"
              onClick={() => {
                navigate({ name: "chat", conversationId: null });
                setRoute({ name: "chat", conversationId: null });
              }}
            >
              {t("chat.othersSection")}
            </button>
            <button
              type="button"
              className="icon"
              onClick={() => {
                navigate({ name: "egress-audit" });
                setRoute({ name: "egress-audit" });
              }}
            >
              {t("egress.title")}
            </button>
            <button
              type="button"
              className="icon"
              onClick={() => {
                navigate({ name: "settings" });
                setRoute({ name: "settings" });
              }}
            >
              {t("settings.title")}
            </button>
          </>
        )}
      </nav>
      {page}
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
