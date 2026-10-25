# Field App reliability investigation — 21 October 2026

## Conclusion and limits

The likely reported loss date for CHEMUSTO VICTOR is **20 October**, not 21 October. We do not know the time, number of missing visits, or whether each visit reached the explicit local-save confirmation.

The supplied evidence confirms authentication and transport failures, and several weaknesses in the client. It does **not** establish whether Victor's missing visits were deleted, are hidden in another browser/CBF/environment, never completed local saving, or reached production without being noticed. There is no defensible percentage estimate for recovery yet.

This was a read-only production-evidence investigation plus isolated browser diagnostics. No production data was changed or imported. Application hardening described below is proposed, not implemented. Previously prepared admin recovery-import changes remain separate work.

## Evidence reviewed

- Downloaded PythonAnywhere access logs, current and `.1`, server log, error log, and supplied pasted excerpts. Duplicate pasted access entries are not counted twice.
- The supplied `arfsa (1).db`, opened read-only. Its file timestamp is **13 October 2026**: it cannot establish what was in production on 20 October.
- The previously supplied populated 20 October recovery JSON. It contains **CHELANGAT JULIUS**, not Victor.
- Current local Field App, recovery, service-worker, photo and sync-server code. Access logs reference deployed client version `7f01a5e3f901`, but access logs cannot establish the precise application code running on every tablet when entries were made.
- Four new, in-memory browser diagnostics using the existing `tests/field-save-status.test.cjs` harness, synthetic entries, a temporary database copy, real templates and current client JavaScript. All four reproduced the behaviours specified below. These were not imports of a user's recovery backup.

## What the logs establish

Times in the original logs are UTC; Uganda time is UTC+3.

Coverage is not continuous for both complete days:

- Rotated access log: 20 October 03:37:30 through 21 October 02:34:56 UTC.
- Current access log: 21 October 05:34:24 through 08:54:37 UTC.

Across these access logs there are **39 sync POSTs: 33 HTTP 200, three 401, three 499, and no 5xx sync responses**. Only one sync POST is recorded on 21 October, at 07:34:18 UTC. These are aggregate requests, not counts of visits or users.

Crucially, **HTTP 200 is not proof a visit was accepted**. `app.py:2282` returns a JSON list of per-submission results, including rejections, with HTTP 200. The access logs do not preserve those response bodies. Previous interpretations equating 200 responses with successful uploads were too strong.

- Three 401 upload responses on 20 October confirm expired/missing authenticated sessions were still affecting uploads.
- Three 499 upload responses on 20 October and corresponding SIGPIPE/broken-pipe messages show the connection closed before the response could be delivered. They do not establish whether the database transaction had already committed or why the connection closed.
- Older server entries on 14 and 15 October report clients disconnecting while reading request bodies approximately 4.7 MB and 4.2 MB in size. Large requests remain relevant, but those lines cannot be assigned to Victor.
- The latest database-lock traceback in the supplied error log is **2 October during login**, not 20 October. The incident-period error lines are write/disconnection errors; there is no incident-period traceback demonstrating a sync database failure.
- A worker restart is recorded on 20 October around 12:58 UTC. It is not evidence that tablet IndexedDB was cleared.
- No destructive server POST route was identified in the supplied two access-log segments. This does not rule out operations outside the covered period, direct database changes, or client-local removal.
- `10.0.4.129` is the internal address appearing in server-side proxy connections, not an identifier for Victor's tablet.

### Victor-related activity

| Uganda time | Observed request | What it does and does not tell us |
| --- | --- | --- |
| 20 Oct 13:34:25 | `/audit?user=cvictor`, Android Edge | Someone viewed Victor's audit trail; it does not identify the browser where he entered the missing visits. |
| 21 Oct 08:40:37 and 08:45:44 | `/field-app/api/bootstrap?cbf=CHEMUSTO%20VICTOR`, Android Edge, HTTP 200 | Field data was downloaded/prepared, not uploaded. |
| 21 Oct 08:51:34 | `/field-recovery/` and recovery JavaScript, Android Edge, same network address as the preparation requests | Recovery was opened in a potentially relevant browser. Any downloaded JSON is generated on the client and is not in the server logs. |
| 21 Oct 09:42:17 | `/field-recovery/`, Android Edge | A further recovery-page visit; again, the server cannot tell us its local contents. |
| 21 Oct 09:42:52 | `/audit?user=cvictor`, Android Chrome | Both Edge and Chrome were involved in troubleshooting. They must not be treated as one offline data store. |
| 21 Oct 09:44:45 | Victor bootstrap request, Android Edge, HTTP 499 | An interrupted download, immediately around logout/login activity; **not an upload**. |

No sync POST appears from the particular network addresses of those Victor-related sequences. This cannot prove Victor never uploaded: network addresses change or are shared, and sync access lines contain no authenticated account or submission IDs.

### Existing database baseline

In the **13 October snapshot**, account `cvictor` is assigned to `CHEMUSTO VICTOR`. It has **21 follow-up events**, visit dates 28 September through 12 October, latest upload **12 October 05:50:55 UTC**. Their device ID is:

`63d362f9-5c3b-417b-89cf-268103ff651e`

That ID is a useful comparison marker for a tablet recovery export, not proof that every later visit used the same browser/device. These 21 historical events are not evidence that the newly missing visits were recovered.

## Confirmed client behaviour and weaknesses

### 1. Unfinished follow-ups are not automatically saved

`static/js/field-app.js:752` constructs the questionnaire in the page. `unfinishedForms` is only an in-memory flag. Answers reach IndexedDB when the final save calls `queueSubmission` (`:1110`); no draft store/autosave exists.

**Reproduced:** type a synthetic follow-up answer, close the page without running an unload prompt, reopen the same browser context: neither a draft nor an outbox entry exists, and the typed answer is gone. This models an ungraceful page close, not a specific confirmed Android event on Victor's device.

The `beforeunload` warning (`:1728`) is not a durable backup and is unreliable on mobile. See [MDN's documented mobile limitation](https://developer.mozilla.org/en-US/docs/Web/API/Window/beforeunload_event).

**Important distinction:** this finding explains loss of unfinished work, not deletion of visits already confirmed as saved on the tablet.

### 2. Zero pending can mean hidden entries, not deleted entries

`currentOutbox` (`:167`) filters by exact CBF and environment. Results (`:1326`) are filtered too. Startup prefers the account's assigned CBF over the stored last selection (`:1615` onward). Different browsers, browser profiles and website origins have separate storage contexts. Test and Live records are also separated in the app.

**Reproduced:** IndexedDB contains a pending entry for another CBF, but the currently prepared CBF shows zero pending and “No saved entries waiting to send.” The entry remains in the database. Recovery must inspect all CBFs and both modes in the original browser, without exposing another user's answers to an unauthorized account.

### 3. The tablet does not retain a full confirmed-visit archive

On an accepted/duplicate server result, the transaction at `:1536` onward saves a summary result and deletes the original outbox entry. `localResultFor` (`:1092`) does not include full answers or photo contents.

**Reproduced:** after a simulated valid acceptance, the original answers disappear from the queue and only a synchronized summary remains. This is intentional queue cleanup, but eliminates an independent local recovery copy. It is not evidence that the real server falsely acknowledged Victor's entries.

The normal save path commits the server transaction before returning acceptance (`app.py:3453`). A disconnected response can therefore coexist with a successfully stored server event. Retrying the original submission ID is the intended safe path.

### 4. Background synchronization can reset unfinished CT attendance

Successful sync calls `prepareTablet({quiet:true})`, then `renderCentralizedTopics` (`:1580` onward). Those render functions recreate the attendance checkbox controls (`:341` onward) without preserving current selections or checking for unfinished input.

**Reproduced:** select an attendee for a new centralized training, then let an older queued entry finish a background upload: the unfinished attendance selection becomes unchecked. This is a concrete automatic loss-of-input defect. It is not a demonstrated cause of Victor's reported missing follow-ups; follow-up questionnaire controls are not recreated by `renderFarmerList` alone.

### 5. Five entries can still be a very large upload

The client sends up to five entries with a 30-second abort (`:11`, `:1514`). Photo preparation targets 4 MiB per photo (`static/js/app.js:47`), and embedded base64 increases payload size.

The real Julius export contains ten pending entries, about **4.2–5.5 MB of encoded JSON per entry**, with timeout errors recorded on nine entries. Its first five entries total approximately **23.1 MB** before small wrapper overhead. Uploading 23 MB in 30 seconds needs over **6 Mbit/s sustained upstream**, before latency, server processing and response time. Merely counting entries is not a reliable upload-size limit.

This is direct evidence from Julius's backup, not Victor's. A timeout alone should retain unconfirmed saved entries in the current client; the failure path does not deliberately clear their outbox records.

### 6. Other resilience gaps

- No app request for persistent browser storage or explicit quota monitoring was found. Storage-pressure eviction is possible for non-persistent origins, but there is no evidence it happened here. Persistence may already have been granted automatically by a browser; inspect it rather than assuming. See [Google's persistent storage guidance](https://web.dev/articles/persistent-storage) and [MDN's eviction criteria](https://developer.mozilla.org/en-US/docs/Web/API/Storage_API/Storage_quotas_and_eviction_criteria).
- The Pending “Discard” action permanently removes the queue entry and result, with confirmation but no recovery bin. We have no evidence anyone used it.
- Uploader coordination is per page, not shared across windows. Unique submission IDs help avoid duplicate server events, but do not provide a complete cross-window client coordination mechanism.
- Session/CSRF values and assigned-CBF information are embedded in cached app HTML. Account changes and expired sessions need explicit refresh/reconciliation; they should not require users to risk unfinished work by reloading.
- Access logs omit account/device/submission IDs and per-entry outcomes. There is no durable client lifecycle journal for identifying what disappeared.
- The reviewed service-worker update deletes old **CacheStorage shell caches**, not the IndexedDB saved-entry stores. Logout clears the server session, not IndexedDB. No automatic IndexedDB clear/delete operation was found in these paths. This is not a guarantee about every historical deployed release or browser housekeeping.

## Recovery procedure for Victor now

1. Preserve the original tablet, installed app, browsers and site data. Do not clear storage, uninstall/reinstall, use a cleaner, reset the tablet, or repeatedly update/sign out as a recovery experiment.
2. From the original installed Field App, open recovery mode and export **before resuming uploads**. Close other Field App windows as instructed by recovery. Confirm which browser hosts recovery. If that is uncertain, inspect/export both Edge and Chrome on that same tablet, with their original profiles and the exact production origin. The Edge activity above makes Edge an important lead, not a confirmed original data-entry browser.
3. Obtain the recovery JSON downloaded during the 21 October 08:51 or 09:42 Uganda-time recovery visits if someone already saved it. A page GET alone does not establish that an export was downloaded successfully.
4. Inspect all outbox entries and results, including other CBFs and Test mode. Compare the source device ID with the historical marker above. Export before modifying any context or moving records.
5. Supply a **fresh, consistent production SQLite backup**, plus any backups covering 19–21 October. Use SQLite's backup mechanism or an existing consistent backup process, not a main database file copied while uncheckpointed WAL changes might be outstanding. Do not replace production with the old laptop database.
6. Reconcile the fresh backup by original submission IDs, device ID, creator `cvictor`, CBF, client creation time, server upload time, visit date and audit history. Check unexpected ownership, environment/database configuration and server events not visible in current filtered screens. Inspect existing production photo files/backups for corroboration where appropriate; a photo alone cannot reconstruct all questionnaire answers.
7. If complete entries survive in the tablet JSON, preview/import them through the admin recovery importer after deploying that separate feature. Preserve original IDs and Live/Test boundaries; duplicates must be recognized, not re-created. If only summary results survive, use their event/submission IDs to locate the server records; summaries cannot reconstruct all original answers.

The Julius JSON cannot restore Victor because it contains no Victor entries. Server access/error logs do not contain the missing questionnaire answers. If neither tablet stores, a server copy nor an independent backup contains those answers, these logs cannot reconstruct them.

## Prioritized prevention plan

### Phase 0 — Preserve evidence and make recovery operational

- Back up affected tablets before changes, and take a consistent production database plus photo-storage backup. Establish and test a restore procedure.
- Deploy and verify the already prepared admin importer as a separate reviewed release; use metadata preview and one-entry idempotent import. Keep the source JSON securely, with restricted access: it contains personal data and photos.
- Reconcile Victor and Julius by original IDs rather than treating an empty Pending screen or HTTP 200 as success.

### Phase 1 — Protect captured work before broad rollout

- Add IndexedDB **draft autosave** during editing and at section transitions, including photo blobs and GPS. Persist and restore active beneficiary, answers, visit date and progress. Background/visibility lifecycle events are extra opportunities, not the sole save mechanism. Show “draft saved” only after transaction completion, and distinguish it from a completed visit.
- Preserve active forms during package refresh and sync. Defer destructive rerendering while a draft is open; in particular fix the reproduced CT reset. Guard switching beneficiary/CBF/environment and sign-out while an unsaved storage operation is running.
- Keep full completed-visit payloads in a **local archive**, instead of making queue removal the last local copy. Move queue-to-archive and update the receipt atomically. Include archive/draft stores in recovery export and a backward-compatible IndexedDB migration. Propose 30-day confirmed archive retention, subject to capacity measurements and a verified server backup; never silently prune drafts or unconfirmed entries to free space. Provide a soft-delete recovery bin.
- Request/check persistent storage, monitor available capacity, handle quota failures explicitly, and never claim “saved” until the relevant transaction commits. Persistence is protection against some automatic eviction, not a replacement for an independent backup.

### Phase 2 — Make upload resilient and diagnosable

- Batch by **encoded bytes**, not only entry count. Initially use one photo-bearing visit per request, with measured limits. Introduce independently resumable/chunked photo uploads or smaller field-photo derivatives if a single visit still exceeds the transport budget. Do not recompress or discard existing recovery originals without preserving them.
- Make timeouts compatible with measured payload size and slow uplinks; changing only the timeout is insufficient. Retry with backoff, reuse the original submission ID, and make “server committed but response lost” a supported reconciliation state.
- Require a durable per-submission server receipt containing event ID, original submission ID and payload fingerprint before marking a visit confirmed. Add an authorized status/reconciliation endpoint. Enforce duplicate identity/ownership/content consistency, not just an ID lookup. Keep rejected original payloads available for authorized recovery instead of making validation failure an administrative dead end.
- Refresh sign-in/CSRF safely without clearing drafts or queues. Display authenticated account, prepared CBF, mode, browser/storage context and stable device ID clearly; warn that other stored entries exist without revealing unauthorized contents.
- Use a single uploader per browser storage context, with transactional state and cross-window notifications. Never let a stale window overwrite a newer confirmation.
- Record structured server lifecycle events: request ID, account, CBF, environment, device ID, submission ID, payload size/hash, validation outcome, committed event ID and receipt status. Do not put questionnaire answers or photographs into ordinary logs. Persist a bounded local lifecycle journal and provide an admin reconciliation view and an optional online draft/ingestion backup with explicit incomplete/unvalidated status.

### Phase 3 — Release gates and field pilot

Before general rollout, run automated tests plus actual Android Chrome/Edge installed-app tests for:

- Draft recovery after backgrounding/process termination, app restart, update and expiry of login.
- No CT checkbox reset or follow-up answer loss during background sync/package refresh.
- Failed local transaction/full storage: no false save confirmation, no deletion of older entries.
- Large-photo uploads over constrained upstream, timeout before body completion, and server commit with lost response: original data survives, retry produces exactly one event.
- Partial batch success, rejected validation, same-ID conflicts, two windows and an admin recovery import: every ID remains traceable and no cross-CBF/Test-to-Live import is allowed.
- Account/CBF/environment/browser changes: hidden records remain recoverable, with appropriate privacy boundaries.
- IndexedDB schema migration and recovery export/import of drafts, pending entries, archives and recovery-bin entries from old and new releases.
- Production database/photo restore, and end-of-day client/server reconciliation using IDs rather than request totals.

Pilot with a small number of CBFs on their actual devices, reconcile each day's saved IDs against server receipts, then expand. Do not promise absolute zero loss from a device-only offline copy: device failure or deletion of all browser data still requires an independent backup. The goal is recoverable capture, durable confirmation, tested backups and observable failure rather than silent disappearance.
