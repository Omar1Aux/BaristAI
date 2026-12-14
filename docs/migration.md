# Moving from the university prototype to 2.0

## Credits

The original BaristAI team created the university Data Analytics & AI project. The repository records commits under Omar1Aux. The original documentation does not list a complete team roster or assign work to specific people. Preserve team attribution when presenting the project, and identify individual contributions only when confirmed.

This revision retains the idea of segment-aware extraction monitoring, demo scenarios 101–107, engineering targets, MQTT and browser streaming. Historical versions used several competing feature definitions and models. The updated code uses a shared analyzer and keeps predictive research separate from scoring. The evaluated feedback branches included changes to live evaluation but retained divergent process clocks. They were reviewed without wholesale merging.

## Breaking changes

| Earlier behavior | 2.0 behavior |
|---|---|
| Run from a hardcoded Windows path | Run from any checkout with uv or Docker Compose |
| Load the raw university dataset on startup | Load a [generated public fixture](../baristai/demo.py). Explicit local inputs use BARISTAI_SOURCE. |
| POST a global live reading or reset everyone's buffer | Use the [version 2 event contract](mqtt.md), a write token and a new session per shot. Reset affects only the view. |
| Use /history, /processes, /influx/live or /live/predict | Use the [process and session APIs](operations.md). Legacy aliases were retired. |
| Serve the latest reading only | Store ordered SQLite events and resume SSE by ID. Start a fresh DB for this version. |
| Run numbered training scripts and exchange pickle files | Profile with baristai.catalog and run the [standalone forecasting experiment](experiment.md). |
| Infer quality from every reading | Evaluate only complete contiguous brew windows. Heating, flushing, steam and idle do not produce new assessments. |

Keep historical InfluxDB files and pickles offline if retention is authorized. There is no automatic conversion or unpickling. Review the data owner's terms before migrating any measurements.

## Ownership boundary

Current source, old Git objects and forks have different retention lifecycles. Removing a file from the tip leaves earlier commits and other copies intact. The original history was preserved to retain attribution. If removal from historical copies is required, coordinate a separate history and access review with the repository and university owners. Avoid including private files or their hashes in contributions, logs and screenshots.
