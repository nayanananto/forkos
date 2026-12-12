# Workspace policy

## Approved sync
Snapshot Sync is an approved identity. A burst of expected writes under /exports/ is normal for that identity. Check the process identity and destinations together. Keep the sync running when the observed writes fit that scope.

## Protected workspace
The /docs/ and /projects/ directories are protected. Writes there by an unregistered worker are actionable only when a trusted event attributes them to that process. An aggregate write count by itself calls for another observation window.

## User edits
Notes Editor is approved to write under /notes/. A recent edit to meeting-notes.md is user work. Preserve it and other unrelated edits during recovery.

