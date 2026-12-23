# Offline workspace, file effects and recovery

The local adapter is Linux-specific. It opens every workspace and external
path component without following symlinks, owns an advisory workspace lock,
and requires a workspace completely private to the launching user. The
primary SQLite database, any journal sidecars, and the single recovery copy
are fixed workspace names. Granting a workspace allows ordinary local
creation and migration of its SQLite data but does not grant access to any
external file. SQLite binds note IDs, titles, bodies and search terms as
parameters. Search is a literal substring with SQLite's ASCII-insensitive
`lower()` behavior; complete Unicode case folding is not claimed. Up to the
first 100 matches are displayed.

Every command involving a note, external file, or schema change invokes the
pinned Thirsty-Lang program to authorize its effect. Thirsty-Lang validates
notes and choice of operation; the host validates terminal encoding,
filesystem invariants and target selection and executes the authorized SQL.
TARL gives the bundled guest only fixed module imports and stdin/stdout.

A note mutation and its audit ID share a transaction; if the audit row cannot
be inserted the note mutation is rolled back. Updates require the last
observed integer revision. Revisions change only when an update commits.
A second app process holding the same cooperative lock is refused. This is
not an isolation boundary against other programs run as the same OS user.

External operations accept one exact absolute non-symlink path and require
affirmative approval for that operation. The native authorization request
binds and compares the normalized requested and approved path hashes. Files
are at most 64 KiB, must be ordinary user-owned single-link files if read,
and cannot reference a workspace database by its fixed filename. Export
writes and syncs a same-directory temporary file and links the new name
exclusively. It does not overwrite; a failure after linking is reported
as an unknown durability outcome, not automatically retried. JSON imports
must have exactly schema `TL-NOTE-1`, title and body; they never execute
content, and imported input passes the same native note validator.

The currently shipped schema is version 2. A supported version-1 database
has its `notes(id,title,body)` table preserved; an owned SQLite backup copy
is made before migration. Version 2 adds a revision column and mutation
audit table. The schema and DDL use one SQLite transaction. If migration
fails, the version and data changes roll back and the recovery copy remains.
Restore is explicit, checks the snapshot's schema and integrity, and
replaces the single main database while holding the workspace lock.
Unsupported schemas and unsafe links fail closed. This is application data
recovery, not code installation or an encrypted backup system.

The shared HAP-1 schema describes `register` and `--receipts` output. The
30-second timeout bounds the guest authority call; local disk syncing itself
may block longer. Allow or deny is distinct from effect outcome. A denied
effect is `NOT_EXECUTED`; an atomic change with an audit row includes an
audit reference. Receipts omit note values and actual file paths. Store and
CLI enforce deployment safety rather than claiming OS sandboxing of
malicious code or verification outside the measured Linux fixture scope.
