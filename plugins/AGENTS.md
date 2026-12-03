# plugins

Optional add-ons, each its own Hermes plugin installed separately with
`hermes plugins install <repo>#plugins/<name>`. The main plugin must work without them.

| Add-on | Adds |
|---|---|
| `metaskill-cisco/` | Cisco's skill scanner to evaluate's Safety score |
| `metaskill-laya/` | A local PII model to generalize |

- An add-on's heavy dependencies go in its own `requirements.txt` / `plugin.yaml`, never in the
  root `plugin.yaml`.
- The main plugin finds an add-on at run time (for detectors, `metaskill/generalize/extras.py`)
  and imports nothing from here at load time.
