# Releasing

Nothing has been released yet. The version is the git tag, such as `v0.1.0`.

Before the first release:

- Post what is in [upstream-issues.md](upstream-issues.md).
- Create an environment called `release` in the repository's settings, for `v*` tags only and with a required approval.
- On [PyPI](https://pypi.org/manage/account/publishing/) and [Test PyPI](https://test.pypi.org/manage/account/publishing/), add a
  pending trusted publisher: project and repository `brongersmai`, owner `release-art`, workflow `release.yml`, environment
  `release`.
- Change what the README and the example's README say about PyPI and `--no-build-isolation`.

For each release:

1. CI and the Wheels workflow are green on `main`. Start Wheels by hand too, for its macOS job.
2. In `CHANGELOG.md`, move `[Unreleased]` to the new version and date. Say how to update for each break.
3. If Blood has changed: `install-blood.sh`, `COMMIT` in `bin/get-blood.sh`, `BLOOD_VERSION` in `_build.py`, and
   `THIRD-PARTY-LICENSES.txt`, which a test compares with Blood's own files.
4. Tag the commit on `main` and push the tag. [release.yml](../.github/workflows/release.yml) runs all checks again, and then publishes
   to Test PyPI and PyPI.
