export type Role = "founder" | "team_lead" | "member" | "finance";
export type Team = { id: string; name: string };
export type Me = {
  id: string;
  name: string;
  email: string;
  role: Role;
  team: Team | null;
  workspace_name: string;
  timezone: string;
  permissions: string[];
  csrf_token: string;
  two_step: boolean;
  backup_codes_left: number;
};
export type Member = {
  id: string;
  name: string;
  role: Role;
  team: Team | null;
  email: string | null;
  is_active: boolean | null;
};
export type Invite = { id: string; email: string; role: Role; team: Team | null; expires_at: string };
export type AuditEntry = { id: number; actor: string; action: string; target: string; created_at: string };

export const ROLE_NAMES: Record<Role, string> = {
  founder: "Founder",
  team_lead: "Team lead",
  member: "Team member",
  finance: "Finance",
};

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

let csrfToken = "";
export const setCsrfToken = (token: string) => {
  csrfToken = token;
};

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  // A recording is sent as it is; everything else as JSON.
  const file = body instanceof Blob;
  if (body !== undefined) headers["Content-Type"] = file ? body.type : "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;

  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : file ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection and try again.", 0);
  }

  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (response.ok) return data as T;

  const detail = data?.detail;
  if (Array.isArray(detail)) {
    const fields = Object.fromEntries(detail.map((d) => [d.field, d.message]));
    throw new ApiError(detail[0]?.message ?? "Check the form", response.status, fields);
  }
  throw new ApiError(
    typeof detail === "string" ? detail : "Something went wrong. Try again.",
    response.status,
  );
}

export type CardPayload = {
  title?: string;
  team_id?: string | null;
  assignee_id?: string | null;
  priority?: "low" | "medium" | "high";
  due_date: string | null;
  task_id?: string | null;
  status?: TaskStatus | null;
  target_id?: string;
};
export type Action = {
  id: string;
  type: "create_task" | "create_followup" | "update_task" | "undo";
  state: "pending" | "approved" | "rejected";
  payload: CardPayload;
  notes: string[];
  depends_on: string | null;
  about: string;
  can_undo: boolean;
  undone: boolean;
};
export type Listed = {
  id: string;
  title: string;
  team: string;
  assignee: string | null;
  priority: "low" | "medium" | "high";
  status: TaskStatus;
  due_date: string | null;
  overdue: boolean;
};
export type CommandResult = {
  id: string;
  text: string;
  source: string;
  unclear: string[];
  actions: Action[];
  answer: { tasks: Listed[]; more: number } | null;
};
export type TaskStatus = "open" | "in_progress" | "done";
/** Finance is sent only the first block; everyone else gets the rest too. */
export type TaskItem = {
  id: string;
  title: string;
  amount: string | null;
  vendor: string;
  due_date: string | null;
  overdue: boolean;
  status: TaskStatus;
  payment_status: "unpaid" | "paid";
  editable: string[];
  team_id?: string;
  team?: string;
  assignee_id?: string | null;
  assignee?: string | null;
  priority?: "low" | "medium" | "high";
  for_finance?: boolean;
  notes?: string;
  followups?: string[];
  deliveries?: Delivery[];
};
export type Delivery = {
  id: string;
  target: string;
  state: "pending" | "sending" | "done" | "failed" | "unknown";
  error: string;
  url: string;
};
export type Place = { id: string; name: string };
export type Provider = { connected: boolean; account: string; hint: string; teams: Record<string, Place> };
export type Integrations = {
  ready: boolean;
  redirect_uri: string;
  notion: Provider | null;
  slack: Provider | null;
  google: Provider | null;
};
export type Destinations = { teams: Record<string, string[]>; calendar: boolean };
export type Connections = {
  builtin_ready: boolean;
  own_keys_ready: boolean;
  groq: { last4: string; added_at: string } | null;
};
export type AgentToken = {
  id: string;
  name: string;
  owner: string;
  last4: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
};
