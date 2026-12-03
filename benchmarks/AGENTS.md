# benchmarks

Measurements of the detectors and scorers on labelled samples. Not run by CI or the test suite,
and not imported by the plugin.

| Folder | Measures |
|---|---|
| `pii_compare/` | `generalize`'s regex layer against other PII detectors on a labelled corpus |
| `config_separation/` | Config Cleanliness' Separation scorer on labelled public skills, with a real judge |

- Results that the docs quote (for example in `docs/generalize-report.md`) come from here. If you
  change a detector or scorer, rerun the benchmark and update the quoted numbers.
- Some benchmarks call real models or download from GitHub: read the folder's README before
  running one.
