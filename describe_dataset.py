import json
from bisect import bisect_left
from math import ceil
from pathlib import Path
import pandas as pd

TOPIC_COLUMN = "Standardized Topic Category"
PAYOFF_GROUPS = {
    "loops_only": "L",
    "hybrid_loops_to_terminal": "L",
    "terminal_primary": "T",
}
TIERS = ("Low", "Middle", "High")


if __name__ == "__main__":
    catalog = json.loads(Path("stimuli_from_catalog.json").read_text(encoding="utf-8"))["videos"]
    rq2_raw = json.loads(Path("stimuli_from_rq2.json").read_text(encoding="utf-8"))["videos"]
    cloudflare_info = pd.read_csv(Path("utils") / "data_with_cloudflare.csv", encoding="utf-8-sig",)

    cloudflare_info["id"] = cloudflare_info["URL"].str.extract(r"/shorts/([\w-]+)", expand=False)
    likes = pd.read_csv("youtube_likes.csv", usecols=["youtube_url", "like_count"])
    likes["id"] = likes["youtube_url"].str.extract(r"/shorts/([\w-]+)", expand=False)

    rq1 = (
        pd.DataFrame(catalog)
        .merge(cloudflare_info, on="id", how="left", validate="one_to_one")
        .merge(likes[["id", "like_count"]], on="id", how="left", validate="one_to_one")
        .assign(study="RQ1")
    )
    rq2 = pd.DataFrame(rq2_raw).assign(study="RQ2")
    rq1["payoff_group"] = rq1["payoff_label"].map(PAYOFF_GROUPS)

    # Use the same ranked cutoffs as the assignment simulator, keeping ties together.
    ranked_likes = sorted(rq1["like_count"].astype(int))
    cutoffs = tuple(ranked_likes[ceil(len(ranked_likes) * third / 3) - 1] for third in (1, 2))
    low_cutoff, middle_cutoff = cutoffs
    rq1["popularity_tier"] = rq1["like_count"].map(lambda count: TIERS[bisect_left(cutoffs, count)])

    all_videos = pd.concat([rq1, rq2], ignore_index=True)
    study_counts = all_videos["study"].value_counts().reindex(["RQ1", "RQ2"]).rename("Videos")
    print("1. RQ1 and RQ2 video counts")
    print(study_counts.to_frame().to_string())

    topic_by_group = pd.crosstab(
        rq1[TOPIC_COLUMN], rq1["payoff_group"], margins=True, margins_name="Total"
    ).reindex(columns=["L", "T", "Total"])
    print("\n2. RQ1 topics by payoff group")
    print(topic_by_group.rename_axis(index="Topic", columns=None).to_string())

    tier_counts = rq1["popularity_tier"].value_counts().reindex(TIERS, fill_value=0)
    tier_summary = pd.DataFrame({
        "Likes": [
            f"Up to {low_cutoff:,}",
            f"{low_cutoff + 1:,}–{middle_cutoff:,}",
            f"{middle_cutoff + 1:,} and above",
        ],
        "Videos": tier_counts,
    })
    print("\n3. RQ1 popularity tiers")
    print(tier_summary.rename_axis("Tier").to_string())

    topic_by_tier = pd.crosstab(
        rq1[TOPIC_COLUMN], rq1["popularity_tier"], margins=True, margins_name="Total"
    ).reindex(columns=[*TIERS, "Total"], fill_value=0)
    print("\nRQ1 topics by popularity tier")
    print(topic_by_tier.rename_axis(index="Topic", columns=None).to_string())

    payoff_by_tier = pd.crosstab(
        rq1["payoff_label"], rq1["popularity_tier"], margins=True, margins_name="Total"
    ).reindex(index=[*PAYOFF_GROUPS, "Total"], columns=[*TIERS, "Total"], fill_value=0)
    print("\nRQ1 payoff structures by popularity tier")
    print(payoff_by_tier.rename_axis(index="Payoff structure", columns=None).to_string())
