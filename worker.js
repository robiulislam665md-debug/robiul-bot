export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/setup") {
      if (url.searchParams.get("key") !== env.WEBHOOK_SECRET)
        return new Response("Forbidden", { status: 403 });
      const r = await tg(env, "setWebhook", {
        url: url.origin + "/webhook",
        secret_token: env.WEBHOOK_SECRET,
        allowed_updates: ["message"],
      });
      return new Response(JSON.stringify(r));
    }
    if (url.pathname === "/webhook" && request.method === "POST") {
      if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET)
        return new Response("Forbidden", { status: 403 });
      try {
        await handle(await request.json(), env);
      } catch (e) {
        console.log("error", String(e));
      }
      return new Response("ok");
    }
    return new Response("World of Robiul bot is running");
  },
};

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}
const send = (env, chat_id, text) => tg(env, "sendMessage", { chat_id, text });

async function getJSON(env, key) {
  const v = await env.JOBS.get(key);
  return v ? JSON.parse(v) : null;
}
const putJSON = (env, key, val) => env.JOBS.put(key, JSON.stringify(val));

const HELP =
  "World of Robiul Bot\n\n" +
  "/newvideo – নতুন ভিডিও শুরু\n" +
  "/status – বর্তমান কাজের অবস্থা\n" +
  "/cancel – চলমান কাজ বাতিল\n" +
  "/history – আগের ভিডিওর তালিকা\n" +
  "/help – এই সাহায্য\n\n" +
  "সরাসরি ভিডিওর আইডিয়া লিখে পাঠালেও কাজ শুরু হবে।";

async function handle(update, env) {
  const m = update.message;
  if (!m || !m.text) return;
  if (String(m.from.id) !== String(env.ALLOWED_USER_ID)) return;
  const chat = m.chat.id;
  const text = m.text.trim();
  const cmd = text.startsWith("/") ? text.split(/[\s@]/)[0].toLowerCase() : null;

  const current = await getJSON(env, "current");
  const history = (await getJSON(env, "history")) || [];
  const active = current && (current.status === "queued" || current.status === "running");

  if (cmd === "/start" || cmd === "/help") return send(env, chat, HELP);

  if (cmd === "/newvideo")
    return send(env, chat, "ভিডিওর আইডিয়াটি এক মেসেজে লিখে পাঠান।");

  if (cmd === "/status") {
    if (!current) return send(env, chat, "এখন কোনো কাজ নেই।");
    return send(env, chat, `আইডিয়া: ${current.idea}\nঅবস্থা: ${current.status}\nশুরু: ${current.created}`);
  }

  if (cmd === "/cancel") {
    if (!active) return send(env, chat, "বাতিল করার মতো কোনো কাজ নেই।");
    current.status = "cancelled";
    history.unshift(current);
    await putJSON(env, "history", history.slice(0, 20));
    await env.JOBS.delete("current");
    return send(env, chat, "কাজ বাতিল করা হয়েছে।");
  }

  if (cmd === "/history") {
    if (!history.length) return send(env, chat, "এখনো কোনো ভিডিও নেই।");
    const lines = history.slice(0, 10).map((j, i) => `${i + 1}. [${j.status}] ${j.idea.slice(0, 60)}`);
    return send(env, chat, lines.join("\n"));
  }

  if (cmd) return send(env, chat, "অচেনা কমান্ড। /help দেখুন।");

  if (active)
    return send(env, chat, "একটি কাজ চলছে। /status দেখুন অথবা /cancel দিন।");
  const job = {
    id: Date.now().toString(36),
    idea: text,
    status: "queued",
    created: new Date().toISOString(),
  };
  await putJSON(env, "current", job);
  return send(env, chat, `আইডিয়া সংরক্ষিত হয়েছে (কাজ #${job.id})।\n\nভিডিও তৈরির অংশ পরের ধাপে যোগ হবে, তখন এটি নিজে থেকে এগোবে।`);
}
