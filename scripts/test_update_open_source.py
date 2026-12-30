import unittest

import update_open_source as gen


class FakeAPI:
    def __init__(self):
        self.items = []
        self.data = {
            f"users/{gen.USER}/orgs": [],
            "user": {"login": gen.USER},
            "user/memberships/orgs": [{"organization": {"login": "PrivateMemberOrg"}}],
            "user/orgs": [],
        }
        self.requests = []

    def add(self, repo, number, state="open", merged=False, labels=(), private=False,
            owner_type="Organization", draft=False):
        self.items.append({
            "repository_url": f"https://api.github.com/repos/{repo}",
            "number": number,
            "user": {"login": gen.USER},
        })
        owner, name = repo.split("/")
        r = {
            "full_name": repo,
            "name": name,
            "private": private,
            "visibility": "private" if private else "public",
            "owner": {"login": owner, "type": owner_type},
        }
        self.data[f"repos/{repo}"] = r
        self.data[f"repos/{repo}/pulls/{number}"] = {
            "number": number,
            "title": f"fix: change number {number}",
            "state": state,
            "draft": draft,
            "merged": merged,
            "merged_at": "2026-12-31T00:00:00Z" if merged else None,
            "labels": [{"name": label} for label in labels],
            "user": {"login": gen.USER},
            "base": {"ref": "main", "repo": r},
            "head": {"sha": f"head{number}"},
            "commits": 1,
            "changed_files": 1,
            "created_at": f"2026-12-31T00:00:{number % 60:02d}Z",
        }
        return self.data[f"repos/{repo}/pulls/{number}"]

    def get(self, path, params=None, allow=(404,)):
        self.requests.append(path)
        if path == "search/issues":
            return {"total_count": len(self.items), "incomplete_results": False, "items": self.items}
        if path in self.data:
            return self.data[path]
        if "/compare/" in path:
            return {"status": "diverged"}
        if path == "search/commits":
            return {"items": []}
        return None

    def pages(self, path, params=None, allow=(404,)):
        return self.get(path, params, allow) or []


class GeneratorTests(unittest.TestCase):
    def test_open_work_does_not_claim_contributor_status(self):
        api = FakeAPI()
        api.add("meta/ThreatExchange", 1)
        text = gen.render(gen.collect(api))
        self.assertIn("| In review |", text)
        self.assertNotIn("Open source contributor", text)

    def test_merged_and_closed_cases(self):
        api = FakeAPI()
        api.add("aws/aws-sam-cli", 1, state="closed", merged=True)
        api.add("meta/ThreatExchange", 2, state="closed", labels=["Merged"])
        api.add("meta/ThreatExchange", 3, state="closed", labels=["CLA Signed"])
        api.add("aws/aws-sam-cli", 4, state="closed", labels=["Merged"])
        api.add("microsoft/project", 5)
        api.add("microsoft/project", 6, draft=True)
        api.add("meta/other", 7, state="closed")
        api.data["repos/meta/other/compare/main...head7"] = {"status": "behind"}
        entries = gen.collect(api)
        self.assertEqual(
            [(e["number"], e["status"]) for e in entries],
            [(1, "Merged"), (2, "Merged"), (5, "In review"), (7, "Merged")],
        )
        self.assertIn("**Open source contributor to AWS and Meta**", gen.render(entries))

    def test_meta_imported_commit(self):
        api = FakeAPI()
        api.add("meta/ThreatExchange", 8, state="closed")
        api.data["search/commits"] = {"items": [{
            "sha": "upstream",
            "commit": {"message": "Imported\n\nPull Request resolved: https://github.com/meta/ThreatExchange/pull/8"},
        }]}
        path = "repos/meta/ThreatExchange/compare/main...upstream"
        api.data[path] = {"status": "identical"}
        self.assertEqual(gen.collect(api)[0]["status"], "Merged")
        api.data[path] = {"status": "diverged"}
        self.assertEqual(gen.collect(api), [])

    def test_excludes_private_personal_and_own_organizations(self):
        api = FakeAPI()
        api.add("example/private", 1, private=True)
        api.add("noumanshakeil/project", 2)
        api.add("classmate/course", 3, owner_type="User")
        api.add("pocketmind-ai/project", 4)
        api.add("Levelzi/Levelzi", 5, state="closed", merged=True)
        api.add("PrivateMemberOrg/project", 6, state="closed", merged=True)
        api.add("example/public", 7)
        self.assertEqual([e["number"] for e in gen.collect(api)], [7])
        self.assertNotIn("repos/example/private/pulls/1", api.requests)

    def test_replaces_only_marked_content(self):
        before = "intro\n\n"
        after = "\n\n## Who I am\nkeep this\n"
        original = before + gen.START + "\nold\n" + gen.END + after
        self.assertEqual(
            gen.update_text(original, gen.render([])),
            before + gen.START + "\n" + gen.END + after,
        )
        with self.assertRaises(RuntimeError):
            gen.update_text("no markers", gen.render([]))


if __name__ == "__main__":
    unittest.main()
