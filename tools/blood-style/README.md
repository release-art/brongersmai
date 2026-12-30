# blood-style

Style checks for [Blood](https://github.com/anomalyco/blood) code: the naming rules in Blood's own [style guide](https://github.com/anomalyco/blood/blob/v0.0.26/docs/style.md) that `blood lint` doesn't check.

```bash
blood-style check src tests/sample.blood
```

```text
src/shapes.blood:12:8: getter: `get_area` is a getter, so it is `area`
```

It takes files and folders, and exits with 0 if all is well, 1 if there are findings, and 2 if it can't run.

## Rules

| Rule | Checks | Section of the guide |
|---|---|---|
| `type-case` | Types, traits, services, layers and variants are `UpperCamel` | 2 |
| `function-case` | Functions are `snake_case` | 2 |
| `field-case` | Fields are `snake_case` | 2 |
| `constant-case` | Constants are `SCREAMING_SNAKE_CASE` | 2 |
| `file-name` | Files are `snake_case` | 2 |
| `test-file-name` | A file of tests is `*_tests.blood`, not `_test` or `_spec` | 2 |
| `test-title` | A test's title is a sentence, so more than one word | 1 |
| `getter` | A function that takes only its receiver isn't called `get_*` | 4 |
| `repeated-namespace` | A function or constant doesn't repeat its namespace: `csv.parse_row`, not `csv.parse_csv_row` | 1 |

`syntax` reports a file that Blood's parser refuses. For types that repeat their namespace, abbreviations such as `Opts` and other words the guide bans, turn on `blood lint`'s own rules with `{"lexicon": true}` in `blood-lint.json`.

## Building

It uses the parser of Blood's compiler, which Blood allows only inside its own repository. So copy this folder's `.blood` files into `apps/blood-style` of a Blood checkout, and run `blood build apps/blood-style` there. In this repository, `bin/build-blood-style.sh` does that. Tested with Blood 0.0.26.

## Licence

[MIT](../LICENSE), like Blood.
