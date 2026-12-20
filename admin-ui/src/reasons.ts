// Plain-language text for the gateway's reason codes and review flags. The code
// stays visible next to it: it is what the API, exports and alerts use.

const REASONS: Record<string, string> = {
  // Decisions about a tool call
  AUTHORIZED: "Allowed by a grant",
  NO_MATCHING_ALLOW: "Blocked: this agent has no grant for this tool",
  RESOURCE_SCOPE_MISMATCH: "Blocked: this agent's grant does not cover this item",
  RESOURCE_IDENTITY_REQUIRED: "Blocked: the call did not say which item it is about",
  EXPLICIT_DENY: "Blocked by a deny rule",
  POLICY_DENY: "Blocked by a policy",
  TOOL_QUARANTINED: "Blocked: the tool changed and needs review",
  TOOL_UNKNOWN: "Blocked: no tool has this name",
  TOOL_DISABLED: "Blocked: the tool is disabled",
  TOOL_NOT_ACTIVATED: "Blocked: the tool has no active version",
  TOOL_NOT_AVAILABLE: "Blocked: the tool is not available",
  UPSTREAM_DISABLED: "Blocked: the tool's server is disabled",
  PRINCIPAL_INACTIVE_OR_CREDENTIAL_INVALID: "Blocked: the agent or its credential is no longer active",
  AGENT_PAUSED_BY_LICENSE: "Blocked: this agent is paused because the plan's agent limit is reached",
  // What happened to an allowed call
  DISPATCHED: "Sent to the tool",
  UPSTREAM_COMPLETED: "The tool answered",
  UPSTREAM_TOOL_ERROR: "The tool reported an error",
  UPSTREAM_TIMEOUT: "The tool took too long",
  UPSTREAM_CIRCUIT_OPEN: "Not sent: the tool's server keeps failing",
  INVALID_ARGUMENTS: "Not sent: the arguments do not match the tool",
  GATEWAY_CONCURRENCY_EXHAUSTED: "Not sent: the gateway is at capacity",
  DESTINATION_NOT_ALLOWLISTED: "Not sent: the tool's address is not allowed",
  SECRET_PROVIDER_UNAVAILABLE: "Not sent: the tool's credential could not be read",
  RESULT_WITHHELD_OUTPUT_SCHEMA: "The tool ran, but its answer was withheld as invalid",
  RECONCILED_STALE_DISPATCH: "The result was never recorded: check with the tool's owner",
  // Administration
  UPSTREAM_TOOL_MISSING: "The tool disappeared from its server",
  TOOL_VERSION_ACTIVATED: "The version went live",
  TOOL_VERSION_ROLLBACK: "An earlier version was restored",
  TOO_MANY_FAILED_LOGINS: "Locked after too many wrong passwords",
  // License and limits
  AGENT_LIMIT_REACHED: "Your plan's agent limit is reached. Disable an agent you no longer need, or add a license on the License page",
  LICENSE_KEY_INVALID: "This is not a valid ZEVYX license key. Copy the whole key from the email, starting with zevyx-",
  LICENSE_KEY_EXPIRED: "This license key has already expired. Ask for a new one",
  LICENSE_WOULD_PAUSE_AGENTS: "This license allows fewer agents than are active now, so some would be paused",
  INSTALLATION_OWNER_REQUIRED: "Only someone who owns every organization in this installation can do this",
  INVALID_EXPORT_WINDOW: "Choose a start date within the last 31 days",
  // Review flags
  DEFINITION_DRIFT: "The tool changed after it was approved",
  INSTRUCTION_OVERRIDE: "Tries to override the AI's instructions",
  CREDENTIAL_EXTRACTION: "Asks for credentials",
  EXFILTRATION: "Asks to send data elsewhere",
  EMBEDDED_URL: "Contains a web address",
  HIDDEN_CHARACTERS: "Contains hidden characters",
  LOOKALIKE_NAME: "Name imitates another tool",
  NAME_COLLISION: "Same name as another tool",
  SYSTEM_PROMPT_REFERENCE: "Mentions the system prompt",
  TOOL_CHAINING_DIRECTIVE: "Tells the AI to call other tools",
  ENCODED_PAYLOAD: "Contains encoded text",
};

export function explainReason(code: string): string | null {
  return Object.hasOwn(REASONS, code) ? (REASONS[code] ?? null) : null;
}
