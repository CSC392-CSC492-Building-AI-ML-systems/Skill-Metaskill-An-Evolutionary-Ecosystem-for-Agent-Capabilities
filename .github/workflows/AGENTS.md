# .github/workflows

`pr-checks.yml` runs `python -m pytest` on every pull request, on Ubuntu (Python 3.12) and Windows
(Python 3.13, since the sandbox needs 3.13.4 or later there).

- The only installed dependency is `pytest`. A test needing more must skip without it, not fail.
- GitHub's Windows runners have no Linux containers, so Docker and live-Hermes tests skip here and
  are run by hand ([docs/evaluate/hermes_agent.md](../../docs/evaluate/hermes_agent.md) 5).
- The job token is read-only (`permissions: contents: read`); keep it so.
