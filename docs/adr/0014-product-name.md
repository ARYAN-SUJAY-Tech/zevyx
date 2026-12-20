# ADR 0014: The product is called ZEVYX

- Status: Accepted; the repository and image names are superseded by [ADR 0016](0016-repository-and-image-name.md)
- Date: 19 December 2026
- Release: 1.2.0

## Context

"AI Agent Security Gateway" describes a category. It can't be searched for,
and any competitor can use the same words.

## Decision

- People see **ZEVYX**: website, README, console, reports, license, API title
  and MCP server name. Where a reader may not know it, the text adds what it
  is: "a security gateway for AI agents".
- Machines keep the old identifiers: the GitHub repository, the
  `ai_agent_security_gateway` image, the Helm chart, `asg_` metrics and
  credential prefixes, `io.asg/` metadata and all settings.

## Consequences

- Upgrading needs no changes, and signed images stay at the same address.
- "ASG" remains in identifiers and older design documents.
- Renaming the repository or image later is a separate, breaking decision.
