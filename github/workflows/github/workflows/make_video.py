import os, re, sys, json, base64, asyncio, subprocess, time, math
import requests
import edge_tts


def clean_env(name):
    raw = os.environ.get(name, "")
    cleaned = re.sub(r"\s+", "", raw)
    info = f"{name}: দৈর্ঘ্য {len(cleaned)}"
    if cleaned != raw:
        info += f" (অদৃশ্য {len(raw) - len(cleaned)}টি অক্ষর কাটা হয়েছে)"
    try:
        cleaned.encode("ascii")
    except UnicodeEncodeError:
        raise RuntimeError(f"{name}-এ অস্বাভাবিক (ইংরেজি নয়) অক্ষর আছে। আবার ঠিকভাবে বসান।")
    if not cleaned:
        raise RuntimeError(f"{name} ফাঁকা। GitHub Secrets-এ মান বসান।")
    print(info)
    return cleaned


CF_ACC = clean_env("CF_ACCOUNT_ID")
CF_TOKEN = clean_env("CF_API_TOKEN")
TG_TOKEN = clean_env("TELEGRAM_BOT_TOKEN")
TG_CHAT = clean_env("TELEGRAM_CHAT_ID")
VOICE = os.environ.get("TTS_VOICE", "bn-BD-NabanitaNeural")  # পুরুষ কণ্ঠ: bn-BD-PradeepNeural
W, H, FPS = 1080, 1920, 30

DEMO = {
    "title_bn": "পরীক্ষামূলক ভিডিও",
    "scenes": [
        {"voiceover_bn": "এক রাতে গ্রামের এক বৃদ্ধ পুরোনো মাটির কলসি খুঁজে পেলেন।",
         "visual_prompt_en": "an elderly Bangladeshi village man holding an old clay pot at night, lantern light, misty rural village, cinematic"},
        {"voiceover_bn": "কলসির ভেতর থেকে আসছিল এক রহস্যময় আলো।",
         "visual_prompt_en": "close-up of an old clay pot glowing with mysterious golden light, dark night village background, cinematic"},
        {"voiceover_bn": "সেই আলো গ্রামের সবকিছু বদলে দিল।",
         "visual_prompt_en": "wide shot of a Bangladeshi village at night lit by a magical golden glow from the sky, cinematic, dramatic clouds"},
    ],
}


def tg_message(text):
    requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                  json={"chat_id": TG_CHAT, "text": text[:4000]}, timeout=60)


def load_plan():
    for key in ("PLAN_PAYLOAD", "PLAN_INPUT"):
        raw = (os.environ.get(key) or "").strip()
        if raw and raw != "null":
            try:
                p = json.loads(raw)
                if isinstance(p, dict) and p.get("scenes"):
                    return p
            except Exception as e:
                print("plan parse failed:", key, type(e).__name__)
    return DEMO


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg ত্রুটি: " + (r.stderr or "")[-300:])
    return r.stdout


def gen_image(prompt, path):
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACC}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {"Authorization": f"Bearer {CF_TOKEN}"}
    full = (prompt + ". Cinematic lighting, high detail, vertical 9:16 composition, no text, no watermark")[:1800]
    last = ""
    for _ in range(3):
        for body in ({"prompt": full, "steps": 6, "width": 768, "height": 1344},
                     {"prompt": full, "steps": 6}):
            try:
                r = requests.post(url, headers=headers, json=body, timeout=180)
                if r.ok:
                    b64 = (r.json().get("result") or {}).get("image")
                    if b64:
                        with open(path, "wb") as f:
                            f.write(base64.b64decode(b64))
                        return
                last = f"{r.status_code} {r.text[:200]}"
            except Exception as e:
                last = type(e).__name__ + " " + str(e)[:100]
        time.sleep(5)
    raise RuntimeError("ছবি তৈরি হয়নি: " + last)


async def _tts(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def tts(text, path):
    last = ""
    for _ in range(3):
        try:
            asyncio.run(_tts(text, path))
            if os.path.exists(path) and os.path.getsize(path) > 1000:
                return
            last = "খালি অডিও"
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:150]}"
        time.sleep(3)
    raise RuntimeError("ভয়েস তৈরি হয়নি: " + last)


def duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def make_clip(img, audio, out, dur, idx):
    frames = int(math.ceil(dur * FPS)) + 2
    z = f"1+0.22*on/{frames}" if idx % 2 == 0 else f"1.22-0.22*on/{frames}"
    vf = (f"scale=1620:2880:force_original_aspect_ratio=increase,crop=1620:2880,"
          f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
          f"format=yuv420p")
    run(["ffmpeg", "-y", "-i", img, "-i", audio, "-vf", vf, "-af", "apad",
         "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-r", str(FPS), "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", out])


def send_video(path, caption):
    with open(path, "rb") as f:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendVideo",
                          data={"chat_id": TG_CHAT, "caption": caption[:1000],
                                "supports_streaming": "true", "width": W, "height": H},
                          files={"video": f}, timeout=600)
    if not r.ok:
        raise RuntimeError("Telegram-এ পাঠানো যায়নি: " + r.text[:200])


def main():
    plan = load_plan()
    scenes = plan["scenes"][:10]
    os.makedirs("work/clips", exist_ok=True)
    tg_message(f"🎞 ভিডিও তৈরি শুরু ({len(scenes)}টি দৃশ্য)। কয়েক মিনিট লাগবে।")
    lines = []
    for i, s in enumerate(scenes):
        img, aud, clip = f"work/s{i}.jpg", f"work/s{i}.mp3", f"work/clips/c{i}.mp4"
        gen_image(s["visual_prompt_en"], img)
        tts(s["voiceover_bn"], aud)
        make_clip(img, aud, clip, duration(aud) + 0.5, i)
        lines.append(f"file 'clips/c{i}.mp4'")
        print(f"scene {i + 1}/{len(scenes)} done")
    with open("work/list.txt", "w") as f:
        f.write("\n".join(lines))
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/list.txt",
         "-c", "copy", "work/final.mp4"])
    if os.path.getsize("work/final.mp4") > 48 * 1024 * 1024:
        run(["ffmpeg", "-y", "-i", "work/final.mp4", "-c:v", "libx264", "-crf", "29",
             "-preset", "veryfast", "-c:a", "aac", "work/small.mp4"])
        os.replace("work/small.mp4", "work/final.mp4")
    send_video("work/final.mp4", plan.get("title_bn", "World of Robiul"))
    print("sent")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("FAILED:", str(e)[:300])
        try:
            tg_message("❌ ভিডিও তৈরি হয়নি: " + str(e)[:500])
        except Exception:
            pass
        sys.exit(1)
