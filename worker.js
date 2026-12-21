export default {
  async fetch(request, env, ctx) {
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
      const update = await request.json();
      ctx.waitUntil(handle(update, env).catch((e) => console.log("error", String(e))));
      return new Response("ok");
    }
    return new Response("World of Robiul bot is running");
  },
};

const MODELS = ["gemini-2.5-flash", "gemini-3.5-flash", "gemini-2.5-flash-lite"];

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}
const send = (env, chat_id, text) => tg(env, "sendMessage", { chat_id, text: text.slice(0, 4000) });

async function getJSON(env, key) {
  const v = await env.JOBS.get(key);
  return v ? JSON.parse(v) : null;
}
const putJSON = (env, key, val) => env.JOBS.put(key, JSON.stringify(val));

async function finish(env, job, status) {
  job.status = status;
  const history = (await getJSON(env, "history")) || [];
  history.unshift(job);
  await putJSON(env, "history", history.slice(0, 20));
  await env.JOBS.delete("current");
}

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
  const open = current && (current.status === "queued" || current.status === "running");
  const fresh = open && Date.now() - Date.parse(current.created) < 5 * 60 * 1000;

  if (cmd === "/start" || cmd === "/help") return send(env, chat, HELP);
  if (cmd === "/newvideo") return send(env, chat, "ভিডিওর আইডিয়াটি এক মেসেজে লিখে পাঠান।");

  if (cmd === "/status") {
    if (!current) return send(env, chat, "এখন কোনো কাজ নেই।");
    return send(env, chat, `আইডিয়া: ${current.idea}\nঅবস্থা: ${current.status}\nশুরু: ${current.created}`);
  }

  if (cmd === "/cancel") {
    if (!open) return send(env, chat, "বাতিল করার মতো কোনো কাজ নেই।");
    await finish(env, current, "cancelled");
    return send(env, chat, "কাজ বাতিল করা হয়েছে।");
  }

  if (cmd === "/history") {
    if (!history.length) return send(env, chat, "এখনো কোনো ভিডিও নেই।");
    const lines = history.slice(0, 10).map((j, i) => `${i + 1}. [${j.status}] ${(j.title || j.idea).slice(0, 60)}`);
    return send(env, chat, lines.join("\n"));
  }

  if (cmd) return send(env, chat, "অচেনা কমান্ড। /help দেখুন।");

  if (fresh) return send(env, chat, "একটি কাজ চলছে। /status দেখুন অথবা /cancel দিন।");

  const job = {
    id: Date.now().toString(36),
    idea: text,
    status: "running",
    created: new Date().toISOString(),
  };
  await putJSON(env, "current", job);
  await send(env, chat, "✅ আইডিয়া পেয়েছি। গল্প, Hook ও স্ক্রিপ্ট লিখছি, এক মিনিটের মধ্যে পাঠাচ্ছি...");
  return runJob(env, chat, job);
}

function buildPrompt(idea) {
  return `You are a senior YouTube Shorts story writer for the Bangla channel "World of Robiul".
Turn the idea below into a gripping, cinematic Bangla Shorts plan (vertical 9:16, 30 to 60 seconds in total).
Return ONLY valid JSON in exactly this shape:
{"title_bn":"","concept_bn":"","hook_bn":"","character_sheet_en":"","scenes":[{"n":1,"seconds":5,"voiceover_bn":"","visual_prompt_en":""}],"seo":{"title":"","description":"","tags":[""],"hashtags":[""]}}
Rules:
- All spoken text (hook_bn, voiceover_bn, concept_bn) in natural, simple spoken Bangla.
- hook_bn must grab attention in the first 3 to 5 seconds.
- 6 to 8 scenes; the seconds of all scenes add up to 30 to 60.
- visual_prompt_en: detailed cinematic English image prompt, 9:16, and it must repeat the same character and setting details from character_sheet_en so the look stays consistent.
- character_sheet_en: face, age, clothes and setting of every recurring character.
- No real people, no copyrighted characters. Do not present invented events as real facts.
- seo.title in Bangla with a strong curiosity hook (under 70 characters); description in Bangla (3 to 5 lines); 10 tags; 5 hashtags.
Idea: ${idea}`;
}

async function gemini(env, prompt) {
  let lastErr = "";
  for (const model of MODELS) {
    try {
      const r = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`,
        {
          method: "POST",
          headers: { "content-type": "application/json", "x-goog-api-key": env.GEMINI_API_KEY },
          body: JSON.stringify({
            contents: [{ parts: [{ text: prompt }] }],
            generationConfig: { responseMimeType: "application/json", temperature: 0.9 },
          }),
          signal: AbortSignal.timeout(22000),
        }
      );
      const data = await r.json();
      if (!r.ok) {
        lastErr = `${model}: ${r.status} ${(data.error && data.error.message) || ""}`;
        continue;
      }
      const parts = (data.candidates && data.candidates[0] && data.candidates[0].content.parts) || [];
      const raw = parts.map((p) => p.text || "").join("").replace(/^```json\s*|```\s*$/g, "").trim();
      return JSON.parse(raw);
    } catch (e) {
      lastErr = `${model}: ${String(e)}`;
    }
  }
  throw new Error(lastErr.slice(0, 250) || "Gemini উত্তর দেয়নি");
}

async function runJob(env, chat, job) {
  try {
    const p = await gemini(env, buildPrompt(job.idea));
    if (!Array.isArray(p.scenes) || !p.scenes.length) throw new Error("স্ক্রিপ্ট অসম্পূর্ণ এসেছে");
    const cur = await getJSON(env, "current");
    if (!cur || cur.id !== job.id) return; // এর মধ্যে বাতিল হয়েছে
    await putJSON(env, "job:" + job.id, { job, plan: p });

    const total = p.scenes.reduce((s, x) => s + (Number(x.seconds) || 0), 0);
    await send(env, chat, `🎬 ${p.title_bn}\n\n🔥 Hook:\n${p.hook_bn}\n\n📖 কনসেপ্ট:\n${p.concept_bn}`);

    let sc = `📝 স্ক্রিপ্ট (মোট প্রায় ${total} সেকেন্ড)\n\n👤 চরিত্র ও পরিবেশ:\n${p.character_sheet_en}\n\n`;
    for (const s of p.scenes) {
      sc += `দৃশ্য ${s.n} (${s.seconds} সেকেন্ড)\n🎙 ${s.voiceover_bn}\n🖼 ${s.visual_prompt_en}\n\n`;
    }
    for (let i = 0; i < sc.length; i += 3800) await send(env, chat, sc.slice(i, i + 3800));

    const seo = p.seo || {};
    await send(
      env,
      chat,
      `🔎 SEO\n\nTitle:\n${seo.title}\n\nDescription:\n${seo.description}\n\nTags:\n${(seo.tags || []).join(", ")}\n\nHashtags:\n${(seo.hashtags || []).join(" ")}\n\n(ছবি, ভয়েস ও ভিডিও তৈরির ধাপ পরে যোগ হবে।)`
    );
    job.title = p.title_bn;
    await finish(env, job, "script_ready");
  } catch (e) {
    const cur = await getJSON(env, "current");
    if (cur && cur.id === job.id) await finish(env, cur, "failed");
    await send(env, chat, "❌ স্ক্রিপ্ট তৈরি হয়নি: " + String(e.message || e).slice(0, 250));
  }
}
