
import os
import json
import re
import time
import random
import requests
import subprocess
import asyncio
import textwrap

from pathlib import Path
import edge_tts

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
PIXABAY_KEY = os.environ["PIXABAY_API_KEY"]

MODEL = "gemini-3.8-flash"

OUT = Path("output")
SEGMENTS = OUT / "segments"

OUT.mkdir(exist_ok=True)
SEGMENTS.mkdir(exist_ok=True)

CLIP_SECONDS = 8

FALLBACK_QUERIES = [
    "dark abandoned house night",
    "foggy forest at night",
    "empty corridor dark",
    "old house mysterious hallway",
    "dark empty street fog",
    "flickering light abandoned room"
]


def make_script():

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{MODEL}:generateContent"
        f"?key={GEMINI_KEY}"
    )

    prompt = """
Create an ORIGINAL Hindi horror story for a YouTube Short.

Rules:
- Language: natural spoken Hindi.
- Duration: approximately 35-45 seconds.
- Genre: supernatural mystery and suspense.
- No graphic violence, gore or disturbing injury details.
- Start with a powerful 2-second hook.
- Build suspense gradually.
- End with an unexpected twist.
- Make the story coherent and original.
- Create exactly 6 scenes.
- Each scene must have one short Hindi narration.
- Each scene must have one English visual search query
  for a relevant cinematic stock video.

Return ONLY valid JSON in this format:

{
  "title": "Hindi story title",
  "scenes": [
    {
      "narration": "Hindi narration",
      "visual_query": "English video search phrase"
    }
  ]
}
"""

    for attempt in range(5):
        try:
            response = requests.post(
                url,
                json={
                    "contents": [
                        {"parts": [{"text": prompt}]}
                    ],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.9
                    }
                },
                timeout=(20, 180)
            )

            if response.status_code in [
                429, 500, 502, 503, 504
            ]:
                if attempt < 4:
                    time.sleep(2 ** (attempt + 1))
                    continue

            response.raise_for_status()
            break

        except (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError
        ):
            if attempt == 4:
                raise

            time.sleep(2 ** (attempt + 1))

    result = response.json()

    try:
        story_text = (
            result["candidates"][0]["content"]["parts"][0]["text"]
        )
    except (KeyError, IndexError):
        raise RuntimeError(
            "Gemini did not return story text. Check API response."
        )

    match = re.search(r"\{.*\}", story_text, re.S)

    if not match:
        raise RuntimeError("Gemini returned invalid JSON.")

    story = json.loads(match.group())

    if len(story.get("scenes", [])) != 6:
        raise RuntimeError("Story must contain exactly 6 scenes.")

    for scene in story["scenes"]:
        if not scene.get("narration") or not scene.get("visual_query"):
            raise RuntimeError("A story scene is incomplete.")

    return story


def download_clip(query, used_ids, index):

    search_queries = [query] + FALLBACK_QUERIES

    for search_query in search_queries:

        response = requests.get(
            "https://pixabay.com/api/videos/",
            params={
                "key": PIXABAY_KEY,
                "q": search_query,
                "per_page": 20,
                "safesearch": "true"
            },
            timeout=40
        )

        response.raise_for_status()

        hits = response.json().get("hits", [])

        random.shuffle(hits)

        for hit in hits:

            video_id = str(hit.get("id", ""))

            if not video_id or video_id in used_ids:
                continue

            videos = hit.get("videos", {})

            video_data = (
                videos.get("medium")
                or videos.get("small")
                or videos.get("tiny")
            )

            if not video_data:
                continue

            video_url = video_data.get("url")

            if not video_url:
                continue

            file_path = OUT / f"source_{index}.mp4"

            video_response = requests.get(
                video_url,
                timeout=90,
                stream=True
            )

            video_response.raise_for_status()

            with open(file_path, "wb") as file:
                for chunk in video_response.iter_content(
                    chunk_size=1024 * 1024
                ):
                    if chunk:
                        file.write(chunk)

            used_ids.add(video_id)

            print("Downloaded video:", index + 1)

            return file_path

    raise RuntimeError(
        "Could not find enough different Pixabay videos. "
        "Try again later."
    )


async def make_voice(script):

    voice = edge_tts.Communicate(
        script,
        "hi-IN-MadhurNeural",
        rate="+3%"
    )

    await voice.save(str(OUT / "voice.mp3"))


def get_audio_duration():

    result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(OUT / "voice.mp3")
        ],
        capture_output=True,
        text=True,
        check=True
    )

    return float(result.stdout.strip())


def prepare_clip(source, index):

    destination = SEGMENTS / f"scene_{index:02d}.mp4"

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-stream_loop", "-1",
            "-i", str(source),
            "-t", str(CLIP_SECONDS),
            "-an",
            "-vf",
            (
                "scale=1080:1920:"
                "force_original_aspect_ratio=increase,"
                "crop=1080:1920,"
                "setsar=1,"
                "fps=30"
            ),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            "-r", "30",
            str(destination)
        ],
        check=True
    )

    return destination


def make_subtitles(scenes, duration):

    total_chars = sum(
        len(scene["narration"]) for scene in scenes
    )

    current_time = 0
    subtitle_number = 1
    entries = []

    for scene in scenes:

        narration = scene["narration"]

        scene_duration = (
            duration * len(narration) / total_chars
        )

        start = current_time
        end = current_time + scene_duration

        lines = textwrap.wrap(
            narration,
            width=25
        )

        subtitle_text = "\n".join(lines)

        def timestamp(seconds):

            milliseconds = int(seconds * 1000)

            hours = milliseconds // 3600000
            milliseconds %= 3600000

            minutes = milliseconds // 60000
            milliseconds %= 60000

            secs = milliseconds // 1000
            milliseconds %= 1000

            return (
                f"{hours:02}:{minutes:02}:"
                f"{secs:02},{milliseconds:03}"
            )

        entries.append(
            f"{subtitle_number}\n"
            f"{timestamp(start)} --> {timestamp(end)}\n"
            f"{subtitle_text}\n"
        )

        current_time = end
        subtitle_number += 1

    (OUT / "subtitles.srt").write_text(
        "\n".join(entries),
        encoding="utf-8"
    )


def render_video():

    concat_file = OUT / "concat.txt"

    segment_files = sorted(
        SEGMENTS.glob("scene_*.mp4")
    )

    with open(concat_file, "w", encoding="utf-8") as file:

        for segment in segment_files:
            file.write(
                f"file '{segment.resolve()}'\n"
            )

    subtitle_filter = (
        "subtitles=output/subtitles.srt:"
        "force_style='FontName=Noto Sans Devanagari,"
        "FontSize=18,"
        "PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H00000000,"
        "BorderStyle=1,"
        "Outline=2,"
        "Shadow=1,"
        "Alignment=2,"
        "MarginV=180'"
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_file),
            "-i", str(OUT / "voice.mp3"),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-vf", subtitle_filter,
            "-shortest",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(OUT / "video.mp4")
        ],
        check=True
    )


def main():

    print("Creating Hindi horror story...")

    story = make_script()

    title = story["title"]
    scenes = story["scenes"]

    script = " ".join(
        scene["narration"] for scene in scenes
    )

    (OUT / "title.txt").write_text(
        title,
        encoding="utf-8"
    )

    (OUT / "script.txt").write_text(
        script,
        encoding="utf-8"
    )

    print("Story created:", title)

    print("Generating Hindi voice...")

    asyncio.run(make_voice(script))

    print("Downloading six different video clips...")

    used_ids = set()
    segments = []

    for index, scene in enumerate(scenes):

        source = download_clip(
            scene["visual_query"],
            used_ids,
            index
        )

        segment = prepare_clip(
            source,
            index
        )

        segments.append(segment)

    print("Creating Hindi subtitles...")

    duration = get_audio_duration()

    make_subtitles(
        scenes,
        duration
    )

    print("Editing final vertical video...")

    render_video()

    print("SUCCESS! Video generated.")

    print("Title:", title)
    print("Video: output/video.mp4")


if __name__ == "__main__":
    main()
    
