# GarlicSaves API used by Pilgrim Garage

Source: project brief and https://garlicsaves.com/api/docs (summarised there); the client in
`engine/garlic.py` implements these calls (field names and paths cited below). Everything here is
title-agnostic; no PSN credential is ever sent to GarlicSaves.

## 1. Transport, headers, limits

- Base URL: `https://garlicsaves.com` (`engine/garlic.py:15` `DEFAULT_SERVER`).
- Requests are made with `curl` so the TLS/HTTP fingerprint is accepted by Cloudflare (or via an
  in-process curl shim, `engine/garlic.py:5-12`).
- Headers:
  - `X-Worker-Key: <worker_key>` — from device auth; never printed or logged
    (`engine/garlic.py:15-18`).
  - `X-Installation-Id: <installation_id>` — from device auth, sent beside the key when present
    (`engine/garlic.py:19-21`, `INSTALL_HEADER`).
  - `X-Client` / User-Agent naming the app (`engine/garlic.py:23-25`).
- Limits: 10 installations per account; Priority: 2 concurrent jobs, 15 jobs/min; free queue is
  shared volunteer consoles and may wait. `429` responses carry `Retry-After` in seconds or an
  HTTP date; honour it (`engine/garlic.py:1130-1150` `retry_after`, `engine/garlic.py:1627`
  `_note_limit`). `403 key_in_use` → re-authenticate; a disabled key raises `KeyDisabled`
  (`engine/garlic.py:1761-1770` `refused`).

## 2. Endpoints

| Purpose | Method & path | Request | Response |
|---|---|---|---|
| Start device auth | `POST /api/v1/device/code` | JSON `{name}` (`engine/garlic.py:52,2807`) | `device_code`, `user_code`, `verification_uri`, `expires_in`, `interval` (may carry `supporter`/`supporter_until`, `garlic.py:936`) |
| Poll device auth | `POST /api/v1/device/token` | JSON `{device_code}` (`garlic.py:2845`) | 202 pending (`authorization_pending`/`pending`); 200 authorized with `worker_key`, `installation_id`, `username` (and optional priority fields) (`garlic.py:913-922`); 403 denied; 404 unknown; 410 expired; 429 slow down (`garlic.py:2838-2869`) |
| Submit job | `POST /api/v1/jobs` | multipart: `operation`, params, `files` (or `upload_ids`) (`garlic.py:2201-2225`) | 201 `{job_id, status, job_token}` — `job_token` is a secret, never shown/logged |
| Chunked upload (init) | `POST /api/upload/init` | `{filename, total_size, chunk_size}` (`garlic.py:2167`) | upload ID |
| Chunk upload | upload endpoint from init (brief: `/api/upload/...`; client follows server answer) | chunk ≤ `CHUNK_SIZE` (client uses 10 MiB, `garlic.py:2061`) (`garlic.py:2154-2200`) | chunk ack |
| Chunk upload (complete) | `/complete` (brief) | — | `upload_id` added to job's `upload_ids` |
| Poll job | `GET /api/v1/jobs/<job_id>` | — (`garlic.py:1969`, `3042`) | `status`, `logs`, `error`, queue position/total |
| Job result | `GET /api/v1/jobs/<job_id>/result` | — (`garlic.py:2308`, `3049`) | ZIP result (image or decrypted workspace) |
| List recent jobs | `GET /api/v1/jobs` | — | 50 recent jobs |
| Cancel job | `DELETE /api/v1/jobs/<job_id>` | — (`garlic.py:2588`) | best-effort cancel |
| Account | `GET /api/v1/account` | — (`garlic.py:2873`) | username, priority/supporter (lenient parse, `garlic.py:925-980`) |
| Savedb | `GET /api/v1/savedb?title_id=<PPSA…>` then `GET /api/v1/savedb/<id>/download` | — | community decrypted saves (not used automatically) |
| Stats | `GET /api/v1/stats` | — | public worker/queue stats |

## 3. Jobs (operation = …)

All jobs return `job_id` and are polled; the worker key stays with GarlicSaves. Field mapping in
`Garlic._request` (`engine/garlic.py:1579-1583`):

| operation | Form fields | Files | Purpose |
|---|---|---|---|
| `decrypt` | `operation=decrypt`, `include_sce_sys=true`, `platform=ps5` | encrypted save image + its sealed-key `.bin` companion (brief) | Decrypt PS5 save on GarlicSaves worker; result ZIP of decrypted files |
| `encrypt` | `operation=encrypt`, `account_id=<16 hex>`, `platform=ps5` | workspace ZIP or files, including `sce_sys/param.sfo` | Re-encrypt edited save for the same PSN account (`garlic.py:2654-2662`) |
| `resign` | `operation=resign`, `account_id=<16 hex>`, `platform=ps5` | encrypted save image | Sign for another account (`garlic.py:2663-2674`) |
| `createsave` | `operation=createsave`, `account_id=<16 hex>`, `savename`, `saveblocks` | template/files | Create a new save (brief; wrapper added in Phase 2) |
| `ppr_derive` | `operation=ppr_derive`, `client_value=<16-byte hex>`, `server_value=<16-byte hex>` | — | Transfer keys for PS5 pairing/send-back (`garlic.py:3003-3004`); called from the local OracleRelay as the PS5 connects |

`account_id` is the 16-hex PSN account ID in the order `param.sfo` stores it
(`engine/garlic.py:2663-2664`). `job_token`, `worker_key` and signed result URLs are secrets:
they are scrubbed from diagnostics (`engine/garlic.py:143` `scrub_net`, `:2687` `diagnose`).

## 4. Error mapping (client side)

| Condition | Exception (`engine/garlic.py`) | User-facing behaviour |
|---|---|---|
| HTTP 429 with/without Retry-After | `RateLimited` (`garlic.py:1136`) / `_refusal` `:1744-1760` | Wait `Retry-After` (default 60 s), then retry; sign-in slows interval by 5 s (`garlic.py:2853-2856`) |
| 429 to device code request | `SignInError('rate_limited', wait=…)` (`garlic.py:2806-2815`) | If Retry-After ≤ 60 s, count down and ask once more; otherwise stop with retry time |
| 403 `key_in_use` / key disabled | `KeyDisabled` (`garlic.py:1765` + `_refusal`) | Sign out and re-run device auth |
| 400 bad request / refused field | `BadRequest` (`garlic.py:1762`) | Show reason from answer; do not retry |
| 401/403 invalid/unknown device code in sign-in | `SignInError('refused'/'expired'/'bad_answer')` | Re-run sign-in |
| 202 pending | continues polling | "Waiting for approval on garlicsaves.com" |
| 403 denied | `SignInError('refused')` | "Sign-in was denied" |
| 404 unknown device code | `SignInError('bad_answer')` | Restart sign-in |
| 410 expired | `SignInError('expired')` | Ask for a new code |
| 5xx / no answer | `Unavailable` / `NetworkError` | Retry with backoff (`_try_again`, `garlic.py:2066`), then report service unavailable |
| Job failed | `JobFailed` | Show error/log summary; keep original untouched |
| Job timeout / queue wait over | `JobTimedOut`, `QueueWaitOver` | Show queue state; allow retry or cancel |
| Result missing/not ZIP/bad size | `BadResult`, `ResultPending` | Retry result fetch, report |
| Zip bomb / too many entries / unsafe paths | `BadResult`/`GarlicError('unsafe archive')` (`garlic.py:2608-2619`) | Refuse result |
| No worker key | `NotSignedIn` | Show Sign in step |
| Upload conflict (409) | `UploadConflict` (`garlic.py:1114`), retried once with a fresh init (`garlic.py:2255-2272`) | Transparent retry |
| Local file unreadable | `LocalFileError` (`garlic.py:1136`) | Show file error, never upload |

## 5. What leaves the machine (for README / About page)

- To `garlicsaves.com` only:
  - sign-in device code + polling, the installation name "Pilgrim Garage";
  - `decrypt`: the encrypted save image and sealed-key `.bin`;
  - `ppr_derive`: the console's 16-byte client/server values;
  - `encrypt`/`resign`/`createsave`: the decrypted save files (including `sce_sys/param.sfo`)
    and the 16-hex PSN account ID as required by those operations;
  - job status/result requests and account/stats checks.
- To the PS5 on the local network: UDP 1006 discovery, TCP 1004 control, TCP 1005 data.
- No telemetry, analytics, update pings or any other destination. Decryption and encryption run
  on GarlicSaves worker consoles (paid Priority) or community volunteer consoles (free queue).
