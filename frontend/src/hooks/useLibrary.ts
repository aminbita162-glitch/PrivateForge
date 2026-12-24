/** Documents and projects; the documents are asked again while the worker reads one. */

import { useQuery } from "@tanstack/react-query";
import * as api from "../lib/api/endpoints.js";
import type { DocumentItem, ProjectItem } from "../lib/api/schema.js";
import { DOCUMENTS, waiting } from "../features/library/DocumentTable.js";

const REFRESH_MS = 2500;
export const PROJECTS = ["projects"] as const;

export function useProjects(): ProjectItem[] {
  return useQuery({ queryKey: PROJECTS, queryFn: api.projects }).data?.projects ?? [];
}

export function useDocuments(): DocumentItem[] {
  const query = useQuery({
    queryKey: DOCUMENTS,
    queryFn: api.documents,
    refetchInterval: (current) => {
      return waiting(current.state.data?.documents ?? []) ? REFRESH_MS : false;
    },
  });
  return query.data?.documents ?? [];
}
