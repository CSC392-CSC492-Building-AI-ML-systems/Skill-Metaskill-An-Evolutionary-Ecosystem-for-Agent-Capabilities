# tests/laya_addon

Tests for `plugins/metaskill-laya`. `conftest.py` loads the add-on the way Hermes does (as
`hermes_plugins.<name>`, so it never shares a module name with metaskill). Tests marked `slow` run
the real model (about 840 MB, downloaded once) and are skipped unless `METASKILL_RUN_SLOW=1`.
