# ADR 0017: Offline license keys and agent limits

- Status: Accepted
- Date: 20 December 2026
- Release: 1.3.0

## Context

Plans are sold by the number of active agents, but nothing in the product knew
about plans. Payment relied on honesty, and "personal use" had no limit. The
product also promises that it sends nothing to us, so a license server is not an
option.

## Decision

- **Signed keys, checked locally.** A key is an Ed25519-signed token with the
  customer, plan, agent limit and end date. The gateway holds only the public key.
  The private key stays with the vendor, outside the repository. The stored key is
  verified on every use, so editing the database doesn't change a plan.
- **We limit agents and don't guess the purpose.** Software can't tell production
  from a test, or a business from a hobby. The limit is the same for everyone
  without a key: 3.
- **Trial, then notice, then pause.** 30 days with 50 agents (an upgrade that
  already has more keeps them), 14 days' notice, then
  agents above the limit are refused. This replaces the earlier plan to warn and
  never stop agents, because a warning alone would be ignored.
- **Pausing is a denial inside authorization.** It is audited before anything runs,
  like any other refusal, and it can only block a call, never allow one. If the
  license state can't be read, the call fails closed.
- **Nothing else is limited.** Signing in, revoking, disabling, rotating
  credentials, quarantine, audit and export always work, so an ended license never
  stops an administrator from making the installation safer.
- **Tenants stay separate.** The limit covers the installation, so only an owner of
  every active organization may install a key or choose which agents run. Others
  see only their own organization's agents.

## Consequences

- Someone can edit the source and remove the check. The license forbids it, and
  they take on maintaining a security product alone. We keep the source readable,
  because buyers want to inspect it.
- A key can't be revoked before its end date. Short periods limit the effect of a
  refund or a leaked key.
- A customer could use one key on several installations, or run several small ones.
  If that becomes common, bind keys to an installation ID.
- Losing the private key means no new licenses until a release ships a new public
  key. Leaking it lets anyone create licenses.
- Each call reads one more row, and counts agents when the plan has a limit.
