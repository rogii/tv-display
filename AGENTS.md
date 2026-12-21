<!-- Copyright (C) 2026 Jonas Brehmer -->

# TV display repository instructions

Write source text, documentation, and comments in English. Follow the existing project structure and preserve behavior outside the requested change.

## Device testing and releases

Read `DEPLOYMENT.local.md` when it is present for the designated test TV and local access details. Check the live device, repository, and release state before acting because local configuration and installed versions can change.

For deployable changes, use this sequence before a production release:

1. Run the relevant automated checks and test the candidate on the designated single TV instance. Exercise the changed behavior through its normal entry point and verify the HDMI output when playback or appearance is affected. Preserve the device's layout, media, calendar subscriptions, credentials, and network configuration. Use temporary test data with a reliable restoration path when a test would alter the display, and confirm restoration. Report any physical or visual checks that could not be completed.
2. Publish a signed dev prerelease from the candidate commit using the existing release workflow. Dev releases may be built from any branch. Install it through the device's signed updater on the same test TV, verify the installed version and service health, and repeat the relevant behavior and HDMI checks. The installer, system services, OS packages, and updater are maintained separately from application releases, so verify their changes through their actual installation path as well.
3. After both stages pass, use the same verified commit for a production release from `main` when production publication is authorized. Use a new, increasing sequence for the relevant channel and follow the release workflow and README. Do not rewrite published release sequences or bypass signature and rollback checks. Verify any requested production deployment.

If the candidate changes after either test, repeat the affected verification for the new candidate. If the test device, network, or a required verification is unavailable, report the specific blocker and keep the production release pending. For changes with no deployable component, verify the changed files directly.

Avoid modifying files inside a signed installed release. Preserve the existing release and its rollback path when testing an uninstalled candidate. Use temporary, reversible test arrangements appropriate to the change, and avoid exposing private calendar links or credentials in logs, test artifacts, commits, or pull requests.
