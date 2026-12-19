# Cloudflare deployment — AROUND THE MAIN Telegram bot

This Worker replaces the always-running Python long-polling process with a webhook. It is independent of the newspaper production workflow.

## 1. Create the Worker

1. Open https://dash.cloudflare.com/ and choose **Workers & Pages**.
2. Select **Create application** → **Create Worker**.
3. Name it `around-the-main-bot` and deploy the starter Worker.
4. Open **Edit code** and replace the starter code with the complete contents of `cloudflare/telegram-bot-worker.js`.
5. Deploy.

The webhook endpoint is:
`https://YOUR-WORKER-NAME.YOUR-SUBDOMAIN.workers.dev/telegram/webhook`

The health check is:
`https://YOUR-WORKER-NAME.YOUR-SUBDOMAIN.workers.dev/health`

## 2. Add secrets

In Worker → **Settings** → **Variables and Secrets**, add these as **Secrets**:

- `TELEGRAM_BOT_TOKEN`: the token issued by @BotFather for @aroundthemainBot.
- `TELEGRAM_WEBHOOK_SECRET`: a newly generated random value containing only letters, numbers, underscores or hyphens (at least 32 characters).

Never commit either value to GitHub or send it in chat.

## 3. Register the webhook

Run this locally in PowerShell after replacing the placeholders. The token and secret are entered locally and are not shared with GitHub.

```powershell
$token = Read-Host "Paste Telegram bot token"
$secret = Read-Host "Paste the exact TELEGRAM_WEBHOOK_SECRET configured in Cloudflare"
$workerUrl = Read-Host "Paste the Worker URL ending in /telegram/webhook"

$body = @{
  url = $workerUrl
  secret_token = $secret
  allowed_updates = @("message")
} | ConvertTo-Json

Invoke-RestMethod -Method Post `
  -Uri "https://api.telegram.org/bot$token/setWebhook" `
  -ContentType "application/json" `
  -Body $body

Remove-Variable token, secret, body
```

Telegram should return `ok: true`. Do not enable polling/getUpdates while the webhook is active.

## 4. Verify

1. Open the Worker health URL. It should display `AROUND THE MAIN bot is online.`
2. Send `/start` to @aroundthemainBot.
3. The bot should reply with the AROUND THE MAIN introduction and the channel button.

To inspect webhook status, run locally:

```powershell
$token = Read-Host "Paste Telegram bot token"
Invoke-RestMethod -Uri "https://api.telegram.org/bot$token/getWebhookInfo"
Remove-Variable token
```

## Notes

- The Worker handles `/start` and `/start@aroundthemainBot`.
- Telegram retries webhook updates when sending the welcome message fails with a server error.
- The old Python long-polling process must not run at the same time as the webhook.
- Cloudflare's free plan has usage limits; check current plan limits before relying on it for high traffic.
- The bot token is not needed in source code and must remain a Cloudflare Secret.