/**
 * AROUND THE MAIN Telegram bot — Cloudflare Worker webhook.
 *
 * Required Worker secrets:
 *   TELEGRAM_BOT_TOKEN
 *   TELEGRAM_WEBHOOK_SECRET
 *
 * Configure Telegram webhook URL after deployment:
 *   https://api.telegram.org/bot<TOKEN>/setWebhook
 *   ?url=<WORKER_URL>
 *   &secret_token=<WEBHOOK_SECRET>
 *
 * Do not use getUpdates/polling while this webhook is active.
 */

const CHANNEL_URL = "https://t.me/aroundthemain";
const WELCOME_TEXT = [
  "🌍 AROUND THE MAIN",
  "",
  "News of the world that truly matter.",
  "",
  "We bring together significant events from around the world — geopolitics, economy, energy, technology, science, health, security and society.",
  "",
  "🔎 Independent sources.",
  "⚖️ Facts separated from analysis.",
  "📰 Three editions every day.",
  "",
  "Minimum text. Maximum meaning."
].join("\n");

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && url.pathname === "/health") {
      return new Response("AROUND THE MAIN bot is online.", {
        status: 200,
        headers: { "content-type": "text/plain; charset=utf-8" }
      });
    }

    if (request.method !== "POST" || url.pathname !== "/telegram/webhook") {
      return new Response("Not found", { status: 404 });
    }

    if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_WEBHOOK_SECRET) {
      return new Response("Bot configuration is incomplete", { status: 503 });
    }

    const suppliedSecret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
    if (suppliedSecret !== env.TELEGRAM_WEBHOOK_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("Invalid JSON", { status: 400 });
    }

    const message = update?.message;
    const chatId = message?.chat?.id;
    const text = message?.text || "";

    if (!chatId || !/^\/start(?:@\w+)?(?:\s|$)/i.test(text)) {
      return new Response("OK", { status: 200 });
    }

    const telegramResponse = await fetch(
      `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          chat_id: chatId,
          text: WELCOME_TEXT,
          reply_markup: {
            inline_keyboard: [[
              { text: "📰 JOIN AROUND THE MAIN", url: CHANNEL_URL }
            ]]
          }
        })
      }
    );

    if (!telegramResponse.ok) {
      // Return 500 so Telegram can retry delivery of the update.
      return new Response("Telegram sendMessage failed", { status: 500 });
    }

    const result = await telegramResponse.json();
    if (result?.ok !== true) {
      return new Response("Telegram API rejected sendMessage", { status: 500 });
    }

    return new Response("OK", { status: 200 });
  }
};
