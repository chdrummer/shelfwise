"""The saved log, with secrets blanked out."""
import logging

from app import db, logs


def test_secrets_are_hidden(client):
    db.set_setting("tmdb_key", "tmdbsecret123456")
    db.set_setting("radarr", {"url": "http://r", "api_key": "radarrkey987654"})
    logs._redact._loaded = 0  # pick up the new settings
    c = logs._redact.clean
    assert "tmdbsecret123456" not in c("calling TMDB with tmdbsecret123456 now")
    assert "radarrkey987654" not in c("radarr says no for radarrkey987654")
    assert c("GET /library?X-Plex-Token=abcDEF123456") == "GET /library?X-Plex-Token=[hidden]"
    assert c('POST /api/webhook/Zk3_secretTOKEN-xyz HTTP/1.1" 200') == 'POST /api/webhook/[hidden] HTTP/1.1" 200'
    assert c("Authorization: Bearer eyJhbGciOi.x.y") == "Authorization: Bearer [hidden]"
    assert c("api_key=abcdef1234 and apikey: 'zzzzzzzz9'") == "api_key=[hidden] and apikey: '[hidden]'"
    assert c("Built Horror Movies: 120 titles") == "Built Horror Movies: 120 titles"


def test_log_file_and_download(client):
    logs.setup()
    logging.getLogger("shelfwise").warning("hello from the test with tmdbsecret123456")
    for h in logging.getLogger().handlers:
        h.flush()
    r = client.get("/api/logs")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    text = r.text
    assert "hello from the test" in text and "tmdbsecret123456" not in text
    assert (logs.folder() / "shelfwise.log").exists()
