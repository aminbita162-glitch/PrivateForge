/** Route table of the SPA (Phase 8 D3). Locked (423) is an overlay, not a
 * route: any API answer 423 switches the whole app to the locked page. */

export type Route =
  | { name: "login" }
  | { name: "enroll" }
  | { name: "password" }
  | { name: "dashboard" }
  | { name: "chat"; conversationId: string | null }
  | { name: "projects" }
  | { name: "documents" }
  | { name: "files" }
  | { name: "memory" }
  | { name: "settings" }
  | { name: "usage" }
  | { name: "system" }
  | { name: "egress-audit" };

export function routeFromPath(
  pathname: string = typeof window === "undefined" ? "/" : window.location.pathname,
): Route {
  if (pathname === "/login") {
    return { name: "login" };
  }
  if (pathname === "/enroll") {
    return { name: "enroll" };
  }
  if (pathname === "/password") {
    return { name: "password" };
  }
  if (pathname === "/dashboard") {
    return { name: "dashboard" };
  }
  if (pathname === "/files") {
    return { name: "files" };
  }
  if (pathname === "/projects") {
    return { name: "projects" };
  }
  if (pathname === "/documents") {
    return { name: "documents" };
  }
  if (pathname === "/memory") {
    return { name: "memory" };
  }
  if (pathname === "/settings") {
    return { name: "settings" };
  }
  if (pathname === "/usage") {
    return { name: "usage" };
  }
  if (pathname === "/system") {
    return { name: "system" };
  }
  if (pathname === "/egress-audit") {
    return { name: "egress-audit" };
  }
  if (pathname === "/chat" || pathname === "/") {
    return { name: "chat", conversationId: null };
  }
  if (pathname.startsWith("/chat/")) {
    const id = pathname.slice("/chat/".length);
    return { name: "chat", conversationId: id.length === 0 ? null : id };
  }
  return { name: "chat", conversationId: null };
}

export function pathForRoute(route: Route): string {
  switch (route.name) {
    case "login":
      return "/login";
    case "enroll":
      return "/enroll";
    case "password":
      return "/password";
    case "dashboard":
      return "/dashboard";
    case "files":
      return "/files";
    case "projects":
      return "/projects";
    case "documents":
      return "/documents";
    case "memory":
      return "/memory";
    case "settings":
      return "/settings";
    case "usage":
      return "/usage";
    case "system":
      return "/system";
    case "egress-audit":
      return "/egress-audit";
    case "chat":
      return route.conversationId === null ? "/chat" : `/chat/${route.conversationId}`;
  }
}

/** Push a route unless the URL already shows it. */
export function navigate(route: Route): void {
  if (typeof window === "undefined") {
    return;
  }
  const target = pathForRoute(route);
  if (window.location.pathname !== target) {
    window.history.pushState(null, "", target);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }
}