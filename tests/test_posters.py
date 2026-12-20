import base64
import io

from PIL import Image

from app import posters


def test_generate_all_styles():
    imgs = [Image.new("RGB", (200, 300), (i * 20, 80, 120)) for i in range(9)]
    for style in ("mosaic", "spotlight", "title"):
        for font in posters.FONTS:
            data = posters.generate(style, "80s Action Movies Of All Time", imgs, {"font": font, "color": "auto"})
            im = Image.open(io.BytesIO(data))
            assert im.size == (1000, 1500)
    # deterministic, so unchanged posters aren't re-uploaded
    a = posters.generate("title", "Pixar", [], {"color": "teal"})
    assert a == posters.generate("title", "Pixar", [], {"color": "teal"})
    # no images falls back to a title card instead of failing
    assert posters.generate("mosaic", "Empty", [], {})


def test_poster_preview_and_run(client):
    rule = {"name": "Horror", "library": "1", "sources": [{"type": "plex", "filters": {"genres": ["Horror"]}}],
            "poster": {"style": "mosaic", "color": "auto", "font": "modern"}}
    r = client.post("/api/poster/preview", json=rule)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size == (1000, 1500)
    row = client.post("/api/collections", json={"rule": rule, "build": True}).json()
    assert "poster updated" in row["result"]["message"]
    again = client.post(f"/api/collections/{row['id']}/run").json()
    assert "poster" not in again["message"]  # unchanged -> no re-upload
    assert client.post("/api/poster/preview", json={**rule, "poster": {"style": "none"}}).status_code == 400


def test_upload_and_apply_all(client):
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), "red").save(buf, "PNG")
    data = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    up = client.post("/api/poster/upload", json={"data": data}).json()
    assert len(up["id"]) == 16
    rule = {"name": "Mine", "library": "1", "sources": [{"type": "plex", "filters": {}}], "limit": 4,
            "poster": {"style": "upload", "upload_id": up["id"], "show_title": True}}
    assert client.post("/api/poster/preview", json=rule).status_code == 200
    client.post("/api/collections", json={"rule": rule, "build": True})
    client.post("/api/collections", json={"rule": {**rule, "name": "Other", "poster": {}}, "build": True})
    res = client.post("/api/posters/apply", json={"library": "1", "poster": {"style": "spotlight"}}).json()
    assert res == {"updated": 2, "skipped": 0, "failed": []}
    assert client.post("/api/poster/upload", json={"data": "nope"}).status_code == 400
