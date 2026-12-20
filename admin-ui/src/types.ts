// Shapes returned by the control-plane API (docs/control-plane.md).

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface Upstream {
  id: string;
  name: string;
  transport: string;
  endpoint_url: string | null;
  status: string;
  revision: number;
  credential_configured: boolean;
  created_at: string;
}

export interface Credential {
  id: string;
  kind: string;
  secret_ref: string;
  header_name: string | null;
  oauth_token_url: string | null;
  oauth_client_id: string | null;
  destination: string;
  status: string;
  created_at: string;
}

export interface Proposal {
  id: string;
  upstream_server_id: string;
  upstream_name: string;
  definition_digest: string;
  status: string;
  flags: string[];
  previous_proposal_id: string | null;
  first_seen_at: string;
  last_seen_at: string;
  decision_reason: string | null;
}

export interface DiffEntry {
  op: "added" | "removed" | "changed";
  path: string;
  before?: unknown;
  after?: unknown;
}

export interface ProposalDetail extends Proposal {
  definition: {
    name: string;
    description: string;
    inputSchema: unknown;
    outputSchema: unknown;
    annotations: unknown;
  };
  diff_against: string | null;
  diff: DiffEntry[] | null;
}

export interface Tool {
  id: string;
  upstream_server_id: string;
  public_name: string;
  upstream_name: string;
  status: string;
  risk_class: string;
  timeout_ms: number;
  active_version_id: string | null;
  revision: number;
}

export interface Version {
  id: string;
  version_number: number;
  state: string;
  state_reason: string | null;
  definition_digest: string | null;
  proposal_id: string | null;
  description: string | null;
  input_schema: unknown;
  output_schema: unknown;
  annotations: unknown;
  configuration: { authorization?: Record<string, string> };
  created_by_admin_membership_id: string | null;
  approved_by_admin_membership_id: string | null;
  created_at: string;
  diff_against_active?: DiffEntry[] | null;
  access?: { permission_code: string; resource_type: string } | null;
}

export interface Agent {
  id: string;
  name: string;
  description: string | null;
  framework: string | null;
  status: string;
  created_at: string;
}

export interface AgentCredential {
  id: string;
  credential_type: string;
  status: string;
  created_at: string;
  expires_at: string | null;
  revokes_at: string | null;
  last_used_at: string | null;
}

export interface IssuedCredential {
  credential_id: string;
  client_secret: string;
  expires_at: string | null;
  warning: string;
}

export interface Grant {
  id: string;
  effect: string;
  resource_type: string;
  resource_scope: { mode: string; resource_ids?: string[]; namespace?: string };
  created_at: string;
  expires_at: string | null;
}

export interface AuditEvent {
  id: string;
  occurred_at: string;
  event_type: string;
  outcome: string;
  reason_code: string | null;
  actor_type: string;
  actor_id: string | null;
  agent_id: string | null;
  tool_id: string | null;
  tool_version_id: string | null;
  correlation_id: string;
  resource_type: string | null;
  metadata: Record<string, unknown>;
}

export interface MembershipRow {
  id: string;
  role: string;
  status: string;
  subject: string;
  email: string | null;
  display_name: string | null;
}

export interface DryRun {
  allowed: boolean;
  would_dispatch: boolean;
  reason_code: string | null;
  operation: string | null;
  permission_code: string | null;
  resource_type: string | null;
  resource_id: string | null;
  arguments_valid: boolean;
  argument_error: string | null;
  version_state: string;
  tool_status: string;
  upstream_status: string | null;
  agent_status: string;
}

export interface Counts {
  allowed: number;
  blocked: number;
  review: number;
}

export interface SummaryBucket extends Counts {
  start: string;
}

export interface RankedCounts extends Counts {
  id: string | null;
  name: string | null;
}

export interface Summary {
  since: string;
  until: string;
  bucket: "hour" | "day";
  totals: Counts;
  series: SummaryBucket[];
  agent_count: number;
  agents: RankedCounts[];
  tool_count: number;
  tools: RankedCounts[];
  reasons: { code: string | null; count: number }[];
  executions: Record<string, number>;
  changes: Record<string, number>;
}

export interface License {
  mode: "trial" | "licensed" | "notice" | "personal";
  customer: string | null;
  plan: string | null;
  license_id: string | null;
  /** Agents that keep running; null means no limit. */
  agent_limit: number | null;
  activation_limit: number | null;
  personal_limit: number;
  ends_at: string | null;
  pauses_at: string | null;
  active_agents: number;
  /** Only for someone who owns every organization. */
  installation_active_agents: number | null;
  paused_agents: { id: string; name: string }[];
  can_manage: boolean;
}
