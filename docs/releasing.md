# Releasing

`scripts/release.sh` does the mechanical part and stops at the first failed check. It needs `gh` signed in as `empul-dev`.

1. Merge the features into a branch `release/X.Y.Z` from `origin/main`. Describe the changes in `CHANGELOG.md` under `## Unreleased`.
2. Push the branch and open its pull request.
3. `scripts/release.sh rc X.Y.Z 1` sets the version, waits for the checks and builds the image `X.Y.Z-rc.1`. `latest` stays where it is.
4. Give the user the image and a short list of what to look at on their own server. Fix what they find and repeat step 3 with the next number.
5. **Wait for the user's OK.** The next step publishes the version to everyone.
6. Write the release notes to a file outside the repository, in the style of the last release (`gh release view`).
7. `scripts/release.sh final X.Y.Z notes.md` sets the version and the changelog heading, merges the pull request, tags `main`, builds the image and publishes the release. After a failure it can be run again and continues where it stopped.
8. Remind the user to change their server from the test image back to `latest`.

Both commands wait several minutes for GitHub, so run them in the background.
