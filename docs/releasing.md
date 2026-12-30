# Releasing

Nothing has been released yet. The version is the git tag, such as `v0.1.0`.

Before the first release:

- Make the repository public, and post what is in [upstream-issues.md](upstream-issues.md).
- Register `brongersmai` on PyPI, with this repository as a trusted publisher.
- Change what the README and the example's README say about PyPI and `--no-build-isolation`.

For each release:

1. CI and the Wheels workflow are green on `main`. Start Wheels by hand too, for its macOS job.
2. In `CHANGELOG.md`, move `[Unreleased]` to the new version and date. Say how to update for each break.
3. If Blood has changed: `install-blood.sh`, `COMMIT` in `bin/get-blood.sh`, `BLOOD_VERSION` in `_build.py`, and
   `THIRD-PARTY-LICENSES.txt`, which a test compares with Blood's own files.
4. Tag it, push the tag, and publish the `package` artifact of the tag's Wheels run.
