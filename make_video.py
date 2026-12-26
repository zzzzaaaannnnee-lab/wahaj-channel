"""Daily run: idea + script (Gemini) -> images (Cloudflare FLUX) -> voice (Gemini TTS) -> render -> Make upload."""
import base64, json, os, subprocess, urllib.request, wave
import xml.etree.ElementTree as ET
from pathlib import Path
from render import render

GEMINI = "https://generativelanguage.googleapis.com/v1beta"
KEY = os.environ["GEMINI_API_KEY"]
OUT = Path("out"); OUT.mkdir(exist_ok=True)
STYLE = "cinematic 3D animation, gritty industrial arena, dramatic rim light, vertical composition, no text"
CAST = ("Kael: thin 19-year-old mechanic, messy black hair, oil-stained grey jacket with one orange sleeve. "
        "Mech: small hunched rusted salvage mech, mismatched plates, one dim blue eye, exposed cables.")

def call(url, body=None, headers={}):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=180) as r: return json.load(r)

def gemini(model, body):
    return call(f"{GEMINI}/{model}:generateContent", body, {"x-goog-api-key": KEY})

def feed_stats(cid):
    """Public channel feed: views and likes per video, no API key needed."""
    ns = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/"}
    try:
        with urllib.request.urlopen(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", timeout=30) as r:
            root = ET.fromstring(r.read())
    except Exception as e:
        print("stats unavailable:", e); return "no stats"
    rows = []
    for v in root.findall("a:entry", ns):
        st, rating = v.find(".//m:statistics", ns), v.find(".//m:starRating", ns)
        rows.append({"title": v.findtext("a:title", "", ns),
                     "views": st.get("views") if st is not None else None,
                     "likes": rating.get("count") if rating is not None else None})
    return json.dumps(rows)

def channel_stats():
    key, cid = os.environ.get("YT_API_KEY"), os.environ.get("YT_CHANNEL_ID")
    cid = cid or "UCZX0xLZ06KfQrL8aqZ3aXOA"
    if not key: return feed_stats(cid)
    base = "https://www.googleapis.com/youtube/v3"
    ch = call(f"{base}/channels?part=statistics,contentDetails&id={cid}&key={key}")["items"][0]
    if ch["statistics"].get("videoCount") == "0": return json.dumps(ch["statistics"])
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = call(f"{base}/playlistItems?part=contentDetails&maxResults=20&playlistId={pl}&key={key}")["items"]
    ids = ",".join(i["contentDetails"]["videoId"] for i in items)
    vids = call(f"{base}/videos?part=snippet,statistics&id={ids}&key={key}")["items"] if ids else []
    return json.dumps({"channel": ch["statistics"],
                       "videos": [{"title": v["snippet"]["title"], **v["statistics"]} for v in vids]})

def write_episode(history, stats):
    prompt = f"""You run the YouTube Shorts series "Scrap Heir" (English, suspenseful, 35 episodes).
Characters (never change their looks): {CAST}
Previous episodes: {json.dumps(history[-10:])}
Channel performance: {stats}
Brainstorm 5 ideas for the next episode, pick the strongest using the performance data, and write it.
Return JSON: {{"ideas": [5 short strings, in Arabic], "title": str (<=90 chars), "description": str, "summary": str,
"shots": [exactly 7 of {{"image": str, "line": str}}]}}. Lines total 110-140 words. Each image prompt is self-contained."""
    res = gemini(os.environ.get("GEMINI_MODEL", "models/gemini-flash-latest"),
                 {"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json"}})
    return json.loads(res["candidates"][0]["content"]["parts"][0]["text"])

def draw(prompt, path):
    url = (f"https://api.cloudflare.com/client/v4/accounts/{os.environ['CF_ACCOUNT_ID']}"
           "/ai/run/@cf/black-forest-labs/flux-1-schnell")
    res = call(url, {"prompt": f"{prompt}. {CAST} {STYLE}"[:2048], "steps": 4, "seed": 4242},
               {"Authorization": f"Bearer {os.environ['CF_API_TOKEN']}"})
    path.write_bytes(base64.b64decode(res["result"]["image"]))

def speak(text, path):
    models = call(f"{GEMINI}/models?pageSize=200", headers={"x-goog-api-key": KEY})["models"]
    tts = os.environ.get("GEMINI_TTS_MODEL") or sorted(
        m["name"] for m in models if "tts" in m["name"] and "flash" in m["name"])[-1]
    part = gemini(tts, {"contents": [{"parts": [{"text": "Narrate like a tense movie trailer: " + text}]}],
                        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}}}
                  )["candidates"][0]["content"]["parts"][0]["inlineData"]
    data = base64.b64decode(part["data"])
    if data[:4] == b"RIFF": return path.write_bytes(data)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(data)

def main():
    log = Path("history.json")
    history = json.loads(log.read_text()) if log.exists() else []
    ep = write_episode(history, channel_stats())
    lines = [s["line"] for s in ep["shots"]]
    (OUT / "episode.json").write_text(json.dumps(ep, ensure_ascii=False, indent=1))
    Path("ideas.md").write_text("# أفكار اليوم\n\n" + "".join(f"- {i}\n" for i in ep.get("ideas", [])))
    images = []
    for i, shot in enumerate(ep["shots"]):
        images.append(OUT / f"shot{i}.jpg"); draw(shot["image"], images[-1])
    speak(" ".join(lines), OUT / "voice.wav")
    size = render(images, lines, OUT / "voice.wav", OUT / "video.mp4")
    print("rendered", size, "bytes:", ep["title"])
    title = ep["title"].replace("<", "").replace(">", "")[:100]
    desc = ep["description"].replace("<", "").replace(">", "") + "\n\n#ScrapHeir #Shorts (AI-generated)"
    if os.environ.get("DRY_RUN", "true") == "true":
        print("DRY RUN: not uploaded"); return
    reply = subprocess.run(["curl", "-sS", "--fail-with-body", "-F", f"video=@{OUT/'video.mp4'};type=video/mp4",
                            "--form-string", f"title={title}", "--form-string", f"description={desc}",
                            os.environ["MAKE_WEBHOOK_URL"]], check=True, capture_output=True, text=True).stdout
    print("Make:", reply)
    history.append({"episode": len(history) + 1, "title": title, "summary": ep["summary"]})
    log.write_text(json.dumps(history, indent=1))

if __name__ == "__main__": main()
