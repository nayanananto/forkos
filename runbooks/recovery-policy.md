# Recovery policy

## Selective restore
Build a recovery fork from the known-good snapshot for the files changed by the contained process. Inspect the proposed diff and preserve later edits by other processes. Keep the proposed changes staged for operator approval.

## Verify recovery
Check that affected file digests match the snapshot after applying recovery, all preserved digests still match the preview, and the contained process remains paused.

## Stalled report input
When Validator is running but misses output cycles, trace the input from the mock report source through Snapshot Sync. A missing required field, incorrect type, or stale report version can block Validator, Index Worker and Search Service. Cite the input validation evidence, quarantine that exact invalid version, and stage the known-good replacement for operator approval. Leave healthy workers running. Verify the recovered input hash, two fresh cycles from Sync, Validator, Index and Search, and a matching search result from the recovered version.

## Trace source and intake
Inspect the input paths observed for Snapshot Sync and Validator. If both files fail with the same digest, the intake inherited the source failure; isolate the source. Two distinct invalid digests indicate two faulty versions; isolate both exact files. If only one file fails, isolate that file. An advancing search with two valid inputs supports closing as normal without containment. Notes Editor saves independently and its newer draft is preserved.

## Report endpoint unavailable
When output stalls with two valid inputs, probe the managed report endpoint. If the probe fails, cite the availability evidence and stage service recovery for approval. Leave healthy files intact. Verify fresh output through Search after service restoration.

