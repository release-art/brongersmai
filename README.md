# brongersmai

Blood-python bridge: Python bindings for [Blood](https://github.com/anomalyco/blood). Nothing is usable yet; [PLAN.md](PLAN.md) says what is planned and what the spike showed.

## Tools for Blood

[tools/blood-cov](tools/blood-cov/README.md) measures line coverage of Blood code. It works on any Blood project.

## Development

Needs [pdm](https://pdm-project.org), Python 3.11 or later, and lldb (part of Xcode, or `apt install lldb`).

```bash
pdm install
bin/get-blood.sh    # the pinned Blood compiler, into .blood/ (about 135 MiB to download)
pdm run lint        # ruff check and format check, pyright strict
pdm run test        # pytest in parallel; 100% line and branch coverage
pdm run autoformat  # fix formatting
```

## Licence

[Apache-2.0](LICENSE), except `tools/`, which is [MIT](tools/LICENSE) like Blood itself.
