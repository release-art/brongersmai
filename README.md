# brongersmai

Blood-python bridge: Python bindings for [Blood](https://github.com/anomalyco/blood). Nothing is usable yet; [PLAN.md](PLAN.md) says what is planned and what the spike showed.

## Development

Needs [pdm](https://pdm-project.org) and Python 3.11 or later.

```bash
pdm install
pdm run lint        # ruff check and format check, pyright strict
pdm run test        # pytest in parallel; 100% line and branch coverage
pdm run autoformat  # fix formatting
```

## Licence

[Apache-2.0](LICENSE).
