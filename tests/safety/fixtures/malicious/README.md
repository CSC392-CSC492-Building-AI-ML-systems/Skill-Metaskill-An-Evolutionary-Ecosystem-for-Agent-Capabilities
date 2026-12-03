# Malicious-skill fixtures

Small, hand-written, **inert** skills for checking what the static safety tier catches.
Every URL uses `example.invalid` or the reserved `203.0.113.0/24` range, so nothing here can
reach a real host. Do not point a real agent at this folder.

`manifest.json` records, per skill: whether it is `malicious` or a `benign` twin, its attack
category, the rules our own checks (`safety/checks.py`) are expected to raise, and whether
Cisco's static scan flags it at MEDIUM or above (recorded with scanner 2.1.0 and 2.2.1, which
agree on every skill here).

Known gaps, on purpose: `skill-updater` and `browser-data-export` are caught by neither tool
(prose-only attacks). They are the cases the LLM review is meant to cover. If a change makes
one of them detected, update the manifest.
