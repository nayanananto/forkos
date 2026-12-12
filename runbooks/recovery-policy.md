# Recovery policy

## Selective restore
Build a recovery fork from the known-good snapshot for the files changed by the contained process. Inspect the proposed diff and preserve later edits by other processes. Keep the proposed changes staged for operator approval.

## Verify recovery
Check that affected file digests match the snapshot after applying recovery, all preserved digests still match the preview, and the contained process remains paused.

