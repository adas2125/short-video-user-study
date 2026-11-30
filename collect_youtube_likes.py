"""Save YouTube URLs and their current like counts as CSV."""

import csv
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen


# export YOUTUBE_API_KEY="AIzaSyDy6dfmhqFBgXL0Gxl47Sq1vsZWO7pm5Wc"

CATALOG = Path(__file__).resolve().parent / "utils" / "data_with_cloudflare.csv"
OUTPUT = Path(__file__).resolve().with_name("youtube_likes.csv")

if __name__ == "__main__":
    if OUTPUT.exists():
        raise SystemExit(f"Output already exists: {OUTPUT}. Rename it before running again.")

    api_key = os.environ.get("YOUTUBE_API_KEY")
    with CATALOG.open(encoding="utf-8-sig", newline="") as source:
        urls = [row["URL"].strip() for row in csv.DictReader(source)]

    # The catalog's URLs use the youtube.com/shorts/VIDEO_ID format.
    video_ids = [urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] for url in urls]
    unique_ids = list(dict.fromkeys(video_ids))

    likes_by_id = {}

    # in batches of 50
    for start in range(0, len(unique_ids), 50):
        query = urlencode({
            "part": "statistics",
            "id": ",".join(unique_ids[start:start + 50]),
            "fields": "items(id,statistics(likeCount))",
            "key": api_key,
        })
        try:
            with urlopen(f"https://www.googleapis.com/youtube/v3/videos?{query}", timeout=30) as response:
                items = json.load(response).get("items", [])
        except HTTPError as error:
            raise SystemExit(f"YouTube API request failed (HTTP {error.code}).") from None
        except (URLError, TimeoutError):
            raise SystemExit("Could not connect to the YouTube Data API.") from None

        for item in items:
            likes_by_id[item["id"]] = item.get("statistics", {}).get("likeCount")

    with OUTPUT.open("x", encoding="utf-8", newline="") as output_file:
        writer = csv.writer(output_file)
        writer.writerow(["youtube_url", "like_count"])
        for url, video_id in zip(urls, video_ids):
            writer.writerow([url, likes_by_id.get(video_id)])

    print(f"Saved results to {OUTPUT}")
