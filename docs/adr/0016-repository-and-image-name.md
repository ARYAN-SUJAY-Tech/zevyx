# ADR 0016: The repository and image are called zevyx

- Status: Accepted
- Date: 20 December 2026
- Release: 1.2.1
- Supersedes: the repository and image names in ADR 0014

## Context

ADR 0014 kept the old repository and image names so that upgrades needed no
changes. The release workflow names the image after the repository, so the two
have to change together. The project has no known installations yet, so the
change costs least now.

## Decision

- The repository becomes `ARYAN-SUJAY-Tech/zevyx` and the image
  `ghcr.io/aryan-sujay-tech/zevyx`, from release 1.2.1.
- The Helm chart name, settings, `asg_` metrics and credential prefixes, and
  `io.asg/` metadata stay. They are part of customers' configuration.
- The website stays on GitHub Pages, at `/zevyx/`.

## Consequences

- GitHub redirects old repository links, but not the old website address.
- Images up to 1.2.0 stay under the old name, signed with the old repository
  identity. `SECURITY.md` covers both.
- Never create a repository with the old name: it would end the redirects.
