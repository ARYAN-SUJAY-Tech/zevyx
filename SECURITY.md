# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately**, through GitHub's private
vulnerability reporting: the repository's **Security** tab, then **Report a
vulnerability**. If you can't use GitHub, email
aryan.sujay.office@gmail.com with "SECURITY" in the subject line. Don't open
a public issue.

Include the affected version, the configuration, and steps to reproduce.
Please don't include real secrets or customer data.

What to expect:
- an acknowledgement within 3 business days;
- an initial assessment within 10 business days;
- a fix or mitigation for confirmed issues, released as a patch version and
  announced in a GitHub security advisory, with credit if you want it.

Please give us a reasonable time to release a fix before any public
disclosure.

## Supported versions

| Version | Security fixes |
|---|---|
| 1.3.x (latest) | ✓ |
| 1.2.x and earlier | ✗ ([upgrade](docs/upgrading.md) to 1.3) |

## Scope

In scope:
- the gateway, its admin console, the Helm chart and the Compose files;
- bypassing authorization, tenant isolation, the audit-before-execution
  guarantee or egress enforcement;
- leaking credentials or secrets.

Out of scope:
- vulnerabilities in your identity provider, Vault or upstream MCP servers;
- findings that need administrator access, or a configuration that
  `APP_ENV=production` refuses.

## Verifying a release

Release images are signed with Sigstore cosign:

```bash
cosign verify ghcr.io/aryan-sujay-tech/zevyx@<digest> \
  --certificate-identity-regexp 'https://github.com/ARYAN-SUJAY-Tech/zevyx/.github/workflows/release.yml@refs/tags/v.*' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Releases up to 1.2.0 were published before the repository was renamed. For
those, use `AI_Agent_Security_Gateway` instead of `zevyx` in the identity, and
`ai_agent_security_gateway` in the image name.
