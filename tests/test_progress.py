import threading

from app import progress


def test_report_maps_ranges_and_clears():
    seen = []
    with progress.building(7):
        progress.report(3, "Reading lists")
        progress.report(0, "Adding titles", lo=30, hi=50, done=5, total=10)
        seen.append(progress.snapshot()["7"])
        progress.report(10)  # never goes backwards
        seen.append(progress.snapshot()["7"]["pct"])
    assert seen == [{"pct": 40, "step": "Adding titles"}, 40]
    assert "7" not in progress.snapshot()


def test_threads_report_their_own_build():
    out = {}
    def run(cid, pct):
        with progress.building(cid):
            progress.report(pct)
            out[cid] = progress.snapshot()[str(cid)]["pct"]
    ts = [threading.Thread(target=run, args=(c, p)) for c, p in ((1, 20), (2, 70))]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out == {1: 20, 2: 70}
    progress.report(50)  # outside a build: ignored


def test_api(client):
    assert client.get("/api/progress").json() == {}
