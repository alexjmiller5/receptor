# Apple Notes intake

The installed `notes-intake` client captures ordinary notes from one selected
inbox through its enrolled capture service into a task and agent dispatch flow. Source cleanup is
off by default and requires verified durable capture and dispatch enqueue. Enable it on one Mac only when devices mirror the
same iCloud Notes account; each installation owns its own journal.

## Install

Add this flake as an input, import `receptor.darwinModules.notes-intake`, and set:

```nix
services.receptor-notes-intake = {
  enable = true;
  user = "local-user";
};
```

The exported module installs the client and a login-session launchd job. The
job runs every 300 seconds and starts disabled until its user configures an
inbox. Its binaries live in the Nix store, never a development checkout.

## Configure and enroll

Sign into Notes through macOS Internet Accounts and allow Notes automation when
the installed client first requests it. `notes-intake folders` lists folder IDs
without reading bodies. Configure the exact inbox ID and exclusions:

```sh
notes-intake configure --inbox-id '<folder-id>' --exclude-id '<protected-note-id>' --enable
```

Repeat `--exclude-id` for every note to protect; configure replaces that list.
Retain the full list when changing settings. Omit `--enable` to pause intake.

The service operator runs `just clients issue "<installation label>"` and gives
the resulting enrollment link to the installation owner. In a native terminal
in the logged-in Mac session, run `notes-intake enroll` and paste that link at
the hidden prompt. The service URL is retained in app state and the dedicated
capture bearer goes into the login Keychain, service `synapse-notes-intake`,
account `capture`. No provider credentials or machine-vault supplier is used.
Reenroll replacement Macs with a newly issued credential. Revoke only that
client through `just clients revoke <client-id>` when retiring it.

If a credential is already stored but endpoint setup was interrupted, use
`notes-intake enroll --capture-url '<service capture URL>'` from the native
login session to finish connecting without minting another credential.

A custom secure credential supplier can set `NOTES_INTAKE_TOKEN_COMMAND` to a
JSON argv; `NOTES_INTAKE_TOKEN` is also accepted. The Darwin module exposes
`credentialCommand`. Each supplier must return this client's own service token.
Do not use an operator token or another device's token.

## What gets captured

Only the configured folder is read. Excluded IDs are checked before content.
Locked, shared, unreadable or attached notes are held. A case-insensitive
standalone `#keep` in the title, or a line containing only `#keep`, also holds
the note. Mentioning the marker within a paragraph does not exempt it.

Notes must be unchanged for fifteen minutes. Plaintext and Notes HTML, including
formatting/checklist representation, are durably retained before sending.
Unchanged content is captured once, even if only the modification date changes.
Edited content has a new capture identity, the previous identity and a diff;
agents must reconcile earlier outcomes and act only on changed intent. Deleting
text does not authorize undoing work. Protected or moved notes are not retried.

## Operate and verify

`notes-intake preview` shows eligible/held counts without saving or uploading.
`notes-intake once` performs one pass. `notes-intake status` lists policy and
capture receipts without note bodies. Default app state is
`$XDG_STATE_HOME/synapse-notes-intake`, normally
`~/.local/state/synapse-notes-intake`; `--state-dir` or
`NOTES_INTAKE_STATE_DIR` selects another location. The launchd module's stateDir
selects the same location for the installed CLI and service.

`journal.sqlite` contains private original snapshots and frozen requests. Keep
it: removing it forgets local deduplication and can recapture old notes. Logs
contain counts and failure classes only. An accepted receipt identifies the exact capture ID; check its durable execution/task outcome separately
when verifying rollout. Failures preserve the request for a later scheduled
retry. A lost response uses the same UUID, so the server journal deduplicates it.

Set `services.receptor-notes-intake.healthcheckUrlCommand` to the argv of a
secure supplier for this job's own private HTTPS heartbeat URL. Keep the URL
out of argv and the Nix store. Only the scheduled job receives the supplier
from the module. The heartbeat sends an empty POST after an enabled pass
finishes without native read errors, capture errors, or cleanup errors or
uncertainty. A clear scan with no eligible changes counts as a successful
pass. Both the supplier and the request are bounded. A heartbeat failure logs
only the error class or HTTP status and leaves the intake outcome intact.

## Verified filing

An SSH or background caller cannot assume it can unlock the login Keychain.
When a filing operator is already enrolled in a native user context, execute the
installed `notes-intake finalize` command in that context, for example through
Terminal's supported `do script` interface. The operation reads its credential
there; never export that credential into the requesting process. A temporary
Terminal helper must retain its exact window identity and command outcome, then
close only its own window after preserving the receipt. No new enrollment or
CLI upgrade is required to use this existing route.

If the operation must instead execute headlessly, that execution context needs
its own separately enrolled filing-only credential. Supply it through
`NOTES_FILING_TOKEN_COMMAND` (a JSON argument array whose stdout is the credential),
or its own supported secure storage. Do not copy a desktop session or substitute a capture token.
Credential-read failures stop before finalization, identify the credential source
and exit status, and give recovery guidance without printing command output.
Record the pending capture and actual filed references; do not loop on failures.

Known verification rejections, including upstream permission denials, return
terminal errors without automatic worker retries. Transient or unknown failures
may continue server-side. If a finalization client times out, its outcome is
unknown: reconcile the exact immutable service receipt and call completion before
retrying. A timeout alone never proves that the source was retained or that
filing failed.

Saved-target existence verification uses a bounded identity query for only `id`
and `deleted_at`, with an explicit null deletion status required. It does not
need target revision timestamps or content. Original task/execution verification
still checks the complete captured source using its existing grants. Missing or
malformed target status prevents filing verification.

HTTP acceptance and agent startup do not prove a note was filed. A separate,
trusted filing operator must verify the extraction and saved task/data references,
then attest that exact capture. Human or future tasks may remain To Do: the
attestation concerns filing, not completion of their real-world actions.

Provision a separate filing-only operator credential through the service operator:

```sh
just clients issue-filing "<operator installation>" <workspace>
```

Enroll it in the operator's supported native session with
`notes-intake operator-enroll`. It uses a distinct Keychain account
`filing-operator`; the scheduled intake continues using its own `capture` account.
`NOTES_FILING_TOKEN` or `NOTES_FILING_TOKEN_COMMAND` supplies the operator's
credential in other authorized invocation contexts. Never substitute the intake
token, a machine credential or provider credentials. Each caller/service pair
gets its own issued credential. The operator token can finalize its workspace's
captures, but cannot submit new captures. The intake token cannot finalize.

After checking the actual filing outcome:

```sh
notes-intake finalize <capture-uuid> --actor '<operator-session-id>' \
  --item 'tasks/<stable-row-id>' --item 'bookmarks/<stable-row-id>'
```

Use the current installation's state directory and the enrolled native login
context. Run `notes-intake receipt <capture-uuid> --filing` before retrying an
uncertain finalization. Omit `--filing` to check the capture device's own
read-only receipt. Both commands use their respective enrolled endpoints and
report HTTP status without printing the bearer or error response body.

Include only the actual filed references. The serialized service independently
checks the live source task/execution and original full text, source identity and
live target IDs before storing an immutable receipt. The operator attests that
the referenced content is semantically complete; the service does not infer it
from task status. Existing captures without device ownership metadata require
an explicit verified `--source-client <client-id>` binding. Do not infer that
binding from a mutable device label.

Soma returns the exact `capture not found` response for captures unavailable to
that device, including unbound legacy captures. Cleanup holds those sources
without reading them. HTTP authorization and transport failures count as errors
and retain the source.

The service's workspace credential must permit the exact source and target
reads, including the standard identity/revision/tombstone columns. Missing grants
or source text retained only as a remote file reference fail closed. They require
a verified narrow grant/readback solution before that capture can qualify;
never fall back to broader credentials or guessed source equality.

## Optional source cleanup

On the intake installation, first run:

```sh
notes-intake cleanup-preview
```

This reads the device-bound Soma queue receipt for each accepted revision.
Soma must confirm the exact capture UUID and full source digest, with
a committed task reference (and an execution reference, when the policy keeps
a log) and dispatch enqueued. Generic
acceptance, legacy in-flight acknowledgments, and archive-only captures
do not qualify. A task still Requested qualifies after enqueue is verified.
Cleanup can occur in the same scheduled pass, independently of agent
startup, filing, or task completion. Only the latest revision is considered. The current native note must still be unchanged, quiet, in the
selected inbox, unprotected, unlocked, unshared, attachment-free and readable.
The preview lists current candidates and never deletes them.

After reviewing current candidates and verifying the native implementation:

```sh
notes-intake cleanup-configure --enable
```

The scheduled `once` pass then performs the same checks and makes another exact
fresh-snapshot comparison in Notes immediately before deletion. Source deletion
is not an atomic compare-and-delete API: app/user changes can race native calls,
so do not activate until the real native path has been verified for the intended
workflow. The original snapshot and queue receipt remain durable in the local journal.
Reconfiguring the inbox automatically pauses cleanup. `cleanup-configure`
without `--enable` pauses cleanup alone; intake can continue.

The client commits a deleting intent before the mutation. A lost response,
interruption or unknown result becomes uncertain and is never automatically
replayed; inspect `status` and reconcile it explicitly. A native held result
retains the source. Excluded IDs are checked before source body access, and a
new `#keep`, edit, lock, share, attachment or move prevents cleanup. Source
cleanup never deletes Soma tasks, source snapshots, journals or capture history.

After actually checking an uncertain source outcome, use
`cleanup-reconcile <capture-uuid> --outcome retained --actor '<operator-id>'
--reason '<what was verified>'` to permit a future fully guarded attempt, or
`--outcome deleted` to record a verified deletion. This command changes only
the local outcome record, never Notes. It accepts deleting/uncertain entries.
A contradicted deleted record may be explicitly reconciled to retained only
when a fresh ID-only check confirms the source in its configured inbox.
Do not use reconciliation to guess that a timed-out deletion did or did not happen.

Native cleanup deletes the global note by its stable ID, rather than removing a
folder-scoped scripting relationship. Before recording success, a separate native
process confirms inbox absence using IDs only. A failed confirmation stays uncertain.

## Service enrollment changes

The capture service operator may instead deliver this caller's independently
minted enrollment as JSON with exactly `url` and `token`. Execute
`notes-intake enroll --json-stdin` in the native enrolled context with that JSON
on stdin, or `operator-enroll --json-stdin` for the separate filing caller.
The secret must flow only in memory from the supported enrollment claim; never
put it in a helper file, shell argument, log or shared credential cache. Both
forms verify native secure storage before retaining the URL. Existing policy,
cleanup preference and full revision journal remain unchanged under the lock.
The configured folder must not be reconfigured merely to change endpoint.

For Soma, the service operator supplies a configured intake endpoint and exact
named enrollment profile. Verify the live session's grants/profile revision
before installation. Capture and filing credentials remain separate; a device
credential never attests filing. Historical sources and receipts must be imported
and explicitly bound before changing the scheduled client's endpoint. Keep the
old service live until ordinary receipt reads and normal cleanup work through the
new authority. Enrollment itself never activates or expands source cleanup.
