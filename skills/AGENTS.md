# skills

Skills bundled with the main plugin. `guide/` is registered in `__init__.py` as `metaskill:guide`:
the model's step-by-step instructions for the `metaskill` tool.

- Keep the `description` in `guide/SKILL.md`'s frontmatter identical to `GUIDE_DESCRIPTION` in
  `__init__.py` (`tests/test_tool_routing.py` checks), and without a colon, which would break the YAML.
- Guidance about using the tool goes in the guide, not in `schemas.py`, which is sent every turn.
- Do not add files inside `guide/` other than what the skill uses: everything there is part of the
  skill.
