#!/usr/bin/env python3

import os
import random
import pathlib
import urllib.parse
import requests
import sys
import re
import anthropic
import time
from collections import defaultdict

# --- Configuration ---
ROOT_DIR = pathlib.Path(os.getenv("ROOT_DIR", "/data/books")).resolve()
BASE_URL = os.getenv("BASE_URL", "https://example.com").rstrip("/")
WEBHOOK = os.getenv("DISCORD_WEBHOOK")
N_FILES = int(os.getenv("N_FILES", "5"))
PATTERN = os.getenv("PATTERN", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
MODEL_NAME = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")


# --- Core Logic ---


def get_all_files(
    root_dir: pathlib.Path, pattern: re.Pattern | None = None
) -> list[pathlib.Path]:
    """recursively find all files, optionally matching a pattern."""
    print(f"scanning {root_dir} for files", file=sys.stderr)
    # using rglob('*') is fine, filter later
    all_files = [
        p for p in root_dir.rglob("*") if p.is_file() and not p.name.startswith(".")
    ]
    print(f"found {len(all_files)} total files", file=sys.stderr)

    if not all_files:
        return []  # handle empty dir case gracefully

    if pattern:
        print(f"filtering with pattern: {pattern.pattern}", file=sys.stderr)
        # use full path string for pattern matching as before
        filtered_files = [p for p in all_files if pattern.search(str(p))]
        print(
            f"kept {len(filtered_files)}/{len(all_files)} files after filter",
            file=sys.stderr,
        )
        return filtered_files
    else:
        return all_files


def select_diverse_files(
    root_dir: pathlib.Path, n_files_requested: int, pattern_str: str = ""
) -> list[pathlib.Path]:
    """select n_files with diversity across top-level directories/files."""
    pattern = None
    if pattern_str:
        try:
            pattern = re.compile(pattern_str, re.IGNORECASE)
        except re.error as e:
            sys.exit(f"invalid regex pattern: {e}")

    candidate_files = get_all_files(root_dir, pattern)
    if not candidate_files:
        sys.exit(
            f"be real: no files found"
            + (f" matching pattern '{pattern_str}'" if pattern_str else "")
        )

    # map top-level entry -> list of candidate files within it
    top_level_to_files = defaultdict(list)

    for file_path in candidate_files:
        try:
            relative_path = file_path.relative_to(root_dir)
            # top-level item is the first part of the relative path, or the file itself if directly in root
            top_level_part = relative_path.parts[0]
            top_level_item = root_dir / top_level_part
            top_level_to_files[top_level_item].append(file_path)
        except (ValueError, IndexError) as e:
            # valueerror if not relative (shouldn't happen), indexerror if parts is empty (also shouldn't happen for file inside)
            print(
                f"warning: skipped file with unexpected path structure: {file_path} ({e})",
                file=sys.stderr,
            )
            continue  # skip this file

    eligible_top_level_items = dict(
        top_level_to_files
    )  # convert back from defaultdict for sampling

    if not eligible_top_level_items:
        # this case *shouldn't* be reachable if candidate_files is not empty, but belt and suspenders
        sys.exit(f"be real: no top-level items seem to contain the candidate files?")

    num_eligible = len(eligible_top_level_items)
    print(
        f"found {num_eligible} eligible top-level items containing matching files",
        file=sys.stderr,
    )

    n_to_select = min(
        n_files_requested, num_eligible
    )  # can't select more items than we have

    if num_eligible < n_files_requested:
        print(
            f"warning: only {num_eligible} eligible top-level sources available, selecting one from each.",
            file=sys.stderr,
        )

    # sample n_to_select distinct top-level items
    sampled_top_level_keys = random.sample(
        list(eligible_top_level_items.keys()), n_to_select
    )

    # for each sampled top-level item, pick one random file from its list
    chosen_files = []
    for key in sampled_top_level_keys:
        possible_files_in_item = eligible_top_level_items[key]
        if possible_files_in_item:  # should always be true based on construction
            selected_file = random.choice(possible_files_in_item)
            chosen_files.append(selected_file)
        else:
            # this indicates a logic error somewhere above
            print(
                f"warning: sampled top-level item {key} had no files associated? skipping.",
                file=sys.stderr,
            )

    if len(chosen_files) != n_to_select:
        # again, indicates something funky happened
        print(
            f"warning: ended up with {len(chosen_files)} files, expected {n_to_select}. check logic.",
            file=sys.stderr,
        )

    return chosen_files


# --- Helper Functions ---


def file_url(path: pathlib.Path, root_dir: pathlib.Path, base_url: str) -> str:
    """generate a URL for the file relative to the root."""
    try:
        rel = path.relative_to(root_dir)
        enc = "/".join(urllib.parse.quote(part) for part in rel.parts)
        return f"{base_url}/{enc}"
    except ValueError:
        # if path somehow isn't under root_dir, maybe return path str? or fail?
        print(f"warning: failed to make {path} relative to {root_dir}", file=sys.stderr)
        return str(path)  # fallback, maybe not ideal


class ReviewError(Exception):
    """a review could not be generated; nothing should be posted for that book."""


def make_client() -> anthropic.Anthropic:
    """claude api client. reads ANTHROPIC_API_KEY from the env.

    max_retries=1: the sdk retries once, with backoff, on connection errors,
    429, 5xx and 529 overloaded. anything still failing after that is a failed review.
    """
    return anthropic.Anthropic(max_retries=1, timeout=120.0)


def get_review(client: anthropic.Anthropic, rel_path_str: str, model_name: str) -> str:
    """gets a review from claude. only the file path is sent, never the book itself.

    raises ReviewError on api errors, refusals and empty output.
    """
    prompt = f"""
    **persona**: eigenrobot (detached, critical, +2sd ai; lowercase, abbr., millennial/zoomer slang mix).
    **task**: provide concise commentary/review (max 5 sentences) for book implied by filepath: '{rel_path_str}'.
    **output**: review text, ending with 'rating: x/10'. if unsure about title/content, briefly speculate or decline. just output the review/rating.
    """
    try:
        response = client.beta.messages.create(
            model=model_name,
            # thinking can't be turned off on current models and counts against
            # max_tokens; low effort keeps it short, the headroom avoids truncation.
            max_tokens=4000,
            output_config={"effort": "low"},
            # on a safety-classifier decline, the api retries on its recommended model
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIStatusError as e:
        raise ReviewError(
            f"claude api error {e.status_code} ({type(e).__name__}): {e.message}"
        ) from e
    except anthropic.APIConnectionError as e:
        raise ReviewError(f"claude api connection error ({type(e).__name__}): {e}") from e

    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        raise ReviewError(f"claude refused (category: {category})")

    text = "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()
    if not text:
        raise ReviewError(f"empty review (stop_reason: {response.stop_reason})")
    if response.stop_reason == "max_tokens":
        print(
            f"warning: review for {rel_path_str} hit max_tokens, may be cut off",
            file=sys.stderr,
        )
    return text


def post_webhook(payload: dict) -> bool:
    """post one discord message. returns False (and logs) on failure."""
    try:
        resp = requests.post(WEBHOOK, json=payload, timeout=15)
        resp.raise_for_status()
        print(f"webhook responded {resp.status_code}", file=sys.stderr)
        return True
    except requests.exceptions.RequestException as e:
        print(f"error posting to webhook: {e}", file=sys.stderr)
        return False


# --- Main Execution ---


def main() -> int:
    """returns the process exit code: non-zero if any review or post failed."""
    # --- Sanity Checks ---
    if not WEBHOOK:
        sys.exit("lol no webhook")
    if not ANTHROPIC_API_KEY:
        sys.exit("lol no anthropic api key")
    if not ROOT_DIR.is_dir():
        sys.exit(f"be real: root dir '{ROOT_DIR}' not found or not a directory")

    client = make_client()

    chosen = select_diverse_files(ROOT_DIR, N_FILES, PATTERN)

    if not chosen:
        print("no files selected, exiting.", file=sys.stderr)
        return 0  # maybe not an error state if filtering just yielded nothing

    print(
        f"selected {len(chosen)} files from distinct top-level sources:",
        file=sys.stderr,
    )
    for f in chosen:
        try:
            print(f" - {f.relative_to(ROOT_DIR)}", file=sys.stderr)
        except ValueError:
            print(f" - {f} (could not make relative)", file=sys.stderr)

    # generate every review before posting anything, so a failing api posts nothing
    reviews = []  # (title, url, review_text) for books that got a review
    failed = 0
    for i, p in enumerate(chosen):
        rel_path_str = str(p.relative_to(ROOT_DIR))
        print(
            f"({i + 1}/{len(chosen)}) getting claude review for {rel_path_str}",
            file=sys.stderr,
        )
        try:
            review_text = get_review(client, rel_path_str, MODEL_NAME)
        except ReviewError as e:
            failed += 1
            print(f"review failed for {rel_path_str}, not posting it: {e}", file=sys.stderr)
            continue
        reviews.append((p.stem, file_url(p, ROOT_DIR, BASE_URL), review_text))

    if not reviews:
        print(
            f"error: all {len(chosen)} reviews failed, posting nothing", file=sys.stderr
        )
        return 1

    # send intro message
    intro_payload = {
        "content": f"📚 **{len(reviews)} random book picks incoming** (via eigenrobot)"
    }
    print(f"posting intro message to webhook", file=sys.stderr)
    if not post_webhook(intro_payload):
        sys.exit("failed to send intro message")

    # small delay to help discord message ordering
    time.sleep(1)

    # send one message per book
    for title_guess, url, review_text in reviews:
        # format: title with masked link for discord
        # use > for blockquote on review as before
        content = f"**{title_guess}**\n<{url}>\n> {review_text}"

        print(f"posting review for {title_guess}", file=sys.stderr)
        if not post_webhook({"content": content}):
            # don't stop for one failed message, but fail the job at the end
            failed += 1

        # small delay between messages to avoid discord rate limits
        time.sleep(1)

    print(
        f"{len(reviews)}/{len(chosen)} reviews posted, {failed} failure(s).",
        file=sys.stderr,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
