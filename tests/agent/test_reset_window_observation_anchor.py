"""A reset window is read at the moment the failure was observed, not when it was classified.

The first API call in a process pays plugin discovery before the classifier sees the failure, so
a wait stamped after that drift is longer than the provider's real window — and a window that
expires during the drift reads as "no window at all". Both readings are wrong in the same
direction: the wait is anchored to the observation instant.
"""

from __future__ import annotations

import time

import pytest

from agent.provider_error_resets import body_reset


class _DriftingClock:
    """A clock whose first reading is the observation, later readings are late."""

    def __init__(self, base: float, drift: float = 120.0) -> None:
        self.base = base
        self.drift = drift
        self.calls = 0

    def time(self) -> float:
        self.calls += 1
        return self.base if self.calls == 1 else self.base + self.drift


def _rate_limited(reset_at: float) -> Exception:
    error = Exception("HTTP 429: rate limit exceeded")
    error.body = {"error": {"message": "rate limit exceeded", "reset_at": reset_at}}
    error.status_code = 429
    return error


def test_body_reset_reads_an_absolute_window_against_the_given_instant():
    base = 1_900_000_000.0
    assert body_reset({"reset_at": base + 60}, now=base) == (base + 60, 60.0)
    # The same window read 120s later has expired: the caller decides, not the clock.
    assert body_reset({"reset_at": base + 60}, now=base + 120) is None


def test_body_reset_relative_window_is_anchored_to_the_given_instant():
    base = 1_900_000_000.0
    raw, seconds = body_reset({"resets_in_seconds": 756}, now=base)
    assert raw == base + 756
    assert seconds == 756


def test_classified_reset_window_is_anchored_to_the_observation_instant(monkeypatch):
    base = 1_900_000_000.0
    clock = _DriftingClock(base)
    monkeypatch.setattr("agent.error_classifier.time", clock)

    from agent.error_classifier import classify_api_error

    verdict = classify_api_error(_rate_limited(base + 60))

    # The window was still open when the failure was observed, so it is reported — and it is
    # reported as the observation instant plus the provider's window, not the drifted clock.
    assert verdict.error_context["reset_at"] == pytest.approx(base + 60)
    assert clock.calls == 1, "the classifier must not re-read the clock for a reset window"


def test_default_now_still_reads_the_wall_clock():
    payload = {"resets_in_seconds": 60}
    raw, seconds = body_reset(payload)
    assert seconds == 60
    assert raw == pytest.approx(time.time() + 60, abs=5)
    # keep_expired still overrides the expiry test.
    assert body_reset({"reset_at": 1}, keep_expired=True, now=2_000_000_000.0) is not None


def test_observed_at_defaults_to_the_wall_clock_when_unset():
    from agent.error_classifier import _Ctx

    ctx = _Ctx(error=Exception("boom"), status_code=500, body={}, msg="boom",
               provider="custom", model="test/model", approx_tokens=0,
               context_length=0, num_messages=0)
    assert ctx.now() == pytest.approx(time.time(), abs=5)
    ctx.observed_at = 123.0
    assert ctx.now() == 123.0
