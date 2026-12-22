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

VOICES = {
    "female": os.environ.get("VOICE_FEMALE", "bn-BD-NabanitaNeural"),
    "male": os.environ.get("VOICE_MALE", "bn-BD-PradeepNeural"),
    "narrator": os.environ.get("VOICE_NARRATOR", "bn-BD-PradeepNeural"),
}
W, H, FPS = 1080, 1920, 30

DEMO = {
    "title_bn": "পরীক্ষামূলক ভিডিও",
    "scenes": [
        {"speaker": "narrator",
         "voiceover_bn": "এক রাতে গ্রামের এক বৃদ্ধ পুরোনো মাটির কলসি খুঁজে পেলেন।",
         "visual_prompt_en": "an elderly Bangladeshi village man holding an old clay pot at night, lantern light, misty rural village, cinematic"},
        {"speaker": "female",
         "voiceover_bn": "দাদু, এই কলসির ভেতর থেকে আলো আসছে কেন?",
         "visual_prompt_en": "a young Bangladeshi girl in a simple dress looking amazed at a glowing clay pot at night, village courtyard, cinematic"},
        {"speaker": "male",
         "voiceover_bn": "জানি না মা। কিন্তু এই আলো গ্রামের সবকিছু বদলে দেবে।",
         "visual_prompt_en": "elderly Bangladeshi man with worried face looking at the sky glowing with golden light above a village, cinematic, dramatic clouds"},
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


def ensure_font():
    try:
        out = subprocess.run(["fc-list"], capture_output=True, text=True).stdout
        if "Bengali" in out:
            return
        subprocess.run(["sudo", "apt-get", "install", "-y", "fonts-noto-core"],
                       capture_output=True, timeout=240)
        subprocess.run(["fc-cache", "-f"], capture_output=True)
    except Exception as e:
        print("font setup skipped:", type(e).__name__)


def gen_image(prompt, path):
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACC}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {"Authorization": f"Bearer {CF_TOKEN}"}
    full = (prompt + ". Photorealistic, cinematic lighting, high detail, vertical 9:16 composition, no text, no watermark")[:1800]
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


def pick_voice(speaker):
    sp = str(speaker or "narrator").strip().lower()
    if sp.startswith("f") or sp in ("woman", "girl", "নারী", "মেয়ে"):
        return VOICES["female"]
    if sp.startswith("m") or sp in ("man", "boy", "পুরুষ", "ছেলে"):
        return VOICES["male"]
    return VOICES["narrator"]


async def _tts(text, voice, path):
    await edge_tts.Communicate(text, voice, rate="-4%").save(path)


def tts(text, speaker, path):
    voice = pick_voice(speaker)
    last = ""
    for _ in range(3):
        try:
            asyncio.run(_tts(text, voice, path))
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


def ts(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def make_ass(text, dur, path):
    chunks, cur = [], []
    for w in text.split():
        cur.append(w)
        if len(cur) >= 6 or w.endswith(("।", "?", "!")):
            chunks.append(" ".join(cur))
            cur = []
    if cur:
        chunks.append(" ".join(cur))
    total = sum(len(c) for c in chunks) or 1
    t, events = 0.0, []
    for c in chunks:
        d = dur * len(c) / total
        events.append(f"Dialogue: 0,{ts(t)},{ts(t + d)},Default,,0,0,0,,{c}")
        t += d
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
        "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Noto Sans Bengali,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
        "1,0,0,0,100,100,0,0,1,4,1,2,80,80,260,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


def camera(idx, F):
    mode = idx % 5
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if mode == 0:
        return f"z='1+0.20*on/{F}':x='{cx}':y='{cy}'"
    if mode == 1:
        return f"z='1.20-0.20*on/{F}':x='{cx}':y='{cy}'"
    if mode == 2:
        return f"z='1.18':x='(iw-iw/zoom)*on/{F}':y='{cy}'"
    if mode == 3:
        return f"z='1.18':x='(iw-iw/zoom)*(1-on/{F})':y='{cy}'"
    return f"z='1.18':x='{cx}':y='(ih-ih/zoom)*(1-on/{F})'"


def make_clip(img, audio, out, dur, idx, ass):
    F = int(math.ceil(dur * FPS)) + 2
    base = (f"scale=1620:2880:force_original_aspect_ratio=increase,crop=1620:2880,"
            f"zoompan={camera(idx, F)}:d={F}:s={W}x{H}:fps={FPS},"
            f"eq=contrast=1.08:saturation=1.12:brightness=-0.02,vignette=PI/5,noise=alls=5:allf=t")
    tail = f",fade=t=in:st=0:d=0.25,fade=t=out:st={max(dur - 0.25, 0):.2f}:d=0.25,format=yuv420p"
    enc = ["-af", "apad", "-t", f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "23", "-r", str(FPS), "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", out]
    try:
        run(["ffmpeg", "-y", "-i", img, "-i", audio, "-vf", base + f",subtitles={ass}" + tail] + enc)
    except RuntimeError as e:
        print("সাবটাইটেল ছাড়া চেষ্টা করছি:", str(e)[:150])
        run(["ffmpeg", "-y", "-i", img, "-i", audio, "-vf", base + tail] + enc)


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
    ensure_font()
    tg_message(f"🎞 ভিডিও তৈরি শুরু ({len(scenes)}টি দৃশ্য)। কয়েক মিনিট লাগবে।")
    lines = []
    for i, s in enumerate(scenes):
        img, aud, clip, ass = f"work/s{i}.jpg", f"work/s{i}.mp3", f"work/clips/c{i}.mp4", f"work/s{i}.ass"
        gen_image(s["visual_prompt_en"], img)
        tts(s["voiceover_bn"], s.get("speaker"), aud)
        dur = duration(aud) + 0.5
        make_ass(s["voiceover_bn"], dur - 0.3, ass)
        make_clip(img, aud, clip, dur, i, ass)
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
