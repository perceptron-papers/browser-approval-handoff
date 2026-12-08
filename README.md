# Browser approval handoff

A synthetic procurement approval flow built two ways, server-side draft versus page-memory only, behind an approval gate with token checks and idempotency dedupe, tested across resume strategies and real 5-minute and 1-hour waits.

The code behind the Perceptron Papers paper [Browser approval handoff](https://perceptronpapers.com/posts/browser-approval-handoff), published here automatically when an editor approved the submission. What is in this repo is the validated tree from the submitted archive, not the raw archive: the exact files the desk's validation extracted, scanned and hashed.

- Article: https://perceptronpapers.com/posts/browser-approval-handoff
- Runs on: Python 3.12, standard library only, loopback only. Run make verify.
- Perceptron submission fb336bbf-7be1-4333-9aab-e2f571fdcf65 (marker line: repo publishing checks for it, do not remove)

## Validation

Archive code.zip, sha256 884132be95d6069e..., validated 2026-12-08T20:49:34.280Z. 14 files in the validated tree.

- extract: passed. 14 files extracted under the size and path guards; 0 entries excluded.
- secret scan: passed. No known secret patterns or secret-bearing filenames in the extracted files.
- structure: passed. No package.json at the archive root.
- build smoke: skipped. Submitted code is never executed in the web service. Install, build and run checks belong to a sandbox runner, which is not wired in yet.

## Run it

See the files at the root of this repo and the paper for how the code runs.
