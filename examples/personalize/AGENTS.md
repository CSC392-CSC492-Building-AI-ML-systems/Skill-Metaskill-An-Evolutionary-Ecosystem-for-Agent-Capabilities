# examples/personalize

Configs for `personalize` on the generalized test fixture
`tests/fixtures/personalize/deploy-helper/generalized`.

- `bob-config.json`: a valid config.
- `bad-config.json`: invalid on purpose (malformed email, a line break, an undeclared field).

`../personalize_demo.py` and `tests/test_personalize_demo.py` use both: keep them valid and
invalid respectively.
