"""The made-up posters in demo mode."""
import io

from PIL import Image

from app import demo_posters, main
from app.demo_backend import ADJ, NOUN


def test_every_word_has_its_colors_and_scene():
    assert set(ADJ) == set(demo_posters.P)
    for n, noun in enumerate(NOUN):
        img = demo_posters.draw(f"{'The ' if n % 3 else ''}{ADJ[n % len(ADJ)]} {noun}", 1990 + n, ["A Bee", "C Dee", "E Eff"])
        assert img.size == (400, 600) and img.mode == "RGB"
        assert len(img.resize((40, 60)).getcolors(2400)) > 200  # a picture, not a plain card


def test_served_at_the_size_asked_for(client):
    b = main.backend()
    data, kind = b.image(b.all_items("1")[0].thumb, 300)
    assert kind == "image/jpeg" and Image.open(io.BytesIO(data)).size == (300, 450)
    assert data == b.image(b.all_items("1")[0].thumb, 300)[0]  # or collection posters would upload every build
    assert Image.open(io.BytesIO(b.image("/demo/poster/none", 400)[0])).size == (400, 600)
