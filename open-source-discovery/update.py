import html
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

DIRECTORY = Path(__file__).resolve().parent
README = DIRECTORY.parent / "readme.md"
HISTORY = DIRECTORY / "history.json"
HISTORY_LIMIT = 30
START = "<!-- OPEN-SOURCE-DISCOVERY:START -->"
END = "<!-- OPEN-SOURCE-DISCOVERY:END -->"
REPOSITORY_NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")


class DiscoveryError(Exception):
    pass


def search(query, limit, token):
    parameters = urlencode({
        "q": query,
        "sort": "stars",
        "order": "desc",
        "per_page": limit,
    })
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "profile-open-source-discovery",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(f"https://api.github.com/search/repositories?{parameters}", headers=headers)
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get("incomplete_results") is not False:
        raise DiscoveryError(f"Incomplete GitHub search for {query!r}")
    if not isinstance(payload.get("items"), list):
        raise DiscoveryError(f"Invalid GitHub search response for {query!r}")
    return payload["items"]


def select_project(config, today, token, recent_projects):
    cutoff = (today - timedelta(days=config["active_within_days"])).isoformat()
    qualifiers = f"is:public archived:false fork:false pushed:>={cutoff} stars:>={config['minimum_stars']}"
    rotation = (today - date(1970, 1, 1)).days
    queries = config["queries"]
    cycle, query_index = divmod(rotation, len(queries))
    for query in queries[query_index:] + queries[:query_index]:
        candidates = eligible_projects(config, f"{query} {qualifiers}", token, recent_projects)
        if candidates:
            candidates.sort(key=lambda repo: repo["full_name"].lower())
            return candidates[cycle % len(candidates)]
    raise DiscoveryError("No eligible repositories outside the recent history")


def eligible_projects(config, query, token, recent_projects):
    candidates = []
    for repo in search(query, config["candidates_per_query"], token):
        if (
            not REPOSITORY_NAME.fullmatch(repo["full_name"])
            or repo["full_name"].lower() in recent_projects
            or repo["private"]
            or repo["archived"]
            or repo["fork"]
            or repo.get("disabled")
            or (repo.get("license") or {}).get("spdx_id") not in config["license_ids"]
            or not (repo.get("description") or "").strip()
        ):
            continue
        candidates.append(repo)
    return candidates


def describe(project):
    name = project["full_name"]
    description = " ".join(project["description"].split())
    if len(description) > 160:
        description = description[:159].rstrip() + "…"
    description = html.escape(description)
    description = re.sub(r"([\\`*_{}\[\]()~|!@])", r"\\\1", description)
    return f"- [{name}](https://github.com/{name}) — {description} ({project['stargazers_count']:,} stars)"


def main():
    config = json.loads((DIRECTORY / "config.json").read_text(encoding="utf-8"))
    if not config["queries"]:
        raise SystemExit("Configure at least one search query.")
    original = README.read_bytes()
    start, end = START.encode(), END.encode()
    if original.count(start) != 1 or original.count(end) != 1 or original.index(start) >= original.index(end):
        raise SystemExit("Expected one ordered Open Source Discovery marker pair in readme.md.")
    before, _, remainder = original.partition(start)
    current, _, after = remainder.partition(end)
    today = datetime.now(timezone.utc).date()
    if HISTORY.exists():
        history = json.loads(HISTORY.read_text(encoding="utf-8"))
        if history["date"] == today.isoformat():
            print("Open Source Discovery is already current.")
            return
        recent = history["projects"]
    else:
        match = re.search(rb"^\s*- \[([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)\]", current, re.MULTILINE)
        recent = [match[1].decode("ascii")] if match else []

    try:
        project = select_project(config, today, os.getenv("GITHUB_TOKEN"), {name.lower() for name in recent})
        line = describe(project)
    except (DiscoveryError, URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Open Source Discovery skipped: {error}", file=sys.stderr)
        return

    newline = b"\r\n" if remainder.startswith(b"\r\n") else b"\n"
    block = newline.join(line.encode("utf-8") for line in ["", "", line, "", ""])
    history = {"date": today.isoformat(), "projects": (recent + [project["full_name"]])[-HISTORY_LIMIT:]}
    README.write_bytes(before + start + block + end + after)
    HISTORY.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    print("Updated the Open Source Discovery section.")


if __name__ == "__main__":
    main()
