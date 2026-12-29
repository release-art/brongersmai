# brongersmai

Blood-python bridge: Python bindings for [Blood](https://github.com/anomalyco/blood). Nothing is usable yet; [PLAN.md](PLAN.md) says what is planned and what the spike showed.

## Tools for Blood

[tools/blood-cov](tools/blood-cov/README.md) measures line coverage of Blood code. It works on any Blood project.

[tools/blood-style](tools/blood-style/README.md) formats Blood code, and checks names against Blood's style guide. It works on any Blood project, but builds only inside a checkout of Blood.

## Development

Needs [pdm](https://pdm-project.org), Python 3.11 or later, and lldb (part of Xcode, or `apt install lldb`).

```bash
pdm install
bin/get-blood.sh    # the pinned Blood compiler and source, into .blood/ (about 200 MiB to download)
pdm run lint        # ruff check and format check, pyright strict, blood lint, blood-style
pdm run test        # pytest in parallel; 100% line and branch coverage
pdm run autoformat  # fix formatting, of Blood code too
```

## Licence

[Apache-2.0](LICENSE), except `tools/`, which is [MIT](tools/LICENSE) like Blood itself.
