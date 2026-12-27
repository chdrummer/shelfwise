import httpx
import pytest

from app import config, updates


@pytest.fixture
def github(monkeypatch):
    """Answers for GitHub, and how often it was asked."""
    g = {"calls": [], "answer": {}}

    def get(path):
        g["calls"].append(path)
        if isinstance(g["answer"], Exception):
            raise g["answer"]
        return g["answer"]
    monkeypatch.setattr(updates, "_get", get)
    updates._last.clear()
    yield g
    updates._last.clear()


def _state(client, monkeypatch, version, answer, github, again=True):
    monkeypatch.setattr(config, "VERSION", version)
    github["answer"] = answer
    updates._last.clear()
    return client.get("/api/update").json()


def _run(sha, conclusion="success"):
    return {"head_sha": sha * 10, "conclusion": conclusion}


def test_releases(client, monkeypatch, github):
    s = lambda v, tag: _state(client, monkeypatch, v, {"tag_name": tag}, github)
    assert s("0.4.1", "v0.4.1")["state"] == "current"
    assert s("0.5.0", "v0.4.1")["state"] == "current"  # being released right now
    r = s("0.9.9", "v0.10.0")
    assert (r["state"], r["latest"]) == ("behind", "0.10.0") and r["url"].endswith("/releases/tag/v0.10.0")
    assert s("0.4.1", None)["state"] == "unknown"


def test_dev_builds(client, monkeypatch, github):
    a, b, c = "aaaaaaa", "bbbbbbb", "ccccccc"
    s = lambda v, *runs: _state(client, monkeypatch, f"dev-{v}", {"workflow_runs": list(runs)}, github)["state"]
    assert s(a, _run(a), _run(b)) == "current"
    assert s(b, _run(a), _run(b)) == "behind"
    assert s(b, _run(a, None), _run(b)) == "current"     # the newer one is still building
    assert s(b, _run(a, "failure"), _run(b)) == "current"  # or never became an image
    assert s(a, _run(a, None), _run(b)) == "current"     # ours was installed the moment it was ready
    assert s(c, _run(a), _run(b)) == "behind"            # ours is older than the list
    assert s(c) == "unknown"


def test_other_versions_and_no_internet(client, monkeypatch, github):
    assert _state(client, monkeypatch, "dev", {}, github)["state"] == "unknown" and not github["calls"]
    r = _state(client, monkeypatch, "0.4.1", httpx.ConnectError("offline"), github)
    assert r["state"] == "unknown" and r["version"] == "0.4.1"


def test_remembers_the_answer(client, monkeypatch, github):
    _state(client, monkeypatch, "0.4.1", {"tag_name": "v0.4.1"}, github)
    client.get("/api/update"), client.get("/api/update?again=true")
    assert len(github["calls"]) == 1  # asked again too soon
    updates._last["at"] -= 60
    client.get("/api/update")
    assert len(github["calls"]) == 1
    client.get("/api/update?again=true")
    assert len(github["calls"]) == 2
