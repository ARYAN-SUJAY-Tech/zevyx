# Licensing

Every plan has every feature. Plans differ only in the number of **active
agents**: agent identities that are switched on, counted across your
installation. One identity counts once, however many calls it makes. Prices are in
the [README](../README.md#plans), and the terms are in the [LICENSE](../LICENSE).

## What happens when

| Stage | Active agents | What you need to do |
|---|---|---|
| **Trial**: 30 days from your first active agent | Up to 50 | Nothing |
| **Licensed**: while your license key is valid | Your plan's number | Renew before it ends |
| **Notice**: 14 days after a trial or license ends | The same agents keep running. You can activate another only below 3. | Install a license key |
| **Personal**: after the notice | 3 | Install a license key for business use |

Agents above the limit are **paused**. They see no tools, and their calls are
refused and recorded in the audit trail as `AGENT_PAUSED_BY_LICENSE`. Nothing is
deleted, and they work again as soon as you install a license.

The console shows a notice in the last 7 days of a trial and the last 14 days of
a license.

## Install a license key

1. Email [aryan.sujay.office@gmail.com](mailto:aryan.sujay.office@gmail.com) with
   your company name, plan and number of agents. The console's **License** page
   prepares the email for you.
2. Paste the key you receive on the **License** page and choose **Install
   license**. It works at once, without a restart.

Or on the server, with Docker Compose:

```bash
docker compose exec api python -m app.cli.license install zevyx-...
docker compose exec api python -m app.cli.license show
```

A key covers the whole installation, so the console accepts it only from someone
who owns every organization in it. Otherwise use the command. Use the same key on
your test installations.

## Choose which agents keep running

The agents that have been active longest keep running. To choose others, open
**License** and select **Run this one instead** next to a paused agent.

## Is it safe to receive the key by email?

Yes. A license key is not a password: it gives nobody access to your gateway, your
tools or your data. It holds your company name, plan and end date, and changing any
of them makes it invalid. Don't publish it, because it is issued to you.

## Privacy

The gateway checks the key's signature on your own server. It never contacts us, so
we don't know whether you installed it or how many agents you run.
