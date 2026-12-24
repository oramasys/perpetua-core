"""Strict opted-in claim-header contracts, independent of controller schemas."""
from __future__ import annotations

import hashlib
import importlib
import itertools
import json
import subprocess
import sys
from collections.abc import Iterator
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def api() -> ModuleType:
    """Load the new module inside each test so missing implementation is a RED assertion."""
    try:
        return importlib.import_module("perpetua_core.agent_envelope")
    except ModuleNotFoundError as error:
        if error.name != "perpetua_core.agent_envelope":
            raise
        pytest.fail("new Core claim-header validator is not implemented")


def signed(header: dict[str, object]) -> dict[str, object]:
    """Independently hash the complete proposed wire header except its digest."""
    value = deepcopy(header)
    covered = {key: item for key, item in value.items() if key != "digest"}
    encoded = json.dumps(covered, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                         allow_nan=False).encode("ascii")
    value["digest"] = hashlib.sha256(encoded).hexdigest()
    return value


def header(api: ModuleType) -> dict[str, object]:
    """Build one fully declared claim-only profile, without native claim fields."""
    return signed({
        "envelope_id": "card-1", "envelope_schema_version": "1", "envelope_kind": "claim",
        "created_at": "2026-11-07T00:00:00Z", "expires_at": "2026-11-07T01:00:00Z",
        "privacy_tier": "redacted", "content_class": None,
        "author": {"agent_id": "author-1", "model": "model-1", "availability": "unknown"},
        "actor": {"agent_id": "author-1", "instance_id": "instance-1",
                  "identity_verified": False, "principal_id": "principal-1"},
        "redaction": {"applied": True, "policy_version": "policy-1", "fields_dropped": [],
                      "allowlist_digest": api.CLAIM_HEADER_ALLOWLIST_DIGEST},
        "correlation": {"trace_id": None, "span_id": None, "run_id": None,
                        "task_id": "task-1", "round_ref": None},
        "lineage": None, "takeover": None, "superseded_ref": None, "round_ref": None,
        "supersedes_round_ref": None, "out_of_scope_refs": [], "stop_condition_detail_refs": [],
        "pr_url": None, "monitorability": None,
    })


def locations(value: dict[str, object], prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Enumerate declared fields so every tier and nested panel is exercised."""
    for key, item in value.items():
        yield (*prefix, key)
        if isinstance(item, dict):
            yield from locations(item, (*prefix, key))


def parent(value: dict[str, object], path: tuple[str, ...]) -> dict[str, object]:
    """Locate a nested mutable fixture panel."""
    node = value
    for key in path[:-1]:
        item = node[key]
        assert isinstance(item, dict)
        node = item
    return node


def test_validated_header_is_detached_recursive_immutable_and_canonical(api: ModuleType) -> None:
    """Caller mutation and exported copies cannot alter validated evidence."""
    raw = header(api)
    result = api.validate_claim_header(raw, task_id="task-1", principal_id="principal-1")
    assert result.digest == raw["digest"] == api.compute_header_digest(raw)
    assert result.to_mapping() == raw
    assert result["author"]["availability"] == "unknown"
    with pytest.raises(TypeError):
        result["actor"]["identity_verified"] = True
    with pytest.raises((AttributeError, TypeError)):
        result.canonical_json = "{}"
    raw["author"]["agent_id"] = "changed"
    exported = result.to_mapping()
    exported["redaction"]["fields_dropped"].append("prompt")
    assert result["author"]["agent_id"] == "author-1"
    assert result["redaction"]["fields_dropped"] == ()
    assert json.loads(result.canonical_json) == header(api)


def test_every_declared_field_is_required_without_defaults(api: ModuleType) -> None:
    """Deleting any universal or explicit conditional declaration must refuse."""
    original = header(api)
    for path in locations(original):
        value = deepcopy(original)
        del parent(value, path)[path[-1]]
        if path != ("digest",):
            value = signed(value)
        with pytest.raises(api.HeaderValidationError):
            api.validate_claim_header(value, task_id="task-1", principal_id="principal-1")


@pytest.mark.parametrize("panel", [None, "actor", "author", "redaction", "correlation"])
def test_unknown_fields_refuse_without_echoing_input(api: ModuleType, panel: str | None) -> None:
    """Native claim fields and secret-bearing extensions never enter this schema."""
    value = header(api)
    target = value if panel is None else value[panel]
    target["capability_proof-private-sentinel"] = "secret-private-sentinel"
    with pytest.raises(api.HeaderValidationError) as caught:
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    assert "sentinel" not in str(caught.value)
    assert caught.value.code.startswith("header.")


@pytest.mark.parametrize(("path", "bad"), [
    (("envelope_schema_version",), 1), (("envelope_schema_version",), "2"),
    (("envelope_kind",), "delivery"), (("privacy_tier",), "public"),
    (("author", "model"), None), (("author", "availability"), "running"),
    (("actor", "identity_verified"), 1), (("actor", "identity_verified"), "true"),
    (("redaction", "applied"), 1), (("redaction", "applied"), False),
    (("redaction", "allowlist_digest"), "0" * 64),
    (("redaction", "policy_version"), None), (("redaction", "fields_dropped"), "prompt"),
    (("created_at",), "2026-11-07T00:00:00"), (("created_at",), "2026-11-07"),
    (("created_at",), "2026-11-07 00:00:00Z"), (("expires_at",), None),
    (("expires_at",), "2026-11-06T00:00:00Z"), (("expires_at",), "2026-11-07T00:00:00Z"),
    (("monitorability",), {}), (("round_ref",), "round-1"),
    (("correlation", "round_ref"), "round-1"), (("pr_url",), "https://example.test/pr/1"),
    (("takeover",), True), (("superseded_ref",), "card-old"),
])
def test_strict_types_time_and_claim_profile(api: ModuleType, path: tuple[str, ...], bad: object) -> None:
    """Rehashing a malformed header cannot make it structurally valid."""
    value = header(api)
    parent(value, path)[path[-1]] = bad
    with pytest.raises(api.HeaderValidationError):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")


@pytest.mark.parametrize("bad", ["/private/synthetic", "C:\\synthetic", "~someone", "node.local",
                                  "node.example.test", "127.0.0.1", "host:8443", "::1",
                                  "user@example.test", "Bearer-secret", "sk-private-sentinel", "x\ny"])
def test_topology_and_obvious_secret_material_are_rejected(api: ModuleType, bad: str) -> None:
    """Opaque-only header fields refuse common topology and credential encodings."""
    for path in [("envelope_id",), ("author", "agent_id"), ("author", "model"),
                 ("actor", "instance_id"), ("content_class",)]:
        value = header(api)
        parent(value, path)[path[-1]] = bad
        with pytest.raises(api.HeaderValidationError) as caught:
            api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
        assert bad not in str(caught.value)


@pytest.mark.parametrize("projection", ["task", "principal"])
def test_projection_mismatches_are_not_canonicalized_away(api: ModuleType, projection: str) -> None:
    """The caller's native claim values remain the only projection owners."""
    value = header(api)
    value["correlation" if projection == "task" else "actor"][
        "task_id" if projection == "task" else "principal_id"] = "other"
    with pytest.raises(api.HeaderValidationError, match="header.projection_mismatch"):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")


def test_null_projections_and_verified_identity_do_not_grant_authority(api: ModuleType) -> None:
    """No projection is fabricated and a verified identity is metadata, not admission."""
    value = header(api)
    value["correlation"]["task_id"] = None
    value["actor"]["principal_id"] = None
    value["actor"]["identity_verified"] = True
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    assert result["actor"]["principal_id"] is None
    assert not hasattr(result, "authorized")
    assert "principal" not in result and "capability_proof" not in result


def test_ic10_unknown_author_stays_unknown_and_preserves_both_faces(api: ModuleType) -> None:
    """IC-10: unknown availability is not defaulted and author/actor facts stay independent."""
    value = header(api)
    value["author"]["availability"] = "unknown"
    value["actor"]["identity_verified"] = True
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    assert result["author"]["availability"] == "unknown"
    assert result["author"]["agent_id"] == result["actor"]["agent_id"] == "author-1"
    assert result["actor"]["identity_verified"] is True
    assert result["lineage"] is None


def test_ic10_author_credit_and_identity_never_transfer_to_actor(api: ModuleType) -> None:
    """IC-10: a divergent actor keeps its own identity; author credit and unknown status stay behind."""
    value = header(api)
    value["author"] = {"agent_id": "author-original", "model": "model-original",
                       "availability": "unknown"}
    value["actor"] = {"agent_id": "actor-receiver", "instance_id": "instance-1",
                      "identity_verified": True, "principal_id": "principal-1"}
    value["lineage"] = {"on_behalf_of": "author-original", "prior_agent": "author-original",
                       "prior_agent_status": "unknown", "takeover": True,
                       "superseded_ref": "card-old"}
    value["takeover"] = True
    value["superseded_ref"] = "card-old"
    signed_value = signed(value)
    result = api.validate_claim_header(signed_value, task_id="task-1", principal_id="principal-1")

    assert result["author"]["agent_id"] == "author-original"
    assert result["author"]["model"] == "model-original"
    assert result["author"]["availability"] == "unknown"
    assert result["actor"]["agent_id"] == "actor-receiver"
    assert result["actor"]["identity_verified"] is True
    assert result["lineage"]["on_behalf_of"] == "author-original"
    assert set(result) == set(signed_value)
    assert "authorized" not in result and "capability_proof" not in result
    assert not hasattr(result, "author_credit")
    assert not hasattr(result, "grants_authority")


def test_ic10_verified_actor_identity_is_metadata_not_authority(api: ModuleType) -> None:
    """IC-10: identity_verified cannot substitute for native projections or extend validity."""
    value = header(api)
    value["author"]["availability"] = "unknown"
    value["actor"]["identity_verified"] = True
    value["actor"]["principal_id"] = "other-principal"
    with pytest.raises(api.HeaderValidationError, match="header.projection_mismatch"):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")

    value["actor"]["principal_id"] = "principal-1"
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    assert result["author"]["availability"] == "unknown"
    assert result["actor"]["identity_verified"] is True
    with pytest.raises(api.HeaderValidationError, match="header.validity"):
        result.require_usable(datetime(2026, 11, 7, 1, 0, tzinfo=UTC))
    assert not hasattr(result, "authorized")
    assert not hasattr(result, "authorize")
    assert not hasattr(result, "grants_authority")


def test_lineage_requires_different_faces_and_explicit_panels(api: ModuleType) -> None:
    """Authorship divergence requires a complete, author-bound custody record."""
    value = header(api)
    value["actor"]["agent_id"] = "actor-2"
    with pytest.raises(api.HeaderValidationError):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    lineage = {"on_behalf_of": "author-1", "prior_agent": "author-1",
               "prior_agent_status": "unknown", "takeover": True, "superseded_ref": "card-old"}
    value.update(lineage=lineage, takeover=True, superseded_ref="card-old")
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    assert result["author"]["availability"] == "unknown"
    for key in lineage:
        changed = deepcopy(value)
        del changed["lineage"][key]
        with pytest.raises(api.HeaderValidationError):
            api.validate_claim_header(signed(changed), task_id="task-1", principal_id="principal-1")
    for change in [{"unexpected": "x"}, {"on_behalf_of": "other"}, {"takeover": "true"},
                   {"superseded_ref": "different"}, {"prior_agent_status": "running"}]:
        changed = deepcopy(value)
        changed["lineage"].update(change)
        with pytest.raises(api.HeaderValidationError):
            api.validate_claim_header(signed(changed), task_id="task-1", principal_id="principal-1")
    value["actor"]["agent_id"] = "author-1"
    with pytest.raises(api.HeaderValidationError):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")


def test_tamper_detection_covers_every_header_panel(api: ModuleType) -> None:
    """Structurally valid metadata changes still require a new digest."""
    for path, replacement in [(('envelope_id',), "card-2"), (("author", "model"), "model-2"),
                              (("actor", "identity_verified"), True),
                              (("redaction", "fields_dropped"), ["prompt"])]:
        value = header(api)
        parent(value, path)[path[-1]] = replacement
        with pytest.raises(api.HeaderValidationError, match="header.digest_mismatch"):
            api.validate_claim_header(value, task_id="task-1", principal_id="principal-1")


def test_expiry_export_and_retention_are_explicit_deterministic_checks(api: ModuleType) -> None:
    """Consumers must enforce both retention and validity without consulting a global clock."""
    value = header(api)
    result = api.validate_claim_header(value, task_id="task-1", principal_id="principal-1")
    start = datetime(2026, 11, 7, tzinfo=UTC)
    result.require_usable(start, for_export=True)
    for at in [start - timedelta(seconds=1), start + timedelta(hours=1), start.replace(tzinfo=None)]:
        with pytest.raises(api.HeaderValidationError):
            result.require_usable(at)
    value["privacy_tier"] = "internal_only"
    value["redaction"].update(applied=False, policy_version=None)
    value["expires_at"] = "2027-11-07T00:00:00Z"
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    result.require_usable(start + timedelta(days=89))
    with pytest.raises(api.HeaderValidationError, match="header.retention_expired"):
        result.require_usable(start + timedelta(days=90))
    result.require_usable(start + timedelta(days=90), retention_days=91)
    for days in [0, -1, True, 1.5]:
        with pytest.raises(api.HeaderValidationError):
            result.require_usable(start, retention_days=days)
    with pytest.raises(api.HeaderValidationError, match="header.export_forbidden"):
        result.require_usable(start, for_export=True)


def test_non_json_and_unbounded_inputs_fail_with_safe_diagnostics(api: ModuleType) -> None:
    """Malformed structures cannot cause coercion, recursion leaks or unbounded retained evidence."""
    value = header(api)
    cycle: dict[str, object] = {}
    cycle["self"] = cycle
    for bad in [None, [], {1: "value"}, cycle, {"x": object()}, {"x": float("nan")},
                {"x": "s" * 100_000}]:
        with pytest.raises(api.HeaderValidationError):
            api.validate_claim_header(bad, task_id="task-1", principal_id="principal-1")
    value["out_of_scope_refs"] = ["ref"] * 300
    with pytest.raises(api.HeaderValidationError):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")


@pytest.mark.parametrize("stamp", ["2026-11-07T00:00:00+00:60", "2026-11-07T00:00:00+24:00",
                                  "2026-11-31T00:00:00Z", "0001-01-01T00:00:00+01:00",
                                  "2026-11-07T00:00:00-00:00"])
def test_invalid_offsets_calendar_and_utc_overflow_refuse(api: ModuleType, stamp: str) -> None:
    """RFC3339 offset components must not be silently normalized into a different time."""
    value = header(api)
    value["created_at"] = stamp
    with pytest.raises(api.HeaderValidationError):
        api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")


def test_equivalent_offsets_and_reordered_keys_remain_deterministic(api: ModuleType) -> None:
    """UTC comparisons accept aware offsets while hashes retain their exact wire spelling."""
    value = header(api)
    value.update(created_at="2026-11-07T02:00:00+02:00", expires_at="2026-11-07T03:00:00+02:00")
    value = signed(value)
    reordered = dict(reversed(list(value.items())))
    left = api.validate_claim_header(value, task_id="task-1", principal_id="principal-1")
    right = api.validate_claim_header(reordered, task_id="task-1", principal_id="principal-1")
    assert left.canonical_json == right.canonical_json
    assert set(left) == set(value) and len(left) == len(value)
    left.require_usable(datetime(2026, 11, 7, tzinfo=UTC))


class BrokenMapping(dict[str, object]):
    """An adversarial mapping whose error message must not escape validation."""

    def items(self) -> object:
        """Fail with synthetic private input to exercise diagnostic isolation."""
        raise RuntimeError("private-mapping-sentinel")


def test_bounded_json_and_hostile_mapping_failures_are_safe(api: ModuleType) -> None:
    """Bound depth, nodes, strings and integers before retaining any header evidence."""
    nested: dict[str, object] = {}
    cursor = nested
    for _ in range(10):
        child: dict[str, object] = {}
        cursor["nested"] = child
        cursor = child
    huge_nodes = {str(i): [None] * 256 for i in range(32)}
    huge_bytes = {str(i): ["x" * 256] * 256 for i in range(2)}
    for bad in [BrokenMapping(), nested, huge_nodes, huge_bytes, {"x": 2**100},
                {"x" * 129: None}, {str(i): None for i in range(65)}]:
        with pytest.raises(api.HeaderValidationError) as caught:
            api.validate_claim_header(bad, task_id="task-1", principal_id="principal-1")
        assert "sentinel" not in str(caught.value)
    value = header(api)
    value["digest"] = "invalid"
    with pytest.raises(api.HeaderValidationError, match="header.digest"):
        api.validate_claim_header(value, task_id="task-1", principal_id="principal-1")


def test_module_is_stdlib_only_even_without_package_initialization(api: ModuleType) -> None:
    """Load the exact new source with site-packages unavailable and no satellite imports."""
    script = (
        "import importlib.util,sys; "
        "spec=importlib.util.spec_from_file_location('standalone_header',sys.argv[1]); "
        "module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module; "
        "spec.loader.exec_module(module); "
        "assert not any(k.split('.')[0] in {'phylax','telos','pydantic','perpetua_core'} for k in sys.modules); "
        "print('stdlib-only')"
    )
    result = subprocess.run([sys.executable, "-I", "-S", "-c", script, str(Path(api.__file__))],
                            capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0
    assert result.stdout.strip() == "stdlib-only"


class BrokenTimezone(tzinfo):
    """A broken trusted-clock implementation must not leak arbitrary diagnostics."""

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        """Raise a synthetic private error while the boundary checks awareness."""
        raise RuntimeError("private-timezone-sentinel")


def test_clock_errors_use_safe_codes(api: ModuleType) -> None:
    """Clock timezone failures must refuse without exposing their exception message."""
    result = api.validate_claim_header(header(api), task_id="task-1", principal_id="principal-1")
    at = datetime(2026, 11, 7, tzinfo=BrokenTimezone())
    with pytest.raises(api.HeaderValidationError) as caught:
        result.require_usable(at)
    assert str(caught.value) == "header.timestamp"


class CallerRefusalMapping(dict[str, object]):
    """Mapping whose chosen hook raises the module's own public exception with caller text."""

    def __init__(self, hook: str, error: Exception) -> None:
        """Hold one field so every hook is reached, and the exception that hook raises."""
        super().__init__(field="value")
        self._hook, self._error = hook, error

    def __len__(self) -> int:
        """Raise when the length hook is the chosen one."""
        if self._hook == "len":
            raise self._error
        return super().__len__()

    def items(self) -> object:
        """Raise before iteration, or part-way through it, when chosen."""
        if self._hook == "items":
            raise self._error
        return self._partial()

    def _partial(self) -> Iterator[tuple[str, object]]:
        """Yield one valid item, then raise."""
        yield "field", "value"
        raise self._error


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("hook", ["len", "items", "iteration"])
@pytest.mark.parametrize("text", ["private-mapping-sentinel", "header.private-sentinel"])
def test_caller_raised_header_error_cannot_choose_the_diagnostic(
    api: ModuleType, hook: str, text: str, nested: bool,
) -> None:
    """A caller hook raising the public exception type gets the generic code, not its own text."""
    hostile: object = CallerRefusalMapping(hook, api.HeaderValidationError(text))
    supplied = {"author": hostile} if nested else hostile
    for call in (lambda: api.compute_header_digest(supplied),
                 lambda: api.validate_claim_header(supplied, task_id="task-1", principal_id="principal-1")):
        with pytest.raises(api.HeaderValidationError) as caught:
            call()
        assert caught.value.code == "header.invalid"
        assert str(caught.value) == "header.invalid"


def test_altered_module_refusal_cannot_carry_caller_text(api: ModuleType) -> None:
    """A hook that rewrites a genuine refusal, of its exact type, still cannot choose the text."""
    with pytest.raises(api.HeaderValidationError) as genuine:
        api.compute_header_digest({"field": "x" * 257})
    altered = genuine.value
    altered.code, altered.args = "private-mapping-sentinel", ("private-mapping-sentinel",)
    for hook in ("len", "items", "iteration"):
        with pytest.raises(api.HeaderValidationError) as caught:
            api.compute_header_digest(CallerRefusalMapping(hook, altered))
        assert (caught.value.code, str(caught.value)) == ("header.invalid", "header.invalid")


class HostileClass:
    """Object whose type probe raises caller text before any mapping method is called."""

    def __init__(self, error: Exception) -> None:
        """Keep the exception raised by the type probe."""
        self._error = error

    @property
    def __class__(self) -> type:  # type: ignore[override]
        """Raise when ``isinstance`` asks for the class."""
        raise self._error


def test_type_probe_cannot_choose_the_diagnostic(api: ModuleType) -> None:
    """Even ``isinstance`` runs caller code, at the root and nested."""
    hostile = HostileClass(api.HeaderValidationError("private-mapping-sentinel"))
    for supplied in (hostile, {"author": hostile}):
        with pytest.raises(api.HeaderValidationError) as caught:
            api.compute_header_digest(supplied)
        assert (caught.value.code, str(caught.value)) == ("header.invalid", "header.invalid")


def test_mapping_that_understates_its_length_is_still_bounded(api: ModuleType) -> None:
    """An endless items hook is cut off at the key limit instead of being consumed."""
    class Endless(dict[str, object]):
        """Claim to be empty while yielding forever."""

        def items(self) -> object:
            """Yield distinct keys without end."""
            return ((f"key-{number}", None) for number in itertools.count())

    with pytest.raises(api.HeaderValidationError, match="header.bounds"):
        api.compute_header_digest(Endless())


def test_module_refusal_codes_survive_error_cleanup(api: ModuleType) -> None:
    """Hiding caller text must not flatten this module's own specific codes."""
    with pytest.raises(api.HeaderValidationError) as caught:
        api.compute_header_digest({"field": "x" * 257})
    assert caught.value.code == "header.bounds"


@pytest.mark.parametrize("days", [1, 90, 200_000])
def test_retention_limit_is_exact_to_the_microsecond(api: ModuleType, days: int) -> None:
    """One microsecond before the limit is usable and the limit itself is not, at any length."""
    value = header(api)
    value["expires_at"] = "9999-01-01T00:00:00Z"
    result = api.validate_claim_header(signed(value), task_id="task-1", principal_id="principal-1")
    limit = datetime(2026, 11, 7, tzinfo=UTC) + timedelta(days=days)
    result.require_usable(limit - timedelta(microseconds=1), retention_days=days)
    with pytest.raises(api.HeaderValidationError, match="header.retention_expired"):
        result.require_usable(limit, retention_days=days)


@pytest.mark.parametrize(("label", "accepted"), [
    ("task-1", True), ("db01", True), ("v1.2.3", True), ("job.alpha", False), ("release-1.2.fix", False),
    ("token-rotation", False), ("secret-scan-7", False), ("sk-test", False), ("principal:one", False),
])
def test_header_ids_are_deliberately_stricter_than_native_claim_ids(
    api: ModuleType, label: str, accepted: bool,
) -> None:
    """Pin the labels a claim owner must avoid if it will ever attach a header."""
    value = header(api)
    value["correlation"]["task_id"] = label
    if accepted:
        result = api.validate_claim_header(signed(value), task_id=label, principal_id="principal-1")
        assert result["correlation"]["task_id"] == label
        return
    with pytest.raises(api.HeaderValidationError) as caught:
        api.validate_claim_header(signed(value), task_id=label, principal_id="principal-1")
    assert caught.value.code == "header.opaque_value"


def refusal(api: ModuleType, call: object) -> str:
    """Run a call that must refuse and return its code, which must also be its whole message."""
    with pytest.raises(api.HeaderValidationError) as caught:
        call()
    assert str(caught.value) == caught.value.code
    return caught.value.code


@pytest.mark.parametrize("nested", [False, True])
def test_metaclass_equality_cannot_choose_the_diagnostic(api: ModuleType, nested: bool) -> None:
    """Classifying a caller object's type never runs the type's own comparison."""
    class HostileMeta(type):
        """Metaclass whose equality raises the public exception with caller text."""

        def __eq__(cls, other: object) -> bool:
            """Raise when the type is compared by equality."""
            raise api.HeaderValidationError("private-metaclass-sentinel")

        __hash__ = type.__hash__

    class HostileDict(dict[str, object], metaclass=HostileMeta):
        """Otherwise ordinary dict built by the hostile metaclass."""

    supplied = {"author": HostileDict(x="y")} if nested else HostileDict(header(api))
    calls = (lambda: api.compute_header_digest(supplied),
             lambda: api.validate_claim_header(supplied, task_id="task-1", principal_id="principal-1"))
    for call in calls:
        try:
            call()
        except api.HeaderValidationError as error:
            # The Mapping check may also compare types; that happens inside the guard.
            assert str(error) == error.code and error.code in ("header.fields", "header.invalid")


class RepeatingMapping(dict[str, object]):
    """Mapping whose items hook yields its first key a second time."""

    def items(self) -> object:
        """Yield every item, then the first key again with another value."""
        pairs = list(super().items())
        return [*pairs, (pairs[0][0], "other")]


@pytest.mark.parametrize("nested", [False, True])
def test_repeated_mapping_key_refuses(api: ModuleType, nested: bool) -> None:
    """A key yielded twice is refused instead of silently keeping one value."""
    value = header(api)
    if nested:
        value["author"] = RepeatingMapping(value["author"])
    supplied = value if nested else RepeatingMapping(value)
    for call in (lambda: api.compute_header_digest(supplied),
                 lambda: api.validate_claim_header(supplied, task_id="task-1", principal_id="principal-1")):
        assert refusal(api, call) == "header.invalid"


@pytest.mark.parametrize("root", [None, True, 1, 2**100, 1.5, "", "s" * 300, [], [None] * 300,
                                  [{"x": "s" * 300}], object()])
def test_non_mapping_root_is_always_invalid(api: ModuleType, root: object) -> None:
    """A root that is not a mapping is malformed, whatever its size."""
    for call in (lambda: api.compute_header_digest(root),
                 lambda: api.validate_claim_header(root, task_id="task-1", principal_id="principal-1")):
        assert refusal(api, call) == "header.invalid"


@pytest.mark.parametrize("name", ["task_id", "principal_id"])
def test_hostile_native_ids_cannot_choose_the_diagnostic(api: ModuleType, name: str) -> None:
    """A str subclass or posing object as a native ID is refused without running its hooks."""
    def boom(*args: object) -> object:
        """Raise the public exception with caller text."""
        raise api.HeaderValidationError("private-id-sentinel")

    hooks = {hook: boom for hook in ("__eq__", "__ne__", "__len__", "__str__")}
    text = type("HostileText", (str,), {**hooks, "__hash__": str.__hash__})("task-1")
    posing = type("PosingText", (), {**hooks, "__class__": property(boom)})()
    for bad in (text, posing):
        ids = {"task_id": "task-1", "principal_id": "principal-1", name: bad}
        assert refusal(api, lambda: api.validate_claim_header(header(api), **ids)) == "header.opaque_value"


@pytest.mark.parametrize("name", ["retention_days", "for_export"])
def test_hostile_usage_options_cannot_choose_the_diagnostic(api: ModuleType, name: str) -> None:
    """Options are checked by exact type before any of their hooks could run."""
    def boom(*args: object) -> object:
        """Raise the public exception with caller text."""
        raise api.HeaderValidationError("private-option-sentinel")

    bad = type("HostileInt", (int,), {"__lt__": boom, "__le__": boom, "__bool__": boom})(1)
    result = api.validate_claim_header(header(api), task_id="task-1", principal_id="principal-1")
    at = datetime(2026, 11, 7, tzinfo=UTC)
    assert refusal(api, lambda: result.require_usable(at, **{name: bad})) == "header.configuration"


@pytest.mark.parametrize("hook", ["class", "tzinfo", "utcoffset", "astimezone", "zone"])
def test_hostile_clock_hooks_cannot_choose_the_diagnostic(api: ModuleType, hook: str) -> None:
    """Every hook on the supplied instant is reported as the timestamp code."""
    def boom(*args: object) -> object:
        """Raise the public exception with caller text."""
        raise api.HeaderValidationError("private-clock-sentinel")

    members = {"class": {"__class__": property(boom)}, "tzinfo": {"tzinfo": property(boom)},
               "utcoffset": {"utcoffset": boom}, "astimezone": {"astimezone": boom}, "zone": {}}
    zone = type("HostileZone", (tzinfo,), {"utcoffset": boom})() if hook == "zone" else UTC
    base = object if hook == "class" else datetime
    kind = type("HostileInstant", (base,), members[hook])
    at = kind() if hook == "class" else kind(2026, 11, 7, tzinfo=zone)
    result = api.validate_claim_header(header(api), task_id="task-1", principal_id="principal-1")
    assert refusal(api, lambda: result.require_usable(at)) == "header.timestamp"


@pytest.mark.parametrize("returns", ["plain", "subclass"])
def test_converted_instant_cannot_run_caller_arithmetic(api: ModuleType, returns: str) -> None:
    """Whatever ``astimezone`` returns, comparisons use this module's own datetime."""
    def boom(*args: object) -> object:
        """Raise the public exception with caller text."""
        raise api.HeaderValidationError("private-arithmetic-sentinel")

    hooks = {name: boom for name in ("__lt__", "__le__", "__gt__", "__ge__", "__sub__", "__rsub__")}
    if returns == "plain":
        converted: object = type("HostileResult", (), hooks)()
    else:
        converted = type("HostileUtc", (datetime,), hooks)(2026, 11, 7, tzinfo=UTC)
    at = type("Instant", (datetime,), {"astimezone": lambda self, zone: converted})(2026, 11, 7, tzinfo=UTC)
    result = api.validate_claim_header(header(api), task_id="task-1", principal_id="principal-1")
    if returns == "plain":
        assert refusal(api, lambda: result.require_usable(at)) == "header.timestamp"
    else:
        result.require_usable(at)


def test_non_utc_conversion_cannot_make_an_expired_header_usable(api: ModuleType) -> None:
    """A subclass whose ``astimezone(UTC)`` returns another offset is refused, not relabelled."""
    converted = datetime(2026, 11, 7, 0, 30, tzinfo=timezone(timedelta(hours=-5)))
    at = type("Instant", (datetime,), {"astimezone": lambda self, zone: converted})(
        2026, 11, 7, 5, 30, tzinfo=UTC)
    result = api.validate_claim_header(header(api), task_id="task-1", principal_id="principal-1")
    assert refusal(api, lambda: result.require_usable(at)) == "header.timestamp"
