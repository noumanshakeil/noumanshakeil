#!/usr/bin/env python3
"""Update the open source section of the GitHub profile README."""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER = "noumanshakeil"
ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
START = "<!-- OPEN-SOURCE:START -->"
END = "<!-- OPEN-SOURCE:END -->"

# His own organizations are excluded even when the workflow token cannot see
# private memberships. Other memberships are discovered from GitHub.
OWN_ORGS = {"pocketmind-ai", "levelzi", "codexbridge", "zindex"}

COMPANIES = {
    "aws": "AWS",
    "aws-samples": "AWS",
    "amazon": "AWS",
    "amzn": "AWS",
    "meta": "Meta",
    "facebook": "Meta",
    "facebookresearch": "Meta",
    "facebookincubator": "Meta",
    "facebookexperimental": "Meta",
    "instagram": "Meta",
    "pytorch": "Meta",
    "microsoft": "Microsoft",
    "azure": "Microsoft",
    "google": "Google",
    "googleapis": "Google",
    "open-telemetry": "CNCF",
}
META_ORGS = {k for k, v in COMPANIES.items() if v == "Meta"}

PROJECTS = {
    "aws/aws-sam-cli": "SAM CLI",
    "meta/threatexchange": "ThreatExchange",
    "aws/serverless-application-model": "Serverless Application Model",
}
DESCRIPTIONS = {
    "aws/aws-sam-cli#9583": "Make packaged ZIP files reproducible by writing entries in a stable order",
    "meta/threatexchange#2181": "Treat non-malicious reactions as negative opinions on shared indicators",
    "aws/serverless-application-model#4082": "Allow DynamoDB CRUD permissions to target a specific AWS region",
}


class APIError(RuntimeError):
    def __init__(self, status: int, path: str):
        super().__init__(f"GitHub API request failed with HTTP {status}")
        self.status = status


class GitHub:
    def __init__(self, token: str | None):
        self.token = token

    def get(self, path: str, params: dict | None = None, allow=(404,)):
        url = "https://api.github.com/" + path.lstrip("/")
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "noumanshakeil-profile",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                data = response.read()
                return json.loads(data) if data else {}
        except urllib.error.HTTPError as e:
            if e.code in allow:
                return None
            raise APIError(e.code, path) from None

    def pages(self, path: str, params: dict | None = None, allow=(404,)):
        result = []
        for page in range(1, 101):
            data = self.get(path, {**(params or {}), "per_page": 100, "page": page}, allow)
            if data is None:
                return result
            result.extend(data)
            if len(data) < 100:
                break
        return result


def excluded_orgs(api: GitHub, membership_api: GitHub | None = None) -> set[str]:
    excluded = set(OWN_ORGS)
    for org in api.pages(f"users/{USER}/orgs"):
        excluded.add(org["login"].lower())
    client = membership_api or api
    me = client.get("user", allow=(401, 403, 404))
    if me and me.get("login", "").lower() == USER.lower():
        for membership in client.pages("user/memberships/orgs", allow=(403, 404)):
            excluded.add(membership["organization"]["login"].lower())
        for org in client.pages("user/orgs", allow=(403, 404)):
            excluded.add(org["login"].lower())
    elif membership_api is not None:
        raise RuntimeError("The membership token could not read the profile owner's organizations")
    return excluded


def search_prs(api: GitHub) -> list[dict]:
    items = []
    for page in range(1, 11):
        data = api.get(
            "search/issues",
            {
                "q": f"is:pr is:public author:{USER}",
                "sort": "created",
                "order": "asc",
                "per_page": 100,
                "page": page,
            },
        )
        if not data or data.get("incomplete_results"):
            raise RuntimeError("GitHub returned incomplete search results; README left unchanged")
        if data.get("total_count", 0) > 1000:
            raise RuntimeError("More than 1000 matching pull requests; README left unchanged")
        batch = data.get("items", [])
        items.extend(batch)
        if len(items) >= data.get("total_count", 0) or not batch:
            break
    return items


def meta_closed_merged(api: GitHub, repo: dict, pr: dict, labels: list[str]) -> bool:
    if any(label.strip().lower() == "merged" for label in labels):
        return True
    full = repo["full_name"]
    base = pr["base"]["ref"]
    head = (pr.get("head") or {}).get("sha")
    if head:
        comparison = api.get(
            f"repos/{full}/compare/{urllib.parse.quote(base, safe='')}...{head}",
            {"per_page": 1},
            allow=(404, 422),
        )
        # "behind" or "identical" means the PR's head commit is already in the base.
        if comparison and comparison.get("status") in {"behind", "identical"}:
            # An empty PR could also point at an existing base commit.
            if pr.get("commits", 0) > 0 and pr.get("changed_files", 0) > 0:
                return True

    number = pr["number"]
    search = api.get(
        "search/commits",
        {"q": f'repo:{full} "#{number}"', "per_page": 100},
        allow=(404, 422),
    )
    pr_url = f"https://github.com/{full}/pull/{number}"
    for commit in (search or {}).get("items", []):
        message = (commit.get("commit") or {}).get("message", "")
        resolved = re.search(r"Pull Request resolved:\s*" + re.escape(pr_url) + r"(?!\d)", message, re.I)
        referenced = re.search(r"\(#" + str(number) + r"\)", message)
        if not (resolved or referenced):
            continue
        if not resolved:
            # A matching PR number in a title is weaker evidence unless the title matches too.
            title = pr.get("title", "").strip().lower()
            subject = message.splitlines()[0].strip().lower() if message else ""
            if subject not in {f"{title} (#{number})"}:
                continue
        comparison = api.get(
            f"repos/{full}/compare/{urllib.parse.quote(base, safe='')}...{commit['sha']}",
            {"per_page": 1},
            allow=(404, 422),
        )
        if comparison and comparison.get("status") in {"behind", "identical"}:
            return True
    return False


def clean_title(title: str) -> str:
    text = title.strip()
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"^\[[^\]]+\]\s*", "", text)
        text = re.sub(r"^(?:feat|fix|docs|chore|refactor|perf|test|tests|build|ci|style)(?:\([^)]*\))?!?:\s*", "", text, flags=re.I)
    if text:
        text = text[0].upper() + text[1:]
    return text


def escape(text: str) -> str:
    text = " ".join(text.split())
    text = html.escape(text, quote=False)
    return text.replace("|", r"\|").replace("[", r"\[").replace("]", r"\]")


def collect(api, membership_api=None) -> list[dict]:
    excluded = excluded_orgs(api, membership_api)
    repos: dict[str, dict | None] = {}
    entries = []
    seen = set()
    for item in search_prs(api):
        match = re.fullmatch(r"https://api\.github\.com/repos/([^/]+)/([^/]+)", item.get("repository_url", ""))
        if not match:
            continue
        owner, name = match.groups()
        if owner.lower() in excluded or owner.lower() == USER.lower():
            continue
        key = f"{owner}/{name}".lower()
        if key not in repos:
            repo = api.get(f"repos/{owner}/{name}")
            if repo and (repo.get("private") is not False or repo.get("visibility", "public") != "public"):
                repo = None
            repos[key] = repo
        repo = repos[key]
        if not repo:
            continue
        owner_info = repo.get("owner") or {}
        owner = owner_info.get("login", "")
        if owner_info.get("type") != "Organization":
            continue
        if owner.lower() in excluded:
            continue
        if (item.get("user") or {}).get("login", "").lower() != USER.lower():
            continue

        full = repo["full_name"]
        number = item["number"]
        identity = (full.lower(), number)
        if identity in seen:
            continue
        seen.add(identity)

        pr = api.get(f"repos/{full}/pulls/{number}")
        if not pr:
            raise RuntimeError("Could not read a public pull request; README left unchanged")
        pr_repo = (pr.get("base") or {}).get("repo") or {}
        if pr_repo.get("private") is not False or pr_repo.get("visibility", "public") != "public":
            continue
        if ((pr.get("user") or {}).get("login", "")).lower() != USER.lower():
            continue

        if pr.get("merged") or pr.get("merged_at"):
            status = "Merged"
        elif pr.get("state") == "open":
            if pr.get("draft"):
                continue
            status = "In review"
        elif pr.get("state") == "closed" and owner.lower() in META_ORGS:
            labels = [label.get("name", "") for label in pr.get("labels", []) if isinstance(label, dict)]
            if not meta_closed_merged(api, repo, pr, labels):
                continue
            status = "Merged"
        else:
            continue

        company = COMPANIES.get(owner.lower(), owner)
        project = PROJECTS.get(full.lower(), repo["name"])
        description = DESCRIPTIONS.get(f"{full.lower()}#{number}") or clean_title(pr.get("title", ""))
        entries.append({
            "company": company,
            "project": project,
            "repo_url": f"https://github.com/{full}",
            "description": description,
            "url": f"https://github.com/{full}/pull/{number}",
            "number": number,
            "status": status,
            "created_at": pr.get("created_at", ""),
        })
    entries.sort(key=lambda e: (e["created_at"], e["url"].lower()))
    return entries


def join_names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    if len(names) == 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def render(entries: list[dict]) -> str:
    if not entries:
        return f"{START}\n{END}"
    lines = [START, "", "## Open source", ""]
    companies = []
    for entry in entries:
        if entry["status"] == "Merged" and entry["company"] not in companies:
            companies.append(entry["company"])
    if companies:
        lines += [f"**Open source contributor to {escape(join_names(companies))}**", ""]
    lines += [
        "| Project | Contribution | PR | Status |",
        "|---------|--------------|----|--------|",
    ]
    for e in entries:
        project = f"**[{escape(e['company'])} · {escape(e['project'])}]({e['repo_url']})**"
        lines.append(
            f"| {project} | {escape(e['description'])} | [#{e['number']}]({e['url']}) | {e['status']} |"
        )
    lines += ["", "---", "", END]
    return "\n".join(lines)


def update_text(text: str, section: str) -> str:
    if text.count(START) != 1 or text.count(END) != 1:
        raise RuntimeError("README must contain exactly one pair of open source markers")
    before, rest = text.split(START, 1)
    _, after = rest.split(END, 1)
    return before + section + after


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token and not os.environ.get("GITHUB_ACTIONS"):
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        if result.returncode == 0:
            token = result.stdout.strip()
    membership_token = os.environ.get("MEMBERSHIP_TOKEN")
    api = GitHub(token)
    membership_api = GitHub(membership_token) if membership_token else None
    entries = collect(api, membership_api)
    original = README.read_text(encoding="utf-8")
    updated = update_text(original, render(entries))
    if updated != original:
        README.write_text(updated, encoding="utf-8")
        print(f"Updated open source section ({len(entries)} pull requests)")
    else:
        print(f"Open source section unchanged ({len(entries)} pull requests)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
