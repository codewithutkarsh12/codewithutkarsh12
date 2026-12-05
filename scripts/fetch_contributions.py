#!/usr/bin/env python3
"""Fetch official GitHub contributions, with a clearly labelled public-repository fallback."""
import json, os, re, urllib.request, urllib.error
from urllib.parse import urlencode, quote
from datetime import datetime, timezone
from html.parser import HTMLParser
from datetime import date, timedelta
from pathlib import Path

USER = "codewithutkarsh12"
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/contributions.json"
API = "https://api.github.com"

class ContributionCalendarParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.days = []
        self.current = None
        self.text = []
        self.labels = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "td" and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", attrs.get("data-date", "")):
            self.current = {"date": attrs["data-date"], "count": None}
            self.text = []
            self.labels = []
            if attrs.get("data-count", "").isdigit():
                self.current["count"] = int(attrs["data-count"])
        elif self.current is not None:
            for key in ("aria-label", "title", "data-count"):
                value = attrs.get(key, "")
                if value:
                    self.labels.append(value)
            if attrs.get("data-count", "").isdigit():
                self.current["count"] = int(attrs["data-count"])

    def handle_data(self, data):
        if self.current is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.current is not None:
            combined = " ".join(self.labels + self.text)
            match = re.search(r"(\d+)\s+contributions?", combined, re.I)
            if match:
                self.current["count"] = int(match.group(1))
            elif re.search(r"no contributions", combined, re.I):
                self.current["count"] = 0
            if self.current["count"] is not None:
                self.days.append(self.current)
            self.current = None

def parse_contribution_calendar(page):
    parser = ContributionCalendarParser()
    parser.feed(page)
    return sorted(parser.days, key=lambda item: item["date"])

QUERY = """query Activity($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        totalContributions
        months { name year firstDay totalWeeks }
        weeks { firstDay contributionDays { date weekday contributionCount } }
      }
    }
  }
}"""

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request_json(url, payload=None):
    if not url.startswith(API + "/"):
        raise ValueError("Unexpected API origin")
    headers = {"User-Agent": "profile-readme-activity-bot/3.0", "Accept": "application/vnd.github+json"}
    token = os.environ.get("ACTIVITY_READ_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None, headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
        return json.load(response)


def date_range(start, end):
    return [(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)]


def make_payload(source, days, start, end, scope):
    return {"username": USER, "source": source, "scope": scope, "status": "fresh",
            "start": str(start), "end": str(end), "total": sum(x["count"] for x in days), "days": days}


def normalize_official(response, start, end):
    try:
        if response.get("errors"):
            raise ValueError("GraphQL errors")
        cal = response["data"]["user"]["contributionsCollection"]["contributionCalendar"]
        rows = [day for week in cal["weeks"] for day in week["contributionDays"]]
        expected = date_range(start, end)
        by_date = {}
        for row in rows:
            day, count = row["date"], row["contributionCount"]
            if day in by_date or day not in expected or type(count) is not int or count < 0:
                raise ValueError("Invalid official calendar day")
            if row["weekday"] != (date.fromisoformat(day).weekday()+1)%7:
                raise ValueError("Invalid official weekday")
            by_date[day] = count
        if set(by_date) != set(expected) or type(cal["totalContributions"]) is not int or sum(by_date.values()) != cal["totalContributions"]:
            raise ValueError("Official calendar is incomplete or total does not reconcile")
        return make_payload("github_contributions", [{"date": d, "count": by_date[d]} for d in expected], start, end, "GitHub contribution calendar (credential-visible)")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Malformed GraphQL response") from exc


def fetch_official(start, end):
    if not (os.environ.get("ACTIVITY_READ_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        raise ValueError("No authorized API credential")
    response = request_json(API + "/graphql", {"query": QUERY, "variables": {
        "login": USER, "from": f"{start}T00:00:00Z", "to": f"{end}T23:59:59Z"}})
    return normalize_official(response, start, end)


def pages(path, params=None):
    # Bounded pagination: fail rather than publish a silently truncated estimate.
    for page in range(1, 101):
        query = urlencode({**(params or {}), "per_page": 100, "page": page})
        batch = request_json(API + path + "?" + query)
        if not isinstance(batch, list) or len(batch) > 100:
            raise ValueError("Invalid REST page")
        yield from batch
        if len(batch) < 100:
            return
    raise ValueError("Pagination limit reached")


def discover_repositories():
    seen = set()
    names = []
    for repo in pages(f"/users/{USER}/repos", {"type": "owner", "sort": "full_name", "direction": "asc"}):
        if not isinstance(repo, dict) or not isinstance(repo.get("owner"), dict):
            raise ValueError("Invalid repository record")
        if repo.get("private") is not False or repo["owner"].get("login", "").lower() != USER.lower():
            continue
        key, name = repo["id"], repo["name"]
        if type(key) is not int or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise ValueError("Invalid repository identity")
        if key not in seen:
            seen.add(key)
            names.append(name)
    return names


def build_commit_calendar(commit_dates, start, end):
    counts = dict.fromkeys(date_range(start, end), 0)
    for stamp in commit_dates:
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("Missing timezone")
            day = parsed.astimezone(timezone.utc).date().isoformat()
        except (AttributeError, TypeError, ValueError):
            continue
        if day in counts:
            counts[day] += 1
    return [{"date": day, "count": count} for day, count in counts.items()]


def fetch_public_calendar(start, end):
    names = discover_repositories()
    commits = {}
    for name in names:
        try:
            for item in pages(f"/repos/{USER}/{quote(name, safe='')}/commits", {"author": USER,
                "since": f"{start}T00:00:00Z", "until": f"{end}T23:59:59Z"}):
                if not isinstance(item, dict):
                    raise ValueError("Invalid commit record")
                author = item.get("author") or {}
                if author.get("login", "").lower() != USER.lower():
                    continue
                sha, stamp = item["sha"], item["commit"]["author"]["date"]
                if not isinstance(sha, str) or not sha or not isinstance(stamp, str):
                    raise ValueError("Invalid commit identity")
                if datetime.fromisoformat(stamp.replace("Z", "+00:00")).tzinfo is None:
                    raise ValueError("Invalid commit timestamp")
                if sha in commits and commits[sha] != stamp:
                    raise ValueError("Conflicting duplicate commit")
                commits[sha] = stamp
        except urllib.error.HTTPError as exc:
            if exc.code != 409:  # GitHub empty repository
                raise
    return make_payload("public_repo_commits", build_commit_calendar(commits.values(), start, end), start, end,
                        f"Estimate: personal default-branch commits in {len(names)} owned public repositories; UTC")


def valid_cache(data):
    try:
        if not isinstance(data, dict) or data.get("username") != USER:
            return False
        if data["source"] not in ("github_contributions", "public_repo_commits", "featured_public_repos"):
            return False
        days = data["days"]
        dates = [d["date"] for d in days]
        if not dates or len(dates) > 366 or dates != date_range(date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])):
            return False
        return (data.get("start", dates[0]) == dates[0] and data.get("end", dates[-1]) == dates[-1]
                and date.fromisoformat(dates[-1]) <= datetime.now(timezone.utc).date()
                and all(type(d["count"]) is int and d["count"] >= 0 for d in days)
                and type(data["total"]) is int and sum(d["count"] for d in days) == data["total"])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


def select_activity(start, end, cached):
    try:
        return fetch_official(start, end)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("Official calendar unavailable or invalid; checking cache.")
    if valid_cache(cached) and cached["source"] == "github_contributions":
        return {**cached, "status": "cached"}
    try:
        estimate = fetch_public_calendar(start, end)
        # A suspicious empty fallback must not erase known activity within an overlapping window.
        if (estimate["total"] == 0 and valid_cache(cached)
                and any(start <= date.fromisoformat(day["date"]) <= end and day["count"] > 0 for day in cached["days"])):
            return {**cached, "status": "cached"}
        return estimate
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("Public repository estimate unavailable; preserving verified cache if present.")
    return {**cached, "status": "cached"} if valid_cache(cached) else None


def main():
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=364)
    try:
        cached = json.loads(DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None
    payload = select_activity(start, end, cached)
    if payload is None:
        raise SystemExit("No validated activity data; existing output not replaced.")
    DATA.parent.mkdir(exist_ok=True)
    content = json.dumps(payload, indent=2) + "\n"
    if not DATA.exists() or DATA.read_text(encoding="utf-8") != content:
        temp = DATA.with_suffix(".tmp")
        temp.write_text(content, encoding="utf-8")
        temp.replace(DATA)
    print(f"Activity source: {payload['source']}; status: {payload.get('status', 'fresh')}")

if __name__ == "__main__":
    main()
