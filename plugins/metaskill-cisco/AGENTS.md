# plugins/metaskill-cisco

An add-on whose only job is to make Hermes install Cisco's `cisco-ai-skill-scanner` (pinned in
`plugin.yaml` and `requirements.txt`), which `metaskill/evaluate/safety/cisco.py` then uses. See
[README.md](README.md).

- Keep the version pin in `plugin.yaml` and `requirements.txt` the same, and test that
  `hermes plugins enable metaskill-cisco` still installs it.
- `after-install.md` is shown by Hermes after install; keep it short and accurate.
- `tests/test_cisco_addon.py` covers this folder.
