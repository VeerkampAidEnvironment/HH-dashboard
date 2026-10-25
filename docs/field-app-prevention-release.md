# Field App prevention release

Implemented locally; not deployed to PythonAnywhere by this task.

## Upload behaviour

1. The app sends questionnaire answers, visit details and GPS first, without photo bodies. Small answer requests are limited to five entries and approximately 512 KiB of encoded data.
2. The server validates and commits each visit independently. A receipt must match its original submission ID, positive event ID and exact payload checksum. Reusing an ID for different content is rejected rather than silently accepted as a duplicate.
3. A strict IndexedDB transaction retains the complete original in the local archive, updates the receipt and creates a separate photo queue before removing the confirmed answer entry from Pending. If that transaction fails, Pending and the original answers remain intact.
4. Only after the answer phase does the app upload photos. Each photo has its own checksum and receipt, and uses durable, retryable 256 KiB transport parts. Reopening/retrying resumes already received parts; retrying a lost final receipt does not create another visit or duplicate attachment.
5. A photo failure cannot roll back the visit or prevent the already received questionnaire data from being used. The app and server results page explicitly distinguish **answers uploaded** from **photos waiting**. Original photos remain in the tablet archive, including after successful attachment.

Existing image preparation quality/resolution limits are unchanged. Existing saved photo data is not recompressed or stripped from tablet storage by this release.

Requests retry transient failures with backoff; individual upload requests have a two-minute timeout instead of the previous 30-second whole-photo batch limit. A remaining transient failure schedules another attempt while the app is open and visible. Authentication/environment conflicts stop uploads without deleting saved data. The app refreshes the CSRF token in place when the account and mode are unchanged.

## Data preservation

- Autosave incomplete follow-ups and attendance in IndexedDB during editing and section transitions. Restore answers, selected household members, edited profile fields, selected photos, GPS points and questionnaire section after a restart. Draft saving also captures the chosen original photo while its preparation is still in progress.
- Report “draft saved” only after the latest queued write commits. Storage failure stays visibly unsaved and prevents an update restart; it never clears older entries or claims a successful final save.
- Final saving atomically writes the completed submission and removes its draft, retaining the same original submission ID across retries.
- Do not refresh prepared worklists or rebuild active CT checkboxes while an entry is unfinished. Changing a CT group requires saving the active attendance first.
- Coordinate editing and uploading with one browser-origin Web Lock. A second app window waits instead of overwriting a draft or racing a queue update. The waiting message asks the user to close the other Field App window.
- Prefer strict-durability IndexedDB writes, request persistent browser storage, and display low-capacity/unprotected-storage warnings. Entries for other CBFs/modes trigger a generic notice rather than being mistaken for deletion.
- Full synchronized originals are retained in an archive. Explicit cancellation/removal also retains a copy instead of permanently deleting it. No automatic archive/draft/pending-entry pruning is enabled.
- SQLite connections use WAL, FULL synchronous commits and a 30-second lock wait. Deferred photo files are flushed and atomically installed before acknowledging receipt; on Linux the containing directory is flushed too.
- Server lifecycle logs identify account, device, environment, submission, event and outcome without recording questionnaire answers or image bodies. Temporary transport tables are excluded from JSON audit snapshots. Visit and photo actions retain normal audit records.

These are prevention changes. Recovery UI changes are limited to allowing the existing exporter to include the newly introduced stores and photo blobs; no new recovery workflow is required to operate the app.

## Deployment

1. Take a consistent production SQLite backup **and** a backup of the configured photo folder before deployment. Do not copy a laptop database over production.
2. Deploy the changed sources together, including `field_transfer.py`, `db.py`, `app.py`, `static/js/field-transport.js`, the other changed client scripts, styles and templates. Do not deploy just `field-app.js`.
3. Reload the PythonAnywhere application. SQLite schema version 3 adds transport/photo-manifest tables and nullable receipt-checksum columns without removing existing records. Existing clients' original sync format remains accepted.
4. On one pilot tablet, finish/save any open entry, use the existing in-app update flow, and restart. IndexedDB migrates version 3 to 4 by adding `drafts`, `archive` and `photoOutbox`; it does not clear the existing stores. Close other Field App windows when asked.
5. Verify an offline draft and completed visit survive restart. Reconnect and confirm answers reach production even while photo requests fail; then retry the photo and verify it attaches to that same event. Test both Chrome and Edge installed-app contexts used in the field.
6. Roll out to more tablets after that pilot. Keep daily independent database/photo backups and test restoring them. Existing archived photos can consume significant storage: monitor capacity; do not resolve a warning by clearing browser data.

## Verification and limitations

The prevention regression checks cover restart/restore, photo timeouts and resumed chunks, lost receipts, rejected or mismatched receipts, local transaction aborts, full storage, stale CSRF, duplicate IDs, Live/Test boundaries, multiple windows, worklist refresh, old-schema migration and existing recovery/import compatibility. All tests use synthetic input or disposable database copies, never production writes.

Verification completed: **53 JavaScript/browser/transport checks passed, and 41 relevant Python server checks passed.** Python compilation and `git diff --check` also passed. Browser checks used desktop Chrome with mobile-size viewports, not the actual Android tablets.

The wider unmodified Python suite also has unrelated failing prerequisites: its copied database no longer has the default password assumed by several tests, and scoring fixtures reference older questionnaire definitions. Relevant server suites were additionally run with that password normalized **only in disposable fixture copies**; source credentials and application authentication were not changed. During broad test discovery, the module-level application factory also applied the additive schema-version-3 migration to the local `instance/arfsa.db`. No test visits or recovery imports were intentionally written there; the online environment was not accessed or modified.

No software can guarantee recovery after hardware failure or removal of all browser data while offline. Browser persistence permission may be denied. The app cannot restore answers that were already deleted before this update. A mobile-device pilot and independent backups remain required; these changes have not been exercised on the actual field tablets by this task.
