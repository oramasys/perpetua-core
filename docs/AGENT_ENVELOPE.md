# Opt-In Claim Common Header

This additive module implements a narrow doc 69 common-header profile for doc 68
claims. It does not retrofit any legacy Core record or define a second claim
schema. It imports only the standard library, performs no I/O and reads neither
the environment nor a system clock. Nothing starts on import.

Specification owners: Orama `docs/v2/69-agent-envelope-standard.md` and
`68-orchestrator-controller-satellite.md`, inspected at
`602a9099285e94d9d5b5d6ea5cb18c932daf339f`. Core implementation base:
`6d75cfe08af95992dddffab13ae3019aa9c41350`.

## API And Boundary

Import directly from `perpetua_core.agent_envelope`; no package export changes
are needed:

```python
validate_claim_header(
    header: Mapping[str, object], *, task_id: str, principal_id: str,
) -> ValidatedClaimHeader
compute_header_digest(header: Mapping[str, object]) -> str
```

`task_id` and `principal_id` are supplied by the native claim owner **after its
own native field validation**, before capability or task lookup. Their values
are not inferred from header projections. Non-null `correlation.task_id` and
`actor.principal_id` must equal them exactly; null projections stay null.

An old native claim with no header does not call this validator. An explicitly
supplied header must validate completely; passing `None` is not a legacy escape.
Operation, source line, expected task version, idempotency, lease, proof and
receipt validation remain controller-owned. They are rejected as header extras.

The result is a frozen, slotted `Mapping` containing recursively read-only
mappings and tuples. `to_mapping()` returns an independent JSON-ready dictionary;
`canonical_json` returns deterministic JSON including the checked `digest`.
Neither exposes a mutable alias. The result intentionally provides no admission,
authorization, principal-verification or queue-write decision. Constructing or
receiving this Python object is not a trust boundary or a credential.

All public refusals are `HeaderValidationError(ValueError)` with a stable
`header.*` code in `.code` and the exception message. Input values and unknown
field names are not included in diagnostics. An exception raised by a caller's own
mapping, including a `HeaderValidationError`, is reported as `header.invalid`. So are a root that is not a
mapping and a mapping that yields the same key twice. Applications should log the code,
not the original input, exception locals or arbitrary caller objects.

## Exact Version-1 Profile

Every key below is required, including explicit null/empty conditional keys.
Unknown keys are rejected at the root and in every panel. There is no coercion,
implicit identity, inferred lineage or defaulted universal field.

| Panel | Required declarations |
| --- | --- |
| Root universal | `envelope_id`, `envelope_schema_version="1"`, `envelope_kind="claim"`, `created_at`, `privacy_tier`, `author`, `actor`, `redaction` |
| `author` | `agent_id`, `model`, `availability` (`active`, `inactive`, `unknown`) |
| `actor` | `agent_id`, `instance_id`, `identity_verified` (strict boolean), `principal_id` (opaque or null) |
| `redaction` | `applied` (strict boolean), `policy_version` (opaque or null), `fields_dropped` (list), `allowlist_digest` |
| `correlation` | `trace_id`, `span_id`, `run_id`, `task_id`, `round_ref`; each opaque or null, except `round_ref` must be null in this profile |
| Claim validity and integrity | `expires_at` (not null), `digest` |
| Root conditional | `content_class` (opaque or null), `lineage`, `takeover`, `superseded_ref`, `out_of_scope_refs`, `stop_condition_detail_refs`, `round_ref`, `supersedes_round_ref`, `pr_url`, `monitorability` |
| Non-null `lineage` | `on_behalf_of`, `prior_agent`, `prior_agent_status`, `takeover`, `superseded_ref` |

`out_of_scope_refs` and `stop_condition_detail_refs` are lists of opaque references,
empty when unused. Claim `round_ref`, `supersedes_round_ref`, `pr_url` and
`monitorability` must be explicitly null: their non-null payload contracts are
not defined by this narrow claim profile. In particular, this module cannot
pretend to resolve a standalone round without a round-record owner.

When author and actor IDs match, `lineage`, `takeover` and `superseded_ref` must
all be null. When they differ, a fully declared lineage is required.
`on_behalf_of` names the author. `prior_agent` and `superseded_ref` may be null;
`prior_agent_status` may be null or an availability literal; `takeover` may be
null or a strict boolean. Root `takeover` and `superseded_ref` exactly match the
lineage declarations, preventing conflicting custody projections. Nothing
changes the author's observed availability or inherits the author's authority.

All opaque labels use ASCII `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, with additional
refusal of domain/IPv4-like labels and common credential prefixes. Model names
are opaque labels, not free-form provider metadata. Paths, URLs, emails,
whitespace, ports, IPv6 and arbitrary nested payloads have no accepted slot.
This conservative profile may refuse otherwise legitimate dotted labels.

These rules are deliberately stricter than the native claim ID rules in the
Oramasys controller, which accept any label matching the pattern above. Native
IDs such as `job.alpha`, `token-rotation` or `sk-test` are valid without a header
and refuse with `header.opaque_value` once a header is attached. Claim owners that
may attach headers should issue IDs that satisfy both. Neither side accepts `:`.

Timestamps are RFC3339 strings with uppercase `T`, seconds, optional 1-6 digit
fraction and explicit `Z` or numeric offset. Naive time, leap seconds, invalid
calendar/offset components, unknown `-00:00` offsets and UTC overflow refuse.
`expires_at` must be strictly later than `created_at`. Wire spelling is preserved
for hashing; time comparisons convert to UTC. Validation does not consult now.

Inputs are bounded: 65,536 canonical ASCII JSON bytes, 256 characters per string,
128 per key, 64 keys per mapping, 256 items per list, nesting depth 8 and 4,096
nodes. JSON floats, arbitrary objects, cycles and oversized integers refuse.

## Redaction, Integrity And Export

`privacy_tier` is exactly `internal_only` or `redacted`; `content_class` is an
independent nullable opaque label. `redacted` requires `redaction.applied=true`.
An applied policy requires an opaque `policy_version`; an unapplied policy
cannot claim dropped fields. `fields_dropped` contains only opaque field labels.

`CLAIM_HEADER_ALLOWLIST_DIGEST` is SHA-256 of the ASCII JSON array of sorted
allowed root names and dotted nested names, including declared lineage names.
Use the exported constant, not an invented receipt digest. It identifies this
header profile's allowlist, **not** a claim of policy execution over another
payload. The controller and observability owners retain their own policies.

The header's lowercase 64-hex `digest` is SHA-256 over the entire header minus
the root `digest` key, encoded with sorted keys, `separators=(",", ":")`,
`ensure_ascii=True`, no floats and no whitespace. All conditional declarations,
actor assertions and redaction fields are covered. Key order does not matter;
timestamp spelling and list order do. `compute_header_digest` is a bounded
serialization helper, not a structural validator, signature or MAC.

**An attacker can recompute a plain digest.** Integrity checks detect stale or
accidental alteration; they do not authenticate a card, policy execution or an
issuer. `identity_verified=true`, an envelope ID, a redaction receipt and the
validated result never substitute for Telos transport or Phylax capability
verification. No HMAC rationale/authorship kind is implemented here.

There is no reliable universal detector for a secret hidden in an arbitrary
opaque identifier. The schema excludes proof/prompt/raw-content fields and
rejects common topology/credential encodings, but callers must still supply
non-secret opaque references and apply their owning redaction policy. A caller
asserting `redacted` is not independent evidence of that assertion.

## Explicit Time And Retention Enforcement

```python
validated.require_usable(
    at: datetime, *, retention_days: int = 90, for_export: bool = False,
) -> None
```

Persistence, recall and export owners must call this at each boundary using a
trusted timezone-aware clock. It rejects time before creation, time at/after
expiry, and age at/after the configured retention limit. An instant whose own
hooks raise, or whose UTC conversion has no datetime fields, refuses with
`header.timestamp`. `retention_days` is a strict positive integer; callers pass
their explicit configuration override.
With `for_export=True`, `internal_only` always refuses. `to_mapping()` and
`canonical_json` remain available for **local** serialization and do not perform
export checks themselves. Storage owners must enforce deletion/retention clocks;
this side-effect-free module cannot purge a store it neither opens nor owns.

Header validity does not extend capability or lease expiry. A successful check
does not authorize any claim mutation, publication, deployment or service.

## Doc 69 Invariant Coverage (narrow claim header)

This module covers the common-header slice of the v2 standard, not every clause.

| Doc 69 / doc 68 invariant | Coverage |
| --- | --- |
| IC-7 Tier U no defaults | `test_every_declared_field_is_required_without_defaults` |
| IC-8 Tier C declared, not omitted | `test_every_declared_field_is_required_without_defaults`, `test_strict_types_time_and_claim_profile` |
| IC-9 double-sided card / lineage | `test_lineage_requires_different_faces_and_explicit_panels` |
| IC-10 no inherited authority; credit stays with author | `test_ic10_unknown_author_stays_unknown_and_preserves_both_faces`, `test_ic10_author_credit_and_identity_never_transfer_to_actor`, `test_ic10_verified_actor_identity_is_metadata_not_authority` |
| IC-23 tamper evidence | `test_tamper_detection_covers_every_header_panel` |

The IC-10 tests are contract/characterization tests for the header profile: the
validator has no defaulting, credit-transfer, or authority-grant path to invert.
They were sensitivity-checked by temporarily introducing each bad behavior
(unknown->active, author->actor id replacement, principal bypass when
`identity_verified`, and temporary credit/authority attributes), observing
failures, then restoring the implementation.

## Profile Decisions Requiring Integration Review

Doc 69 does not fix a concrete header wire version, canonical byte encoding,
allowlist-digest domain, retention-configuration name, lineage projection
bindings or the schemas of non-claim conditionals. This module proposes the
narrow exact rules above rather than silently accepting arbitrary metadata.
Adapters must bind this profile explicitly; do not claim universal validation
for authorship, status, delivery, rounds or unresolved conditional payloads.
Supporting those later requires their owners' schemas and focused tests, not
relaxing this validator. No legacy schema, native claim schema, global runtime,
package export or serving path is changed by this module.
