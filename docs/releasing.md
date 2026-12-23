# Releasing

`scripts/release.sh` publishes test versions and releases. It stops at the first check that fails. You need `uv` and write access to the repository, with `gh` signed in as `empul-dev`.

## Prepare the branch

1. Create `release/X.Y.Z` from `origin/main` and merge the features into it.
2. Describe the changes in `CHANGELOG.md` under `## Unreleased`.
3. Push the branch and open a pull request.

## Build a test version

```bash
scripts/release.sh rc X.Y.Z 1
```

The script sets the version, waits for the tests and builds the image `X.Y.Z-rc.1`. Users of `latest` do not get it.

Run the image on a real server and check what has changed. If something needs a fix, push it to the branch and build `rc X.Y.Z 2`.

## Publish the release

The maintainer decides when the test version is ready. The next command gives the release to everyone who uses `latest`.

Write the release notes to a file outside the repository. `gh release view` shows the last ones as an example. Then run:

```bash
scripts/release.sh final X.Y.Z path/to/notes.md
```

The script sets the version and the changelog heading and merges the pull request. It then tags `main`, builds the image and publishes the release on GitHub. If it stops, fix the cause and run the same command again. It skips the steps that are already done.

Afterwards, change the test server back from the `rc` image to `latest`.
