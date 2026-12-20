# Upgrading

You choose when to upgrade. An installation stays on its version until you
change it, and earlier releases remain available.

## Find out about new releases

- The console shows the version you run at the bottom of the menu, with a link
  to the latest release. The gateway never checks for updates by itself.
- For an email about each release, open the
  [repository](https://github.com/ARYAN-SUJAY-Tech/zevyx) and choose
  **Watch > Custom > Releases**.

Read the release's "Upgrading" notes before you start. Only the latest minor
version gets security fixes: see [SECURITY.md](../SECURITY.md#supported-versions).

## Docker Compose

This is for an installation that runs a published image, which is what
`setup.sh` sets up. Run the commands in the folder that holds your `.env`. The
gateway is unavailable for a short time while it restarts.

1. **Back up the database and `.env`.** Both contain sensitive data: keep the
   copies private, and store them on another machine.

   ```bash
   umask 077
   docker compose exec -T postgres pg_dump -U asg -d asg -Fc > zevyx-backup.dump
   cp .env zevyx-backup.env
   ```

2. **Get the new release's files**, with the version you want:

   ```bash
   git fetch --tags && git checkout v1.2.2
   ```

3. **Set the same version** at the end of `ASG_IMAGE` in `.env`:

   ```
   ASG_IMAGE=ghcr.io/aryan-sujay-tech/zevyx:1.2.2
   ```

4. **Start it.** Database changes are applied before the gateway starts.

   ```bash
   docker compose pull && docker compose up -d --no-build
   ```

5. **Check it.** The answer should contain `"status":"ready"`, and the console
   should show the new version.

   ```bash
   curl http://127.0.0.1:8000/health/ready
   ```

Agents, tools, grants, settings and the audit trail are kept. Never run
`docker compose down -v`: `-v` deletes the database.

If you build from source instead, replace steps 3 and 4 with
`docker compose up -d --build`.

## Go back to the previous version

If the release notes say there were no database changes, repeat steps 2 to 4
with the previous version.

Otherwise restore your backup too. **This discards everything recorded since
the backup**, including audit events.

```bash
docker compose stop api
docker compose exec -T postgres dropdb -U asg --force asg
docker compose exec -T postgres createdb -U asg asg
docker compose exec -T postgres pg_restore -U asg -d asg --exit-on-error < zevyx-backup.dump
```

Then repeat steps 2 to 4 with the previous version.

## Kubernetes

Back up your PostgreSQL database, then follow
[Deploying with Helm, section 5](deploy-kubernetes.md#5-upgrade-roll-back-verify-the-image).
