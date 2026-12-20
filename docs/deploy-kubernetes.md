# Deploying on Kubernetes (Helm)

For platform engineers installing the gateway on Kubernetes 1.27 or later.
The chart is at `deploy/helm/ai-agent-security-gateway`, and each release is
also published as an OCI chart.

## What the chart installs

| Resource | Purpose |
|---|---|
| Gateway `Deployment` and `Service` | 2 replicas by default. Non-root, read-only root filesystem, all capabilities dropped, seccomp `RuntimeDefault`. Readiness, liveness and startup probes. 40 s termination grace for in-flight calls. |
| Migration `Job` | Helm pre-install and pre-upgrade hook that runs `alembic upgrade head` |
| Egress proxy `Deployment` and `Service` | Squid. Its allowlist is rendered at start-up by the gateway's own parser, from `gateway.upstreamAllowedDestinations`. |
| `NetworkPolicy` × 2 | The gateway may reach only DNS, the egress proxy, PostgreSQL and Vault. The proxy may reach only public addresses on approved ports, never private, link-local or metadata ranges. |
| `PodDisruptionBudget`, optional `HorizontalPodAutoscaler` and `Ingress` | Availability and exposure |

NetworkPolicies need a CNI that enforces them (Calico, Cilium, or most
managed defaults). On a CNI that doesn't, the proxy and the gateway's own
destination checks still apply, but there is no network-level backstop.

## 1. Create the Secret

The chart never stores secrets. Create one yourself, or with External
Secrets or the Vault Secrets Operator:

```bash
kubectl create namespace asg
kubectl -n asg create secret generic asg-secrets \
  --from-literal=DATABASE_URL='postgresql+asyncpg://asg_runtime:<pw>@db.internal:5432/asg' \
  --from-literal=MIGRATION_DATABASE_URL='postgresql+asyncpg://asg_owner:<pw>@db.internal:5432/asg' \
  --from-literal=MCP_CURSOR_SECRET="$(openssl rand -hex 32)"
```

## 2. Write `values.yaml`

```yaml
image:
  digest: sha256:<from the release notes>   # pin the signed image
existingSecret: {name: asg-secrets}
migrations: {databaseUrlKey: MIGRATION_DATABASE_URL}   # schema owner for migrations only
gateway:
  allowedHosts: ["gateway.acme.example"]
  allowedOrigins: ["https://console.acme.example"]
  upstreamAllowedDestinations: ["https://mcp.vendor.example"]
oidc:
  issuer: "https://acme.okta.com/oauth2/default"
  audience: "api://asg"
  jwksUrl: "https://acme.okta.com/oauth2/default/v1/keys"
adminUi:
  clientId: "0oa1example"        # SPA client for the console at /admin (docs/admin-ui.md)
secrets:
  provider: vault
  vault:
    addr: "https://vault.acme.example"
    tokenFile: /vault/secrets/token          # written by the Vault Agent Injector
podAnnotations:
  vault.hashicorp.com/agent-inject: "true"
  vault.hashicorp.com/role: "asg-gateway"
  vault.hashicorp.com/agent-inject-token: "true"
ingress:
  enabled: true
  className: nginx
  host: gateway.acme.example
  tlsSecretName: gateway-tls
networkPolicy:
  ingressNamespaceSelector: {kubernetes.io/metadata.name: ingress-nginx}
  database: {cidr: 10.20.0.0/16}
  vault: {cidr: 10.30.0.0/24}
```

Without the Vault Agent Injector, put a token in a Secret (key `token`) and
set `secrets.vault.tokenSecretName`. Private CAs go in
`secrets.vault.caSecretName` (key `ca.crt`) and `upstreamCaSecretName` (key
`ca-bundle.crt`).

The chart refuses to render if a required value is missing: the Secret name,
the allowed hosts or origins, or the Vault address when Vault is selected.

**No identity provider?** Set `adminLogin: local` instead of the `oidc` and
`adminUi` values. After installing, create the first owner with
`python -m app.cli.local_admin create-owner` in a gateway pod; the install
notes print the exact command.

## 3. Install

```bash
helm install asg oci://ghcr.io/aryan-sujay-tech/charts/ai-agent-security-gateway --version 1.2.1 \
  -n asg -f values.yaml
# or from a checkout: helm install asg deploy/helm/ai-agent-security-gateway -n asg -f values.yaml
kubectl -n asg rollout status deploy/asg-asg
```

## 4. Verify

```bash
kubectl -n asg exec -i deploy/asg-asg -- python - < deploy/egress/verify_egress.py
kubectl -n asg exec deploy/asg-asg -- python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/health/ready').read())"
```

Every line of the egress check must read `PASS`. Readiness should report
`database: available` and, with Vault configured, `secret_provider: available`.

## 5. Upgrade, roll back, verify the image

- **Upgrade:** `helm upgrade asg … --version <new>`. Migrations run first; if
  they fail, the release is not rolled out.
- **Roll back:** `helm rollback asg <revision>`. Schema migrations are not
  reverted automatically; read `docs/migrations.md` before downgrading.
- **Verify a release image signature:**

  ```bash
  cosign verify ghcr.io/aryan-sujay-tech/zevyx@sha256:<digest> \
    --certificate-identity-regexp 'https://github.com/ARYAN-SUJAY-Tech/zevyx/.github/workflows/release.yml@refs/tags/v.*' \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com
  ```

  Releases up to 1.2.0 use the old names: see [SECURITY.md](../SECURITY.md#verifying-a-release).

Then continue with [getting-started.md](getting-started.md) from section 4.
