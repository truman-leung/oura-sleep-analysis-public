import time

import httpx
import pytest
import respx

BASE = "https://api.ouraring.com/v2/usercollection/"
SANDBOX = "https://api.ouraring.com/v2/sandbox/usercollection/"
TOKEN_URL = "https://api.ouraring.com/oauth/token"


@pytest.fixture(autouse=True)
def signed_in():
    from oura_mcp import config
    config.save_json("credentials.json", {"client_id": "cid", "client_secret": "sec"})
    config.save_json("token.json", {"access_token": "A1", "refresh_token": "R1", "expires_at": time.time() + 99999})


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    from oura_mcp import client
    monkeypatch.setattr(client.time, "sleep", lambda s: None)


@respx.mock
def test_pagination_joins_pages_and_sends_headers():
    from oura_mcp import client
    route = respx.get(BASE + "sleep").mock(side_effect=[
        httpx.Response(200, json={"data": [{"id": 1}], "next_token": "T"}),
        httpx.Response(200, json={"data": [{"id": 2}], "next_token": None}),
    ])
    out = client.fetch("sleep", "2021-02-02", "2021-02-08")
    assert [r["id"] for r in out] == [1, 2]
    first, second = route.calls[0].request, route.calls[1].request
    assert first.url.params["start_date"] == "2021-02-02" and first.url.params["end_date"] == "2021-02-09"
    assert second.url.params["next_token"] == "T"
    assert first.headers["authorization"] == "Bearer A1"
    assert first.headers["user-agent"] == "oura-mcp-local/0.1"


@respx.mock
def test_heartrate_chunks_70_days_into_3_requests():
    from oura_mcp import client
    route = respx.get(BASE + "heartrate").mock(return_value=httpx.Response(200, json={"data": [{"bpm": 60}], "next_token": None}))
    out = client.fetch("heartrate", "2020-11-03", "2021-01-11")
    assert route.call_count == 3 and len(out) == 3
    p = route.calls[0].request.url.params
    assert p["start_datetime"] == "2020-11-03T00:00:00" and "start_date" not in p


@respx.mock
def test_401_refreshes_once_and_retries():
    from oura_mcp import client
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "A2", "refresh_token": "R2", "expires_in": 99999}))
    route = respx.get(BASE + "sleep").mock(side_effect=[
        httpx.Response(401, json={"detail": "expired"}),
        httpx.Response(200, json={"data": [{"id": 1}], "next_token": None}),
    ])
    assert len(client.fetch("sleep", "2021-02-02", "2021-02-03")) == 1
    assert route.calls[1].request.headers["authorization"] == "Bearer A2"


@respx.mock
def test_429_honors_retry_after(monkeypatch):
    from oura_mcp import client
    slept = []
    monkeypatch.setattr(client.time, "sleep", lambda s: slept.append(s))
    respx.get(BASE + "sleep").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json={"data": [], "next_token": None}),
    ])
    assert client.fetch("sleep", "2021-02-02", "2021-02-03") == []
    assert slept == [7]


@respx.mock
def test_429_gives_up_after_3_retries():
    from oura_mcp import client
    respx.get(BASE + "sleep").mock(return_value=httpx.Response(429, headers={"Retry-After": "1"}))
    with pytest.raises(client.OuraAPIError) as e:
        client.fetch("sleep", "2021-02-02", "2021-02-03")
    assert e.value.status == 429


@respx.mock
def test_403_message_names_membership_and_scope():
    from oura_mcp import client
    respx.get(BASE + "daily_spo2").mock(return_value=httpx.Response(403, json={"detail": "Forbidden"}))
    with pytest.raises(client.OuraAPIError) as e:
        client.fetch("daily_spo2", "2021-02-02", "2021-02-03")
    msg = str(e.value).lower()
    assert e.value.status == 403 and "membership" in msg and "scope" in msg


def test_unknown_endpoint_raises():
    from oura_mcp import client
    with pytest.raises(ValueError):
        client.fetch("bogus", "2021-02-02", "2021-02-03")


@respx.mock
def test_personal_info_returns_dict_without_dates():
    from oura_mcp import client
    route = respx.get(BASE + "personal_info").mock(return_value=httpx.Response(200, json={"id": "u1", "age": 30}))
    assert client.fetch("personal_info") == {"id": "u1", "age": 30}
    assert "start_date" not in route.calls[0].request.url.params


@respx.mock
def test_sandbox_uses_sandbox_base():
    from oura_mcp import client
    route = respx.get(SANDBOX + "sleep").mock(return_value=httpx.Response(200, json={"data": [{"id": 9}], "next_token": None}))
    assert client.fetch("sleep", "2021-02-02", "2021-02-03", sandbox=True) == [{"id": 9}]
    assert route.call_count == 1


def test_date_endpoint_requires_dates():
    from oura_mcp import client
    with pytest.raises(ValueError):
        client.fetch("sleep")


@respx.mock
def test_date_endpoints_make_end_date_inclusive_and_trim_overshoot():
    from oura_mcp import client
    route = respx.get(BASE + "sleep").mock(return_value=httpx.Response(200, json={"data": [
        {"day": "2021-02-07"}, {"day": "2021-02-08"}, {"day": "2021-02-09"}], "next_token": None}))
    out = client.fetch("sleep", "2021-02-07", "2021-02-08")
    assert route.calls[0].request.url.params["end_date"] == "2021-02-09"
    assert [r["day"] for r in out] == ["2021-02-07", "2021-02-08"]


@respx.mock
def test_inclusive_trim_uses_start_day_for_tags():
    from oura_mcp import client
    respx.get(BASE + "enhanced_tag").mock(return_value=httpx.Response(200, json={"data": [
        {"start_day": "2021-02-08"}, {"start_day": "2021-02-09"}], "next_token": None}))
    out = client.fetch("enhanced_tag", "2021-02-08", "2021-02-08")
    assert out == [{"start_day": "2021-02-08"}]


@respx.mock
def test_transient_5xx_retries_with_backoff_then_succeeds(monkeypatch):
    from oura_mcp import client
    slept = []
    monkeypatch.setattr(client.time, "sleep", lambda s: slept.append(s))
    route = respx.get(BASE + "sleep").mock(side_effect=[
        httpx.Response(503), httpx.Response(502),
        httpx.Response(200, json={"data": [{"id": 1, "day": "2021-02-02"}], "next_token": None})])
    assert len(client.fetch("sleep", "2021-02-02", "2021-02-03")) == 1
    assert route.call_count == 3 and slept == [1.0, 2.0]


@respx.mock
def test_persistent_5xx_raises_oura_api_error():
    from oura_mcp import client
    respx.get(BASE + "sleep").mock(return_value=httpx.Response(500, text="boom"))
    with pytest.raises(client.OuraAPIError) as e:
        client.fetch("sleep", "2021-02-02", "2021-02-03")
    assert e.value.status == 500


@respx.mock
def test_network_error_is_wrapped_with_status_0():
    from oura_mcp import client
    route = respx.get(BASE + "sleep").mock(side_effect=httpx.ConnectTimeout("timed out"))
    with pytest.raises(client.OuraAPIError) as e:
        client.fetch("sleep", "2021-02-02", "2021-02-03")
    assert e.value.status == 0 and route.call_count == client.MAX_TRANSIENT_RETRIES + 1


@respx.mock
def test_network_error_recovers_on_retry():
    from oura_mcp import client
    respx.get(BASE + "sleep").mock(side_effect=[
        httpx.ConnectError("reset"), httpx.Response(200, json={"data": [], "next_token": None})])
    assert client.fetch("sleep", "2021-02-02", "2021-02-03") == []


@pytest.mark.parametrize("value,expected", [
    ("2", 2.0), ("1.5", 1.5), ("9999", 60.0), ("-3", 0.0), ("nonsense", 5.0), (None, 5.0),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),  # HTTP-date in the past
])
def test_retry_after_parsing_is_safe_and_capped(value, expected):
    from oura_mcp import client
    assert client.retry_after_seconds(value) == pytest.approx(expected)


def test_retry_after_future_http_date_is_capped():
    from email.utils import format_datetime
    from datetime import datetime, timedelta, timezone
    from oura_mcp import client
    later = format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)
    assert client.retry_after_seconds(later) == 60.0


@respx.mock
def test_429_with_http_date_retry_after_does_not_crash(monkeypatch):
    from oura_mcp import client
    slept = []
    monkeypatch.setattr(client.time, "sleep", lambda s: slept.append(s))
    respx.get(BASE + "sleep").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}),
        httpx.Response(200, json={"data": [], "next_token": None})])
    assert client.fetch("sleep", "2021-02-02", "2021-02-03") == []
    assert slept == [0.0]


@respx.mock
def test_fetch_reuses_one_http_client_across_chunks(monkeypatch):
    from oura_mcp import client
    made = []
    real = httpx.Client

    def counting(*a, **k):
        made.append(1)
        return real(*a, **k)

    monkeypatch.setattr(client.httpx, "Client", counting)
    respx.get(BASE + "heartrate").mock(return_value=httpx.Response(200, json={"data": [], "next_token": None}))
    client.fetch("heartrate", "2020-12-03", "2021-02-10")  # 3 chunks
    assert len(made) == 1


@respx.mock
def test_tag_endpoints_overrequest_two_days_for_evening_tags():
    # Oura filters tags by UTC date: a tag logged at 22:44 at UTC-5 on the end day has a UTC date one day
    # later and is missed with end_date = end + 1. Request end + 2 and trim by start_day.
    from oura_mcp import client
    route = respx.get(BASE + "enhanced_tag").mock(return_value=httpx.Response(200, json={"data": [
        {"start_day": "2021-02-08", "start_time": "2021-02-08T22:44:00-05:00"},
        {"start_day": "2021-02-09", "start_time": "2021-02-09T09:00:00-05:00"}], "next_token": None}))
    out = client.fetch("enhanced_tag", "2021-02-07", "2021-02-08")
    assert route.calls[0].request.url.params["end_date"] == "2021-02-10"
    assert [r["start_day"] for r in out] == ["2021-02-08"]


@respx.mock
@pytest.mark.parametrize("reply", [{"text": "<html>maintenance</html>"}, {"text": ""}, {"json": [1]}])
def test_200_with_unusable_body_raises_oura_api_error(reply):
    from oura_mcp import client
    respx.get(BASE + "sleep").mock(return_value=httpx.Response(200, **reply))
    with pytest.raises(client.OuraAPIError) as e:
        client.fetch("sleep", "2021-02-02", "2021-02-03")
    assert e.value.status == 200
