"""Strict opt-in doc 69 claim headers; metadata validation never grants authority.

Only the common header is owned here. Native claim mechanics, capability verification,
persistence and redaction-policy execution remain with their existing owners. This
stdlib-only module has no clock, environment, I/O, service or legacy-module side effects.
See ``docs/AGENT_ENVELOPE.md`` for the deliberately narrow version-1 wire profile.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import islice
from types import MappingProxyType
from typing import NoReturn, cast

MAX_HEADER_BYTES = 65_536
MAX_LIST_ITEMS = 256
MAX_MAPPING_KEYS = 64
DEFAULT_RETENTION_DAYS = 90

_ROOT_FIELDS = frozenset({
    "envelope_id", "envelope_schema_version", "envelope_kind", "created_at", "expires_at",
    "privacy_tier", "author", "actor", "redaction", "correlation", "content_class",
    "lineage", "takeover", "superseded_ref", "round_ref", "supersedes_round_ref",
    "out_of_scope_refs", "stop_condition_detail_refs", "pr_url", "monitorability", "digest",
})
_PANELS = {
    "author": frozenset({"agent_id", "model", "availability"}),
    "actor": frozenset({"agent_id", "instance_id", "identity_verified", "principal_id"}),
    "redaction": frozenset({"applied", "policy_version", "fields_dropped", "allowlist_digest"}),
    "correlation": frozenset({"trace_id", "span_id", "run_id", "task_id", "round_ref"}),
    "lineage": frozenset({"on_behalf_of", "prior_agent", "prior_agent_status", "takeover", "superseded_ref"}),
}
_ALLOWLIST_PATHS = sorted(
    _ROOT_FIELDS | {f"{panel}.{key}" for panel, keys in _PANELS.items() for key in keys}
)
CLAIM_HEADER_ALLOWLIST_DIGEST = hashlib.sha256(
    json.dumps(_ALLOWLIST_PATHS, separators=(",", ":"), ensure_ascii=True).encode("ascii")
).hexdigest()
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z", re.ASCII)
_TOPOLOGY = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}|(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?:\Z|[.-])")
_SECRET = re.compile(r"(?:bearer|sk-|ghp_|github_pat_|akia|secret[-_]|token[-_])", re.IGNORECASE)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_STAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d"
    r"(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z", re.ASCII,
)
_AVAILABILITY = frozenset({"active", "inactive", "unknown"})


class HeaderValidationError(ValueError):
    """A stable refusal code without caller values, proof material or topology."""

    def __init__(self, code: str) -> None:
        """Retain only a module-generated refusal code for safe diagnostics."""
        super().__init__(code)
        self.code = code


def _fail(code: str) -> NoReturn:
    """Refuse without attaching arbitrary input to the diagnostic."""
    raise HeaderValidationError(f"header.{code}") from None


def _mapping_items(value: object) -> list[tuple[object, object]] | None:
    """Read a caller's mapping once, bounded; None if it is not a mapping.

    Every caller-owned hook a header can trigger runs inside this try. Whatever it raises,
    even this module's own exception type, becomes ``header.invalid``, so any refusal seen
    outside was generated here.
    """
    try:
        if not isinstance(value, Mapping):
            return None
        oversized = len(value) > MAX_MAPPING_KEYS
        items = [] if oversized else [
            (key, item) for key, item in islice(iter(value.items()), MAX_MAPPING_KEYS + 1)
        ]
    except Exception:
        _fail("invalid")
    if oversized or len(items) > MAX_MAPPING_KEYS:
        _fail("bounds")
    return items


def _json_copy(value: object, *, depth: int, budget: list[int]) -> object:
    """Detach bounded strict JSON with depth and aggregate node limits."""
    budget[0] -= 1
    if depth > 8 or budget[0] < 0:
        _fail("bounds")
    if value is None or type(value) is bool or type(value) is int:
        if type(value) is int and value.bit_length() > 64:
            _fail("bounds")
        return value
    if type(value) is str:
        if len(value) > 256:
            _fail("bounds")
        return value
    if type(value) is not list and (items := _mapping_items(value)) is not None:
        result: dict[str, object] = {}
        for key, item in items:
            if type(key) is not str or len(key) > 128:
                _fail("invalid")
            if key in result:
                _fail("invalid")
            result[key] = _json_copy(item, depth=depth + 1, budget=budget)
        return result
    if type(value) is list:
        if len(value) > MAX_LIST_ITEMS:
            _fail("bounds")
        return [_json_copy(item, depth=depth + 1, budget=budget) for item in value]
    _fail("invalid")


def _canonical(value: object) -> str:
    """Encode exact detached JSON with stable key order and no numeric coercion."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(text) > MAX_HEADER_BYTES:
        _fail("bounds")
    return text


def _detached_mapping(value: object) -> dict[str, object]:
    """Reject malformed custom mappings and suppress their arbitrary exception messages."""
    # Exact scalar and list roots are malformed, not oversized, whatever their size.
    if value is None or any(type(value) is kind for kind in (bool, int, str, list)):
        _fail("invalid")
    try:
        result = _json_copy(value, depth=0, budget=[4096])
        if not isinstance(result, dict):
            _fail("invalid")
        _canonical(result)
        return result
    except HeaderValidationError:
        raise
    except Exception:  # A hostile Mapping must not control public diagnostics.
        _fail("invalid")


def compute_header_digest(header: Mapping[str, object]) -> str:
    """Hash exact bounded JSON excluding ``digest``; this is not semantic validation or a MAC."""
    value = _detached_mapping(header)
    value.pop("digest", None)
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _panel(value: object, required: frozenset[str]) -> dict[str, object]:
    """Require every declared field and reject every extension at a schema boundary."""
    if not isinstance(value, dict) or value.keys() != required:
        _fail("fields")
    return value


def _token(value: object, *, nullable: bool = False) -> None:
    """Accept only opaque bounded labels, not prose, topology or common credential forms."""
    if value is None and nullable:
        return
    if (type(value) is not str or not _TOKEN.fullmatch(value)
            or _TOPOLOGY.search(value) or _SECRET.match(value)):
        _fail("opaque_value")


def _tokens(value: object) -> None:
    """Validate an explicitly declared bounded JSON list of opaque references."""
    if type(value) is not list:
        _fail("invalid")
    for item in value:
        _token(item)


def _aware(value: object) -> datetime:
    """Require an aware datetime and return its UTC value without reading a clock."""
    try:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            _fail("timestamp")
        utc = value.astimezone(UTC)
        if utc.utcoffset() != UTC.utcoffset(None):
            _fail("timestamp")
        # Copy into an exact datetime so later comparisons never run caller code.
        return datetime(utc.year, utc.month, utc.day, utc.hour, utc.minute, utc.second,
                        utc.microsecond, tzinfo=UTC)
    except Exception:  # A broken tzinfo must not control public diagnostics.
        _fail("timestamp")


def _timestamp(value: object) -> datetime:
    """Parse the profile's explicit-offset, seconds-resolution RFC3339 subset."""
    if type(value) is not str or not _STAMP.fullmatch(value) or value.endswith("-00:00"):
        _fail("timestamp")
    try:
        return _aware(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        _fail("timestamp")


def _freeze(value: object) -> object:
    """Recursively seal a detached JSON tree so no mutable alias survives."""
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True, slots=True, repr=False)
class ValidatedClaimHeader(Mapping[str, object]):
    """Immutable structural evidence; neither a capability nor a verified identity assertion."""

    _canonical_json: str = field(repr=False)
    _value: Mapping[str, object] = field(repr=False)

    def __getitem__(self, key: str) -> object:
        """Read one field from the recursively immutable header."""
        return self._value[key]

    def __iter__(self) -> Iterator[str]:
        """Iterate declared header field names without exposing mutable state."""
        return iter(self._value)

    def __len__(self) -> int:
        """Return the number of explicitly declared root fields."""
        return len(self._value)

    @property
    def canonical_json(self) -> str:
        """Return canonical local JSON; export additionally requires ``require_usable``."""
        return self._canonical_json

    @property
    def digest(self) -> str:
        """Return the checked digest of the complete header excluding this digest field."""
        return cast(str, self._value["digest"])

    def to_mapping(self) -> dict[str, object]:
        """Return an independent JSON-ready mapping, never a mutable validation alias."""
        return cast(dict[str, object], json.loads(self._canonical_json))

    def require_usable(
        self, at: datetime, *, retention_days: int = DEFAULT_RETENTION_DAYS, for_export: bool = False,
    ) -> None:
        """Enforce validity, configured retention and export privacy at an explicit boundary time.

        Persistence/export owners must call this on every use and enforce deletion themselves.
        Passing it still conveys no claim, principal, queue-write or deployment authority.
        """
        if type(retention_days) is not int or retention_days < 1 or type(for_export) is not bool:
            _fail("configuration")
        now = _aware(at)
        created, expires = _timestamp(self["created_at"]), _timestamp(self["expires_at"])
        if now < created or now >= expires:
            _fail("validity")
        if (now - created).days >= retention_days:
            _fail("retention_expired")
        if for_export and self["privacy_tier"] != "redacted":
            _fail("export_forbidden")


def _validate_lineage(value: dict[str, object], author_id: object, actor_id: object) -> None:
    """Validate explicit custody and matching projections without inheriting authority."""
    lineage = value["lineage"]
    if author_id == actor_id:
        if any(value[key] is not None for key in ("lineage", "takeover", "superseded_ref")):
            _fail("lineage")
        return
    panel = _panel(lineage, _PANELS["lineage"])
    for key in ("on_behalf_of", "prior_agent", "superseded_ref"):
        _token(panel[key], nullable=key != "on_behalf_of")
    status = panel["prior_agent_status"]
    if status is not None and (type(status) is not str or status not in _AVAILABILITY):
        _fail("lineage")
    if panel["takeover"] is not None and type(panel["takeover"]) is not bool:
        _fail("lineage")
    if (panel["on_behalf_of"] != author_id or value["takeover"] != panel["takeover"]
            or type(value["takeover"]) is not type(panel["takeover"])
            or value["superseded_ref"] != panel["superseded_ref"]):
        _fail("lineage")


def validate_claim_header(
    header: Mapping[str, object], *, task_id: str, principal_id: str,
) -> ValidatedClaimHeader:
    """Validate only an opted-in header against already-native-validated claim projections.

    Never pass ``None`` to represent an old native claim: its owner simply omits this call.
    No native claim fields, capability proof, clock or external authority is consumed here.
    """
    value = _panel(_detached_mapping(header), _ROOT_FIELDS)
    if value["envelope_schema_version"] != "1" or value["envelope_kind"] != "claim":
        _fail("profile")
    privacy = value["privacy_tier"]
    if type(privacy) is not str or privacy not in ("internal_only", "redacted"):
        _fail("privacy")
    _token(task_id)
    _token(principal_id)
    _token(value["envelope_id"])
    _token(value["content_class"], nullable=True)
    author = _panel(value["author"], _PANELS["author"])
    actor = _panel(value["actor"], _PANELS["actor"])
    for item in (author["agent_id"], author["model"], actor["agent_id"], actor["instance_id"]):
        _token(item)
    if type(author["availability"]) is not str or author["availability"] not in _AVAILABILITY:
        _fail("availability")
    if type(actor["identity_verified"]) is not bool:
        _fail("identity")
    _token(actor["principal_id"], nullable=True)
    correlation = _panel(value["correlation"], _PANELS["correlation"])
    for item in correlation.values():
        _token(item, nullable=True)
    if ((correlation["task_id"] is not None and correlation["task_id"] != task_id)
            or (actor["principal_id"] is not None and actor["principal_id"] != principal_id)):
        _fail("projection_mismatch")
    redaction = _panel(value["redaction"], _PANELS["redaction"])
    if type(redaction["applied"]) is not bool:
        _fail("redaction")
    _token(redaction["policy_version"], nullable=True)
    _tokens(redaction["fields_dropped"])
    if redaction["allowlist_digest"] != CLAIM_HEADER_ALLOWLIST_DIGEST:
        _fail("allowlist")
    if (privacy == "redacted" and redaction["applied"] is not True
            or redaction["applied"] and redaction["policy_version"] is None
            or not redaction["applied"] and redaction["fields_dropped"]):
        _fail("redaction")
    if _timestamp(value["expires_at"]) <= _timestamp(value["created_at"]):
        _fail("validity")
    for key in ("round_ref", "supersedes_round_ref", "pr_url", "monitorability"):
        if value[key] is not None:
            _fail("unsupported_conditional")
    if correlation["round_ref"] is not None:
        _fail("unsupported_conditional")
    for key in ("out_of_scope_refs", "stop_condition_detail_refs"):
        _tokens(value[key])
    _validate_lineage(value, author["agent_id"], actor["agent_id"])
    digest = value["digest"]
    if type(digest) is not str or not _DIGEST.fullmatch(digest):
        _fail("digest")
    if not hmac.compare_digest(digest, compute_header_digest(value)):
        _fail("digest_mismatch")
    return ValidatedClaimHeader(_canonical(value), cast(Mapping[str, object], _freeze(value)))
