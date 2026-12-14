"""Capture helpers: turn a recorded HAR into an ``api_replay`` adapter.

The heavy lifting lives here (stdlib only) so it can be reused by both the
DevTools HAR converter and the Playwright recorder, and unit-tested without a
browser.
"""
