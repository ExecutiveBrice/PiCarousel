from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from conftest import image_bytes
from picarousel.app import create_app
from picarousel.config import Settings
from picarousel.models import EntryInput, PriorityInput


def add_images(client, colors=("red", "green", "blue")):
    response = client.post("/api/v1/media", files=[
        ("files", (f"{color}.png", image_bytes(color=color))) for color in colors
    ])
    assert response.status_code == 201, response.text
    return [item["id"] for item in response.json()]


def create_playlist(client, name, items, **options):
    response = client.post("/api/v1/playlists", json={
        "name": name, "items": items, **options,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def active(client, playlist_id):
    response = client.post(f"/api/v1/playlists/{playlist_id}/activate")
    assert response.status_code == 200, response.text
    return response.json()


def state(client):
    response = client.get("/api/v1/player/state")
    assert response.status_code == 200, response.text
    return response.json()


def command(client, action):
    response = client.post(f"/api/v1/player/commands/{action}")
    assert response.status_code == 200, response.text
    return response.json()


def test_framing_is_saved_per_playlist_entry_and_returned_for_playback(client):
    first, second = add_images(client, ("red", "green"))
    items = [
        {"media_id": first, "fit": "cover", "display_format": "4:5"},
        {"media_id": second, "fit": "stretch", "display_format": "16:9"},
    ]
    playlist_id = create_playlist(client, "Formats", items)

    def framing(entries):
        return [(entry["fit"], entry["display_format"]) for entry in entries]

    expected = [("cover", "4:5"), ("stretch", "16:9")]
    current = active(client, playlist_id)
    assert framing([current["media"], current["next_media"]]) == expected
    assert framing(current["queue"]) == expected
    assert framing(client.get("/api/v1/playlist").json()["items"]) == expected

    url = f"/api/v1/playlists/{playlist_id}"
    reordered = {"name": "Formats", "items": [{"media_id": second}, {"media_id": first}]}
    updated = client.put(url, json=reordered)
    assert updated.status_code == 200
    assert framing(updated.json()["items"]) == expected[::-1]
    invalid = [{**items[0], "display_format": "8:3"}]
    assert client.put(url, json={**reordered, "items": invalid}).status_code == 422
    assert framing(client.get(url).json()["items"]) == expected[::-1]


def test_playlist_crud_replaces_in_order_and_changes_active(client):
    ids = add_images(client)
    morning = create_playlist(client, "Matin", [{"media_id": ids[0]}])
    evening = create_playlist(client, "Soir", [{"media_id": ids[1]}])
    definition = {"name": "Après-midi", "transition": "fade", "items": [
        {"media_id": ids[2], "duration_seconds": 2.5},
        {"media_id": ids[0]},
    ]}
    updated = client.put(f"/api/v1/playlists/{morning}", json=definition)
    assert updated.status_code == 200 and updated.json()["transition"] == "fade"
    assert updated.json() == client.get(f"/api/v1/playlists/{morning}").json()
    assert [item["media_id"] for item in updated.json()["items"]] == [ids[2], ids[0]]
    assert client.get("/api/v1/playlist").json() == {"items": []}
    current = active(client, morning)
    assert current["media"]["id"] == ids[2]
    assert current["duration_seconds"] == 2.5 and current["transition"] == "fade"
    assert [item["id"] for item in client.get("/api/v1/playlist").json()["items"]] == [ids[2], ids[0]]
    summaries = client.get("/api/v1/playlists").json()
    assert [item["id"] for item in summaries if item["active"]] == [morning]
    assert client.delete(f"/api/v1/playlists/{morning}").status_code == 409
    active(client, evening)
    assert client.delete(f"/api/v1/playlists/{morning}").status_code == 204
    assert client.get(f"/api/v1/playlists/{morning}").status_code == 404
    assert len(client.get("/api/v1/media").json()) == 3


def test_playlist_missing_invalid_or_duplicate_resources(client):
    item, = add_images(client, ("red",))
    playlist_id = create_playlist(client, "Magasin", [{"media_id": item}])
    assert client.post("/api/v1/playlists", json={"name": "magasin"}).status_code == 409
    assert client.post("/api/v1/playlists/999/activate").status_code == 404
    assert client.delete("/api/v1/playlists/999").status_code == 404
    invalid_media = {"name": "Renommée", "items": [{"media_id": 999}]}
    rejected = client.put(f"/api/v1/playlists/{playlist_id}", json=invalid_media)
    assert rejected.status_code == 404
    original = client.get(f"/api/v1/playlists/{playlist_id}").json()
    assert original["name"] == "Magasin" and original["items"][0]["media_id"] == item
    assert client.post("/api/v1/playlists", json={
        "name": "Doublon", "items": [{"media_id": item}, {"media_id": item}],
    }).status_code == 422
    assert client.post("/api/v1/playlists", json={"name": "X", "mode": "bad"}).status_code == 422
    assert client.post("/api/v1/playlists", json={"name": "X", "transition": "bad"}).status_code == 422


@pytest.mark.parametrize("options", [
    {"duration_seconds": 0}, {"duration_seconds": 86401}, {"duration_seconds": float("inf")},
    {"starts_at": "2026-11-25T10:00:00"},
    {"starts_at": "2026-11-25T10:00:01Z", "ends_at": "2026-11-25T10:00:00Z"},
])
def test_entry_validates_duration_and_dates(options):
    with pytest.raises(ValidationError):
        EntryInput(media_id=1, **options)


def test_entry_normalizes_offsets_and_priority_limits():
    item = EntryInput(media_id=5, starts_at="2026-11-25T11:00:00+01:00", ends_at="2026-11-25T10:00:01Z")
    assert item.starts_at == datetime(2026, 11, 25, 10, tzinfo=UTC)
    with pytest.raises(ValidationError):
        PriorityInput(media_id=1, duration_seconds=-10)


def test_schedule_filters_disabled_entries_and_applies_inclusive_start_exclusive_end(client, monkeypatch):
    earlier, later, disabled = add_images(client)
    point = datetime(2026, 11, 25, 10, tzinfo=UTC)
    clock = [point - timedelta(seconds=1)]
    monkeypatch.setattr(client.app.state.playback, "clock", lambda: clock[0])
    playlist_id = create_playlist(client, "Plages horaires", [
        {"media_id": earlier, "ends_at": "2026-11-25T11:00:00+01:00"},
        {"media_id": later, "starts_at": "2026-11-25T10:00:00Z", "duration_seconds": 1.25},
        {"media_id": disabled, "enabled": False},
    ])
    initial = active(client, playlist_id)
    assert initial["media"]["id"] == earlier and initial["duration_seconds"] == 8
    assert initial["refresh_at"] == "2026-11-25T10:00:00Z"
    clock[0] = point
    current = state(client)
    assert current["media"]["id"] == later and current["duration_seconds"] == 1.25
    assert current["playback_id"] != initial["playback_id"]
    assert current["refresh_at"] is None
    assert [item["id"] for item in client.get("/api/v1/playlist").json()["items"]] == [later]


def test_transport_play_pause_resume_next_and_previous(client):
    first, second, third = add_images(client)
    playlist_id = create_playlist(client, "Boucle", [
        {"media_id": item} for item in (first, second, third)
    ])
    assert state(client)["status"] == "idle"
    current = active(client, playlist_id)
    paused = command(client, "pause")
    assert paused["status"] == "paused" and paused["playback_id"] == current["playback_id"]
    assert command(client, "resume")["status"] == "playing"
    assert command(client, "previous")["media"]["id"] == third
    assert command(client, "next")["media"]["id"] == first
    assert command(client, "next")["media"]["id"] == second
    assert command(client, "play")["media"]["id"] == first
    assert client.post("/api/v1/player/commands/bad").status_code == 422


def test_shuffle_visits_each_item_and_supports_previous(client, monkeypatch):
    ids = add_images(client, ("red", "green", "blue", "yellow"))
    monkeypatch.setattr("picarousel.playback.secrets.randbits", lambda _: 0)
    playlist_id = create_playlist(client, "Aléatoire", [
        {"media_id": item} for item in ids
    ], mode="shuffle")
    initial = active(client, playlist_id)
    visited = [initial["media"]["id"]] + [
        command(client, "next")["media"]["id"] for _ in range(3)
    ]
    assert initial["mode"] == "shuffle"
    assert set(visited) == set(ids) and visited != ids
    assert command(client, "next")["media"]["id"] == visited[0]
    assert command(client, "previous")["media"]["id"] == visited[-1]


def test_priority_can_replace_itself_and_restores_paused_cursor(kiosk_client):
    client = kiosk_client
    first, second, priority, replacement = add_images(client, ("red", "green", "blue", "yellow"))
    playlist_id = create_playlist(client, "Boucle", [
        {"media_id": item} for item in (first, second)
    ])
    active(client, playlist_id)
    command(client, "next")
    command(client, "pause")
    first_priority = client.post("/api/v1/player/priority", json={
        "media_id": priority, "duration_seconds": 3,
    }).json()
    assert first_priority["source"] == "priority" and first_priority["status"] == "playing"
    assert first_priority["media"]["id"] == priority and first_priority["duration_seconds"] == 3
    latest = client.post("/api/v1/player/priority", json={"media_id": replacement}).json()
    assert latest["media"]["id"] == replacement
    headers = {"X-PiCarousel-Kiosk": "1"}
    stale = client.post("/api/v1/kiosk/advance", headers=headers, json={"playback_id": first_priority["playback_id"]})
    assert stale.status_code == 409
    result = client.post("/api/v1/kiosk/advance", headers=headers, json={"playback_id": latest["playback_id"]})
    assert result.status_code == 200, result.text
    result = result.json()
    assert (result["source"], result["status"], result["media"]["id"]) == ("playlist", "paused", second)
    assert client.post("/api/v1/player/commands/finish-priority").status_code == 409
    assert client.post("/api/v1/player/priority", json={"media_id": 999}).status_code == 404


def test_kiosk_auto_advance_video_without_duration_and_refuses_paused_or_stale_token(kiosk_client, mp4_bytes):
    client = kiosk_client
    video = client.post("/api/v1/media", files={"files": ("video.mp4", mp4_bytes)}).json()[0]["id"]
    image, = add_images(client, ("red",))
    playlist_id = create_playlist(client, "Boucle", [{"media_id": video}, {"media_id": image}])
    initial = active(client, playlist_id)
    assert initial["duration_seconds"] is None
    payload, headers = {"playback_id": initial["playback_id"]}, {"X-PiCarousel-Kiosk": "1"}
    command(client, "pause")
    assert client.post("/api/v1/kiosk/advance", json=payload, headers=headers).status_code == 409
    command(client, "resume")
    assert client.post("/api/v1/kiosk/advance", json=payload, headers=headers).json()["media"]["id"] == image
    assert client.post("/api/v1/kiosk/advance", json=payload, headers=headers).status_code == 409


def test_transport_and_active_playlist_survive_restart(data_dir):
    settings = Settings(data_dir=data_dir)
    with TestClient(create_app(settings)) as client:
        media_id, = add_images(client, ("red",))
        playlist_id = create_playlist(client, "Persistante", [{"media_id": media_id}])
        active(client, playlist_id)
        stopped = command(client, "pause")
    with TestClient(create_app(settings)) as client:
        assert state(client) == stopped


def test_presentation_updates_keep_live_token_until_boundary(kiosk_client):
    client = kiosk_client
    first, second, third = add_images(client)
    playlist_id = create_playlist(client, "Écran", [{"media_id": first}, {"media_id": second}])
    before = active(client, playlist_id)
    response = client.put(f"/api/v1/playlists/{playlist_id}", json={
        "name": "Écran", "transition": "slide", "fit": "stretch", "background": "#123456", "audio": True,
        "items": [{"media_id": third}, {"media_id": first}, {"media_id": second, "duration_seconds": 5}],
    })
    assert response.status_code == 200, response.text
    pending = client.get("/api/v1/kiosk/state").json()
    assert pending["playback_id"] == before["playback_id"]
    assert pending["command_revision"] == before["command_revision"]
    assert [entry["id"] for entry in pending["queue"]] == [third, first, second]
    assert pending["next_media"]["id"] == second
    result = client.post("/api/v1/kiosk/advance", headers={"X-PiCarousel-Kiosk": "1"},
                         json={"playback_id": before["playback_id"]}).json()
    assert result["media"]["id"] == second and result["duration_seconds"] == 5
    assert (result["transition"], result["fit"], result["background"], result["audio"]) == (
        "slide", "stretch", "#123456", True,
    )
    assert command(client, "next")["command_revision"] > result["command_revision"]


def test_playlist_activation_can_be_deferred_or_immediate(client):
    first, second, _ = add_images(client)
    a = create_playlist(client, "Premier", [{"media_id": first}])
    b = create_playlist(client, "Second", [{"media_id": second}])
    initial = active(client, a)
    deferred = active(client, b)
    assert deferred["media"]["id"] == second
    assert deferred["playback_id"] != initial["playback_id"]
    assert deferred["command_revision"] == initial["command_revision"]
    response = client.post(f"/api/v1/playlists/{a}/activate?immediate=true")
    assert response.json()["command_revision"] > deferred["command_revision"]


@pytest.mark.parametrize("settings", [{"fit": "fill"}, {"background": "url(https://example.test)"}])
def test_playlist_validates_presentation(client, settings):
    assert client.post("/api/v1/playlists", json={"name": "Écran", **settings}).status_code == 422
