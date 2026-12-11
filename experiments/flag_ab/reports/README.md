# Redacted reports

Each timestamped directory contains:

- `report.html`: self contained report with counts, scores, and flag hashes.
- `summary.json`: machine readable summary.
- `manifest.json`: target, model, task, and control settings.

Raw agent workspaces are kept outside git under the experiment output
directory. Flag values are never written to the tracked report.
