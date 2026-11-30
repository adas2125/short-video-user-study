import argparse
import csv
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import combinations
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean
from urllib.parse import urlsplit


PROJECT = Path(__file__).resolve().parent
TERMINAL = "terminal_primary"
STRUCTURES = (TERMINAL, "loops_only", "hybrid_loops_to_terminal")
PAYOFF_GROUP = {TERMINAL: "T", "loops_only": "L", "hybrid_loops_to_terminal": "L"}
CLIPS_PER_GROUP = 6
RQ1_SIZE = 2 * CLIPS_PER_GROUP
MODES = ("free_swipe", "fixed_probe")
PAIRS = ("L_L", "T_L", "L_T", "T_T")
PROBE_STAGES = ("earlier", "later", "single", "missing")
TIERS = ("Low", "Middle", "High")
STRATIFIED_METRICS = (
    [(f"{m}_{s}", f"{m}: {s}") for m in MODES for s in STRUCTURES]
    + [(f"probe_{s}", f"Probe: {s}") for s in PROBE_STAGES]
    + [(f"eligible_{p}", f"Eligible: {p.replace('_', ' -> ')}") for p in PAIRS]
    + [
        ("eligible_total", "Eligible: all transitions"),
        ("rq1_clips_not_shown", "Clips never assigned"),
        ("rq1_clips_with_no_free_swipe", "Clips with no free-swipe assignments"),
        ("clips_with_both_timings", "Clips assigned both probe timings"),
        ("clips_with_two_per_timing", "Clips assigned at least twice per timing"),
    ]
)


# Feeds with the same gaps between RQ1 clips have the same best orders.
def best_payoff_orders(adjacent):
    """Find six-L, six-T orders with the most even transition counts."""
    best, best_score = [], float("inf")
    for loop_positions in combinations(range(RQ1_SIZE), CLIPS_PER_GROUP):
        order = tuple("L" if i in loop_positions else "T" for i in range(RQ1_SIZE))
        pairs = Counter((order[i], order[i + 1]) for i in adjacent)
        # Squaring the counts penalizes orders that overrepresent one transition.
        score = sum(count ** 2 for count in pairs.values())
        if score < best_score:
            best, best_score = [order], score
        elif score == best_score:
            best.append(order)
    return best


def probe_options(video):
    """Find the eligible fixed-probe checkpoints for one RQ1 clip."""
    ranges = sorted(
        (s for s in video["probe_candidates"] if s["start_s"] < s["end_s"]),
        key=lambda s: s["start_s"],
    )
    if video["payoff_label"] == TERMINAL:
        # Probe inside early development or near the end of the last buildup span.
        dev = [s for s in ranges if s["category"] == "development"]
        late = [s for s in ranges if s["category"] == "buildup"] or dev
        probes = []
        if dev:
            probes.append((dev[0]["start_s"] + (dev[0]["end_s"] - dev[0]["start_s"]) / 6, "earlier"))
        if late:
            probes.append((late[-1]["end_s"] - (late[-1]["end_s"] - late[-1]["start_s"]) / 6, "later"))
        return probes

    # A new loop is eligible once the preceding loop has ended.
    loops = [s for s in ranges if s["category"] == "loop"]
    starts = [b["start_s"] for a, b in zip(loops, loops[1:]) if a["end_s"] <= b["start_s"]]
    if len(starts) == 1:
        return [(starts[0], "single")]
    if starts:
        return [(starts[0], "earlier"), (starts[-1], "later")]

    # Merge touching or overlapping blocks so gaps do not count toward probe timing.
    blocks = []
    for s in ranges:
        if s["category"] == "loop_block":
            if blocks and s["start_s"] <= blocks[-1][1]:
                blocks[-1] = (blocks[-1][0], max(blocks[-1][1], s["end_s"]))
            else:
                blocks.append((s["start_s"], s["end_s"]))

    duration = sum(end - start for start, end in blocks)
    probes = []
    # Measure one-third and two-thirds of the annotated block time, skipping gaps.
    for stage, fraction in (("earlier", 1 / 3), ("later", 2 / 3)):
        offset = duration * fraction
        for start, end in blocks:
            if offset < end - start:
                probes.append((start + offset, stage))
                break
            offset -= end - start
        else:
            probes.append(None)
    return probes

def load_data():
    """Load RQ1 catalog with derived metadata, RQ2 pairs, and popularity cutoffs."""
    
    print(f"[INFO] Loading RQ1 catalog from {PROJECT / 'stimuli_from_catalog.json'} and RQ2 pairs from {PROJECT / 'stimuli_from_rq2.json'}") 
    catalog = json.loads((PROJECT / "stimuli_from_catalog.json").read_text(encoding="utf-8"))["videos"]
    rq2_raw = json.loads((PROJECT / "stimuli_from_rq2.json").read_text(encoding="utf-8"))["videos"]

    # The catalog pairs each RQ2 title's Early_Payoff and Late_Payoff files.
    versions = defaultdict(dict)
    for video in rq2_raw:
        title, timing, _ = video["id"].rsplit("_", 2)   # e.g. "Some_Title_Early_..." -> ("Some_Title", "Early", ...)
        versions[title][timing] = video
    rq2_pairs = [(p["Early"], p["Late"]) for p in versions.values()] # Early and Late payoff versions (6 RQ2 videos, each w/ 2 timing variants)

    catalog_ids = {v["id"] for v in catalog}
    likes_by_id = {}

    # matching YouTube video IDs to catalog IDs to retrieve like counts
    with (PROJECT / "youtube_likes.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            vid = urlsplit(row["youtube_url"].strip()).path.rstrip("/").rsplit("/", 1)[-1]
            if vid in catalog_ids and row["like_count"].strip():
                likes_by_id[vid] = int(row["like_count"].strip())

    # Cutoffs use catalog ranks. Every RQ1 clip needs a saved count.
    ranked = sorted(likes_by_id[v["id"]] for v in catalog)

    # splitting into three popularity tiers using one-third and two-thirds rank cutoffs
    cutoffs = tuple(ranked[ceil(len(ranked) * third / 3) - 1] for third in (1, 2))

    # Attach derived metadata directly to each clip to avoid parallel lookup dicts.
    for v in catalog:
        v["tier"] = TIERS[bisect_left(cutoffs, likes_by_id[v["id"]])]   # either, Low, Medium, or High (likes)
        v["group"] = PAYOFF_GROUP[v["payoff_label"]]    # either T or L
        v["probes"] = probe_options(v)  # available probe options for this clip, e.g. [(11, 'earlier'), (22, 'later')]
        v["two_timings"] = len({p[0] for p in v["probes"] if p is not None}) == 2   # true if the clip has probe options at two distinct timings

    return catalog, rq2_pairs, cutoffs

def make_session(pools, rq2_pairs, rng):
    """Assign RQ1 and RQ2 trials to one participant."""
    # Choose one version per RQ2 title, then reserve random slots for those clips.
    rq2 = [rng.choice(pair) for pair in rq2_pairs]
    rng.shuffle(rq2)
    positions = range(RQ1_SIZE + len(rq2))
    rq2_positions = set(rng.sample(positions, len(rq2)))
    rq1_positions = [p for p in positions if p not in rq2_positions]

    # Only count RQ1 neighbors that are consecutive in the full 18-clip feed (below is a tuple of indices)
    adjacent = tuple(i for i, (l, r) in enumerate(zip(rq1_positions, rq1_positions[1:])) if r == l + 1) 

    # randomly select one of the best payoff orders for the adjacent RQ1 pairs
    order = rng.choice(best_payoff_orders(adjacent))  
    # The order of these draws matches the study app's assignment.
    by_group = {g: iter(rng.sample(pools[g], CLIPS_PER_GROUP)) for g in ("L", "T")}
    # Shuffle six assignments per mode across all 12 RQ1 clips.
    modes = [m for m in MODES for _ in range(CLIPS_PER_GROUP)]
    rng.shuffle(modes)

    # select the rq1 trials following the 'order' and pair each with a randomly shuffled mode
    rq1_trials = iter(zip((next(by_group[g]) for g in order), modes))
    rq2_trials = iter((v, "free_swipe") for v in rq2)
    # Fill the reserved positions with RQ2 trials and the remaining positions with RQ1 trials.
    return [next(rq2_trials) if p in rq2_positions else next(rq1_trials) for p in positions]

def simulate_study(catalog, pools, rq2_pairs, participants, rng):
    """Simulate one cohort and return its overall and per-tier counts."""
    # Start a fresh cohort. Clip coverage accumulates across its participants.
    totals = Counter()
    counts_by_tier = {tier: Counter() for tier in TIERS}    # setting up counter for each popularity tier
    clip_counts = defaultdict(Counter)

    for _ in range(participants):
        # returns a list of (video, mode) pairs for one simulated session
        session = make_session(pools, rq2_pairs, Random(rng.getrandbits(64)))
        # Keep the probe draws independent of the feed draws.
        probe_rng = Random(rng.getrandbits(64))

        previous_group = None
        for video, mode in session:
            if video.get("category") == "RQ2":
                title, timing, _ = video["id"].rsplit("_", 2)
                totals[f"rq2_{timing.lower()}"] += 1
                totals[title, timing] += 1
                previous_group = None  # An RQ2 trial breaks RQ1 adjacency.
                continue

            counts = counts_by_tier[video["tier"]]  # obtaining the counter for this video's popularity tier
            clip = clip_counts[video["id"]] # obtaining the counter for this video's ID
            counts[f"{mode}_{video['payoff_label']}"] += 1  # increment the count for this mode and payoff label
            clip["shown"] += 1  # increment the count of times this clip was shown
            clip[mode] += 1  # increment the count for this clip and mode

            if mode == "fixed_probe":
                options = video["probes"]
                if not options:
                    stage = "missing"
                else:
                    # Single loop checkpoints use no draw. Terminal checkpoints always use a draw.
                    single_loop = len(options) == 1 and video["payoff_label"] != TERMINAL
                    probe = options[0] if single_loop else probe_rng.choice(options)
                    stage = probe[1] if probe is not None else "missing"    # earlier or later
                counts[f"probe_{stage}"] += 1
                clip[stage] += 1    # increment the count for this clip and probe stage

            # The next clip must be free-swipe for its watch time to be eligible.
            if previous_group is not None and mode == "free_swipe":
                pair = f"{previous_group}_{video['group']}"
                counts[f"eligible_{pair}"] += 1
                counts["eligible_total"] += 1
            previous_group = video["group"]

    # Include every catalog clip, even if this cohort never drew it.
    for video in catalog:
        counts = counts_by_tier[video["tier"]]
        clip = clip_counts[video["id"]]
        counts["rq1_clips_not_shown"] += clip["shown"] == 0
        counts["rq1_clips_with_no_free_swipe"] += clip["free_swipe"] == 0
        if video["two_timings"]:
            per_timing = min(clip["earlier"], clip["later"])
            counts["clips_with_both_timings"] += per_timing >= 1
            counts["clips_with_two_per_timing"] += per_timing >= 2

    return totals, counts_by_tier

def format_distribution(values):
    """Format a nonempty list of counts as 'mean [5th, 95th percentile]'."""
    ordered = sorted(values)

    def pct(fraction):
        idx = (len(ordered) - 1) * fraction
        lo = int(idx)
        hi = min(lo + 1, len(ordered) - 1)
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)

    return f"{mean(ordered):.1f} [{pct(0.05):.1f}, {pct(0.95):.1f}]"

def run(participants, studies, seed):
    """Simulate repeated cohorts and print the popularity-stratified summary."""
    catalog, rq2_pairs, (low_cutoff, middle_cutoff) = load_data()
    pools = defaultdict(list)
    for video in catalog:
        # add each clip to its payoff-group pool for sampling, two keys: T and L
        pools[video["group"]].append(video) 

    rng = Random(seed)
    # for 'studies' repetitions, simulate cohorts of 'participants' participants.
    results = [simulate_study(catalog, pools, rq2_pairs, participants, rng) for _ in range(studies)]
    rq2_totals_by_study = [totals for totals, _ in results]
    tier_totals = {tier: [by_tier[tier] for _, by_tier in results] for tier in TIERS}

    catalog_counts = Counter(v["tier"] for v in catalog)
    timing_counts = Counter(v["tier"] for v in catalog if v["two_timings"])
    print(f"{studies:,} studies x {participants:,} participants (seed {seed})")
    print("RQ1 popularity tiers from youtube_likes.csv:")
    for tier, like_range in zip(TIERS, (
        f"up to {low_cutoff:,}",
        f"{low_cutoff + 1:,} to {middle_cutoff:,}",
        f"{middle_cutoff + 1:,} and above",
    )):
        print(f"  {tier}: {like_range} likes, {catalog_counts[tier]} clips "
              f"({timing_counts[tier]} with two probe timings)")

    print("\nPer-study assignment counts: mean [5th, 95th percentile]")
    print("Transition tiers refer to the next clip. Eligible pairs require a free-swipe next clip.")
    print("Counts assume all assigned trials are reached.")
    print(f"{'Measure':<47}{'All':>24}" + "".join(f"{tier:>24}" for tier in TIERS))
    for key, label in STRATIFIED_METRICS:
        # print(f"key: {key}, label: {label}")
        columns = [[counts[key] for counts in tier_totals[tier]] for tier in TIERS]
        # Sum tiers within each cohort before taking percentiles across cohorts.
        all_tiers = [sum(counts) for counts in zip(*columns)]
        stats = [format_distribution(counts) for counts in [all_tiers, *columns]]
        print(f"{label:<47}" + "".join(f"{value:>24}" for value in stats))

    print("\nOther per-study assignment counts:")
    for key, label in (
        ("rq2_early", "RQ2 early-payoff clips"),
        ("rq2_late", "RQ2 late-payoff clips"),
    ):
        print(f"  {label}: {format_distribution([counts[key] for counts in rq2_totals_by_study])}")

    print("\nRQ2 assignments by title (mean per study [5th, 95th percentile])")
    print(f"{'Title':<26}{'Early':>22}{'Late':>22}")
    for early_version, _ in rq2_pairs:
        title = early_version["id"].rsplit("_", 2)[0]
        early = format_distribution([counts[title, "Early"] for counts in rq2_totals_by_study])
        late = format_distribution([counts[title, "Late"] for counts in rq2_totals_by_study])
        print(f"{title.replace('_', ' '):<26}{early:>22}{late:>22}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--participants", type=int, default=20, help="participants per study (default: 20)")
    parser.add_argument("--studies", type=int, default=100, help="independent study repetitions (default: 100)")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    run(args.participants, args.studies, args.seed)
