import time
import os
import json
import requests
import subprocess
import asyncio
from pathlib import Path
import edge_tts

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PIXABAY_KEY = os.environ["PIXABAY_API_KEY"]

OUT = Path("output")
OUT.mkdir(exist_ok=True)

def make_script():
    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        "models/gemini-3.8-flash:generateContent"
        f"?key={GEMINI_KEY}"
    )

    prompt = """
    Write an original Hindi YouTube Short about an interesting,
    verifiable science or history fact.
    Duration 30-40 seconds.
    Return ONLY JSON:
    {
      "title": "short title",
      "query": "English stock video search phrase",
      "script": "Hindi narration"
    }
    Avoid fabricated facts and sensational claims.
    """

    for attempt in range(5):
        try:
            response = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=(20, 180)
            )

            if response.status_code in [429, 500, 502, 503, 504]:
                if attempt < 4:
                    time.sleep(2 ** (attempt + 1))
                    continue

            response.raise_for_status()
            break

        except requests.exceptions.Timeout:
            if attempt == 4:
                raise
            time.sleep(2 ** (attempt + 1))

    text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    text = text.replace("```json", "").replace("```", "").strip()
    return json.loads(text)

def get_video(query):
    url = "https://pixabay.com/api/videos/"
    response = requests.get(
        url,
        params={
            "key": PIXABAY_KEY,
            "q": query,
            "per_page": 10,
            "safesearch": "true"
        },
        timeout=30
    )
    response.raise_for_status()
    hits = response.json().get("hits", [])

    if not hits:
        raise RuntimeError("No Pixabay footage found")

    video = hits[0]["videos"]
    video_url = video.get("medium", video.get("small"))["url"]

    data = requests.get(video_url, timeout=60)
    data.raise_for_status()
    Path("clip.mp4").write_bytes(data.content)

async def make_voice(script):
    communicate = edge_tts.Communicate(
        script,
        "hi-IN-MadhurNeural"
    )
    await communicate.save("voice.mp3")

def render_video():
    subprocess.run([
        "ffmpeg", "-y",
        "-stream_loop", "-1",
        "-i", "clip.mp4",
        "-i", "voice.mp3",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-vf",
        "scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,setsar=1",
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-shortest",
        "-movflags", "+faststart",
        "output/video.mp4"
    ], check=True)

def main():
    data = make_script()
    print("Title:", data["title"])

    get_video(data["query"])
    asyncio.run(make_voice(data["script"]))
    render_video()

    Path("output/title.txt").write_text(
        data["title"], encoding="utf-8"
    )
    print("Video generated successfully!")

if __name__ == "__main__":
    main()
    
