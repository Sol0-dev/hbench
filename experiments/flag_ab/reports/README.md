# Redacted reports

Each timestamped directory contains the experiment report, its screenshot, and
the generated Markdown summary together:

- `report.html`: self contained dashboard or experiment report.
- `screenshot.png`: default viewport capture of that report.
- `summary.md`: the same aggregate as the dashboard, in Markdown.
- `manifest.json`: target, model, task, prompt, and control settings.

Raw agent workspaces are kept outside git under the experiment output
directory. The checked in demo is a synthetic mock run. Its flag values are
masked in the screenshot.
