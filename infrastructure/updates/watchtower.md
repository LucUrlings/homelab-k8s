# Watchtower release proposals

[The scheduled workflow](../../.github/workflows/watchtower-update.yml) checks every six hours and maintains a single review PR against `main`. Its only release edit is to [the Watchtower Application](../../clusters/aether/watchtower.yaml). One chart digest selects the application and eBay compliance images. [Watchtower #247](https://github.com/Sublevate/Watchtower/pull/247) brings both promotions into the same workflow run. Other dependencies stay with Renovate.

## Enable proposals

1. Leave the Actions variable `WATCHTOWER_REQUIRED_COMMIT` unset to keep both triggers inactive.
2. Grant a fine-grained GitHub token access to **Sublevate/Watchtower only**, with **Actions read** and **Contents read**. Store it as the Actions repository secret `WATCHTOWER_RELEASE_TOKEN` in `LucUrlings/homelab-k8s`. The built-in token opens PRs in the homelab repository. Allow GitHub Actions to create pull requests in its settings.
3. After the required upstream PR has merged to main, use the full merge SHA as the minimum accepted revision. A local preview uses the existing GitHub CLI login and changes no files. Run it from the updated homelab repository root.

```bash
gh secret set WATCHTOWER_RELEASE_TOKEN --repo LucUrlings/homelab-k8s
```

```bash
(
  set -euo pipefail
  printf 'Merged Watchtower PR number? '
  read -r pr
  sha=$(gh pr view "$pr" --repo Sublevate/Watchtower --json state,baseRefName,mergeCommit |
    jq -er 'select(.state == "MERGED" and .baseRefName == "main") |
            .mergeCommit.oid | select(test("^[a-f0-9]{40}$"))')
  WATCHTOWER_REQUIRED_COMMIT="$sha" python3 -B infrastructure/updates/watchtower.py
)
```

4. When ready, enable scheduled PRs by setting the variable to that exact merge SHA. The default manual dispatch previews the diff. To allow a PR immediately, dispatch with `-f dry_run=false`.

```bash
(
  set -euo pipefail
  printf 'Required Watchtower merge SHA? '
  read -r sha
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || exit 1
  repo=LucUrlings/homelab-k8s
  gh variable set WATCHTOWER_REQUIRED_COMMIT --repo "$repo" --body "$sha"
  gh workflow run watchtower-update.yml --repo "$repo" --ref main -f dry_run=true
)
```

Deleting the variable disables future proposals. It leaves any existing PR open. Review or close that PR separately. The workflow never merges, runs migrations, syncs Argo CD or changes queue state.

## Verification and release review

- Select the newest successful main push by workflow run number among the latest 100. Require the previous pin and the required commit in its history. A complete new attempt can replace an older build of the same commit. A failed, cancelled or pending run cannot supply pins.
- Check the Git blob IDs of both publishing workflows and the chart packager at that exact commit. Require one complete attempt of `publish-container.yml` including its reusable compliance workflow. Verify the build, scan and smoke steps for both images and both architectures.
- Check the separate promotion logs for the two image digests and their full commit tags. Require the chart job to receive those exact image references and to report matching chart push and pull digests for the expected version.
- Only the chart digest and its revision comment change in later proposals. A Helm image override could silently retain an older image, so the verifier rejects overrides. A manual image-only publication cannot advance the chart.
- This relies on GitHub Actions and the reviewed upstream scripts. The upstream publications do not supply a Cosign verification step. The updater does not independently pull the private packages. Only validated release metadata goes into the PR. Job logs are read in memory.
- Missing or expired logs, partial reruns, changes to producer definitions and unrecognized Application layouts block updates. Review upstream changes before adjusting `PRODUCERS` and the expected job or log formats. To test offline, run `python3 -B -m unittest discover -s infrastructure/updates -v`.

Review the [migration and recovery procedure](../../applications/watchtower/README.md) for every proposal. Before crossing [Watchtower #244](https://github.com/Sublevate/Watchtower/pull/244), confirm a restorable backup and plan downtime for incompatible writers. That migration permanently removes Adverts and Type B data. Reverting an image cannot recover those rows. Check Kubernetes and controller health before a full manual sync. A full sync restores the configured replicas, including any scheduler, scraper, image worker or browser temporarily scaled down during recovery.
