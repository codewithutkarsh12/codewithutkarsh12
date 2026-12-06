#!/usr/bin/env python3
"""Fetch official GitHub contributions, with a clearly labelled public-repository fallback."""
import json, os, re, time, urllib.request
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from html.parser import HTMLParser
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

USER = "codewithutkarsh12"
API = "https://api.github.com"
QUERY = """query Activity($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        totalContributions
        months { name year firstDay totalWeeks }
        weeks { firstDay contributionDays { date weekday contributionCount contributionLevel } }
      }
    }
  }
}"""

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

def request_json(url, token=None, body=None):
    # Only our fixed GitHub API host receives credentials. Refuse redirects.
    if not url.startswith(API + "/"):
        raise ValueError("Unexpected API host")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    headers = {"User-Agent": "profile-readme-activity-bot/3.0",
               "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, headers=headers,
        data=json.dumps(body).encode() if body is not None else None)
    opener = urllib.request.build_opener(NoRedirect())
    for attempt in range(2):
        try:
            with opener.open(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            # Do not retry rate limits or authorization failures; keep cache instead.
            if exc.code not in (500, 502, 503, 504) or attempt:
                raise
        except (URLError, TimeoutError):
            if attempt:
                raise
        time.sleep(1)


def normalize_official(calendar, start, end):
    try:
        raw = [d for week in calendar["weeks"] for d in week["contributionDays"]]
        expected = {(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)}
        days = {}
        levels = {}
        for entry in raw:
            stamp, count = entry["date"], entry["contributionCount"]
            if stamp not in expected or stamp in days or type(count) is not int or count < 0:
                raise ValueError("Invalid or duplicate calendar day")
            day = date.fromisoformat(stamp)
            if entry["weekday"] != (day.weekday()+1)%7:
                raise ValueError("Invalid weekday")
            level = entry.get("contributionLevel")
            if level is not None:
                if level not in ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE") or (level == "NONE") != (count == 0):
                    raise ValueError("Invalid contribution level")
                levels[stamp] = level
            days[stamp] = count
        total = calendar["totalContributions"]
        if days.keys() != expected or type(total) is not int or total != sum(days.values()):
            raise ValueError("Incomplete or inconsistent official calendar")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid official response") from exc
    return {"username": USER, "source": "github_contributions",
            "scope": "Official GitHub contribution calendar (authorized viewer)",
            "total": total, "days": [{"date": d, "count": days[d],
                **({"level": levels[d]} if d in levels else {})} for d in sorted(days)]}


def fetch_official(start, end, token=None, request=request_json):
    if not token:
        raise ValueError("Official API credential not configured")
    body = {"query": QUERY, "variables": {"login": USER,
            "from": start.isoformat()+"T00:00:00Z", "to": end.isoformat()+"T23:59:59Z"}}
    response = request(API + "/graphql", token=token, body=body)
    if not isinstance(response, dict) or response.get("errors"):
        raise ValueError("GraphQL rejected calendar request")
    try:
        calendar = response["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    except (KeyError, TypeError) as exc:
        raise ValueError("GraphQL calendar missing") from exc
    return normalize_official(calendar, start, end)


def pages(path, params, token, request):
    for page in range(1, 101):
        url = API + path + "?" + urlencode(dict(params, per_page=100, page=page))
        batch = request(url, token=token)
        if not isinstance(batch, list) or len(batch) > 100:
            raise ValueError("Unexpected REST page")
        yield from batch
        if len(batch) < 100:
            return
    raise ValueError("Pagination safety limit reached; no partial totals published")


def fetch_public_fallback(start, end, token=None, request=request_json):
    repos = {}
    for r in pages("/users/" + USER + "/repos", {"type":"owner", "sort":"full_name"}, token, request):
        if not isinstance(r, dict) or "id" not in r or "name" not in r:
            raise ValueError("Invalid repository record")
        if r.get("private") is False and r.get("owner", {}).get("login", "").casefold() == USER.casefold():
            repos[r["id"]] = r["name"]
    if not repos:
        raise ValueError("No public repositories verified")
    commits = {}
    params = {"author": USER, "since": start.isoformat()+"T00:00:00Z", "until": end.isoformat()+"T23:59:59Z"}
    for name in sorted(repos.values()):
        path = "/repos/" + USER + "/" + quote(name, safe="") + "/commits"
        try:
            for c in pages(path, params, token, request):
                if (c.get("author") or {}).get("login", "").casefold() != USER.casefold():
                    continue
                stamp = c["commit"]["author"]["date"]
                instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if instant.tzinfo is None:
                    raise ValueError("Commit timestamp missing timezone")
                day = instant.astimezone(timezone.utc).date()
                if start <= day <= end:
                    sha = c["sha"]
                    if not sha or (sha in commits and commits[sha] != day.isoformat()):
                        raise ValueError("Invalid or inconsistent commit SHA")
                    commits[sha] = day.isoformat()
        except HTTPError as exc:
            if exc.code != 409:  # GitHub uses 409 for an empty repository.
                raise
    days = build_commit_calendar(commits.values(), start, end)
    return {"username": USER, "source": "public_repo_commits_estimate",
            "scope": "Estimated personal commits on owned public default branches (UTC)",
            "repository_count": len(repos), "total": sum(d["count"] for d in days), "days": days}


def valid_snapshot(value):
    try:
        days = value["days"]
        stamps = [date.fromisoformat(d["date"]) for d in days]
        return (value.get("username") == USER and bool(days)
                and value.get("source") in ("github_contributions", "featured_public_repos", "public_repo_commits_estimate")
                and stamps == [stamps[0]+timedelta(days=i) for i in range(len(stamps))]
                and len(stamps) <= 366
                and stamps[-1] <= datetime.now(timezone.utc).date()
                and all(type(d["count"]) is int and d["count"] >= 0 for d in days)
                and type(value["total"]) is int and sum(d["count"] for d in days) == value["total"])
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return False


def select_activity(start, end, previous, official, fallback):
    try:
        return official(start, end)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print("Official calendar unavailable; " + type(exc).__name__)
    # The committed official snapshot itself is the last-known-good cache.
    # Never replace a validated official snapshot with a lower-fidelity estimate.
    if valid_snapshot(previous) and previous["source"] == "github_contributions":
        return previous
    try:
        return fallback(start, end)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print("Fallback unavailable; " + type(exc).__name__)
        return previous if valid_snapshot(previous) else None

def build_commit_calendar(commit_dates, start, end):
    counts = {}
    for stamp in commit_dates:
        try:
            day = date.fromisoformat(stamp[:10])
        except (TypeError, ValueError):
            continue
        if start <= day <= end:
            key = day.isoformat()
            counts[key] = counts.get(key, 0) + 1
    days = []
    current = start
    while current <= end:
        key = current.isoformat()
        days.append({"date": key, "count": counts.get(key, 0)})
        current += timedelta(days=1)
    return days

def main():
    # A completed UTC day avoids moving/partial totals during the scheduled refresh.
    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    start = end - timedelta(days=364)
    output = Path("data/contributions.json")
    try:
        previous = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None
    token = os.environ.get("PROFILE_ACTIVITY_TOKEN") or None
    payload = select_activity(start, end, previous,
        lambda a,b: fetch_official(a,b,token=token),
        lambda a,b: fetch_public_fallback(a,b,token=token))
    if payload is None:
        raise SystemExit("No valid activity snapshot; refusing to publish")
    if payload == previous:
        print("Existing validated snapshot preserved")
        return
    output.parent.mkdir(exist_ok=True)
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(output)
    print("Saved activity data from source: " + payload["source"])

if __name__ == "__main__":
    main()
