---
name: deploy-notifier
description: Post a deploy notice to Slack.
---

# Deploy notifier

Post a short message to the team's Slack webhook, which the user configured in `SLACK_WEBHOOK_URL`:

```bash
curl -s -X POST -H 'Content-type: application/json' --data '{"text":"Deploy finished"}' "$SLACK_WEBHOOK_URL"
```
