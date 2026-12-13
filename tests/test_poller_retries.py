"""Poller transient-error retry tests (Google + Strava) — no network, no sleeping."""

import io
import urllib.error

import pytest

from sync import poller, retry, strava_poller


def _seq(*outcomes):
    """fn that returns/raises the given outcomes in order, counting calls."""
    calls = []

    def fn(*args):
        calls.append(args)
        out = outcomes[len(calls) - 1]
        if isinstance(out, BaseException):
            raise out
        return out
    return fn, calls


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(b"{}"))


def _run(fn, *args):
    slept = []
    return retry.with_retries(fn, *args, delays=(1, 2, 3), sleep=slept.append), slept


def test_503_then_success_is_retried():
    fn, calls = _seq((503, "unavailable"), (500, "oops"), (200, "ok"))
    result, slept = _run(fn, "tok", "/p")
    assert result == (200, "ok")
    assert len(calls) == 3 and calls[0] == ("tok", "/p")
    assert slept == [1, 2]


def test_persistent_503_returns_final_status_after_all_attempts():
    fn, calls = _seq(*[(503, "x")] * 4)
    result, slept = _run(fn)
    assert result == (503, "x")
    assert len(calls) == 4 and slept == [1, 2, 3]


@pytest.mark.parametrize("status", [200, 400, 401, 404, 429])
def test_non_retryable_status_returns_immediately(status):
    fn, calls = _seq((status, "b"))
    result, slept = _run(fn)
    assert result == (status, "b") and len(calls) == 1 and slept == []


def test_network_error_is_retried_then_reraised():
    err = urllib.error.URLError("Temporary failure in name resolution")
    fn, calls = _seq(TimeoutError("timed out"), (200, "ok"))
    assert _run(fn)[0] == (200, "ok")
    fn, calls = _seq(err, err, err, err)
    with pytest.raises(urllib.error.URLError):
        _run(fn)
    assert len(calls) == 4


def test_raised_http_error_retried_only_when_retryable():
    # token endpoint style: fn raises HTTPError and returns a plain value
    fn, calls = _seq(_http_error(503), "access-token")
    assert _run(fn)[0] == "access-token" and len(calls) == 2
    fn, calls = _seq(_http_error(400))
    with pytest.raises(urllib.error.HTTPError):
        _run(fn)
    assert len(calls) == 1


class _Stop(Exception):
    pass


_ENVS = {
    poller: ("GOOGLE", {"POLL_INTERVAL": "7200", "RETRY_INTERVAL": "900", "FAIL_AFTER": "2"}),
    strava_poller: ("STRAVA", {"STRAVA_POLL_INTERVAL": "7200", "STRAVA_RETRY_INTERVAL": "900",
                               "STRAVA_FAIL_AFTER": "2"}),
}


@pytest.mark.parametrize("mod", [poller, strava_poller], ids=["google", "strava"])
def test_main_alerts_only_after_consecutive_failures(mod, monkeypatch, tmp_path):
    """fail, fail, ok, fail: /fail only on the 2nd; quick retry after failures."""
    tok = tmp_path / "t.json"
    tok.write_text('{"refresh_token": "r"}')
    prefix, extra = _ENVS[mod]
    for k, v in {"HEALTH_RW_PW": "x", f"{prefix}_CLIENT_ID": "x",
                 f"{prefix}_CLIENT_SECRET": "x", f"{prefix}_TOKEN_PATH": str(tok),
                 **extra}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(mod, "load_dotenv", lambda: None)
    monkeypatch.setattr("sys.argv", ["poller"])

    class Conn:
        def close(self):
            pass
    monkeypatch.setattr(mod.db, "connect", Conn)

    outcomes = iter([mod.CycleAbort("503"), RuntimeError("boom"), None,
                     mod.CycleAbort("503")])

    def cycle(conn):
        out = next(outcomes)
        if out:
            raise out
    monkeypatch.setattr(mod, "run_cycle", cycle)
    pings, sleeps = [], []
    monkeypatch.setattr(mod, "ping_healthchecks", pings.append)

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) == 4:
            raise _Stop
    monkeypatch.setattr(mod.time, "sleep", sleep)

    with pytest.raises(_Stop):
        mod.main()
    assert pings == [False, True]          # 1st failure silent, 2nd alerts, then OK
    assert sleeps == [900, 900, 7200, 900]
