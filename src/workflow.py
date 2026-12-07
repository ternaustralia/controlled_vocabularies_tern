"""Command-line workflow runner for SKOS ConceptScheme and Collection processing."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable, Sequence

from rdflib import Graph
from rdflib.namespace import RDF, SKOS
from rdflib.util import guess_format
from zoneinfo import ZoneInfo

from collection_registry import DEFAULT_CONFIG as COLLECTIONS_CONFIG
from collection_registry import load_registry as load_collection_registry
from collection_registry import select_collections
from publish.exclusions import Exclusions
from publish.filters import remove_deprecated_concepts
from publish.release import prepare_release_graph
from scheme_registry import DEFAULT_CONFIG as SCHEMES_CONFIG
from scheme_registry import load_registry, select_schemes
from validation.export_validation_report import export_rows, load_violations


PROJECT_ROOT = Path(__file__).resolve().parent
PULL_SCRIPT = PROJECT_ROOT / "ingest" / "pull_skos_scheme.py"
PULL_COLLECTION_SCRIPT = PROJECT_ROOT / "ingest" / "pull_skos_collection.py"
DEFAULT_MANIFEST = PROJECT_ROOT.parent / "data" / "release-manifest.json"


class WorkflowError(Exception):
    """Domain-specific runtime error."""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        type=Path,
        default=SCHEMES_CONFIG,
        help=f"Path to scheme registry (default: {SCHEMES_CONFIG})",
    )
    common.add_argument(
        "--scheme",
        help="Run a specific scheme (registry id or concept scheme IRI)."
        " If omitted, run all registered schemes.",
    )
    common.add_argument(
        "--endpoint",
        help="Endpoint override when --scheme is provided but missing from the registry.",
    )
    common.add_argument(
        "--format",
        default="text/turtle",
        help="Serialization format to request from the endpoint (default: text/turtle).",
    )
    common.add_argument("--pull-args", default="", help="Extra arguments for the pull script.")

    pipeline = subparsers.add_parser("pipeline", parents=[common])
    pipeline.add_argument(
        "--violations-dir",
        required=True,
        type=Path,
        help="Directory where validation XLSX reports should be written.",
    )
    pipeline.add_argument(
        "--ontotools",
        default="ontotools",
        help="ontotools executable (default: ontotools).",
    )
    pipeline.add_argument(
        "--ontotools-args",
        default="",
        help="Extra ontotools arguments (quoted string).",
    )
    pipeline.add_argument("--pyshacl", default="pyshacl", help="pyshacl executable name.")
    pipeline.add_argument("--pyshacl-args", default="", help="Extra pyshacl arguments.")
    pipeline.add_argument(
        "--base-shape",
        default="shapes/scheme-basics.ttl",
        help="Baseline SHACL shapes file (auto-added for every validation run).",
    )

    pipeline.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help=f"Release manifest updated after each validated snapshot (default: {DEFAULT_MANIFEST}).",
    )

    pull = subparsers.add_parser("pull", parents=[common])

    validate = subparsers.add_parser("validate")
    validate.add_argument("snapshot", type=Path, help="Path to snapshot file")
    validate.add_argument(
        "--schemes",
        nargs="*",
        default=[],
        help="Optional list of validator files in addition to the baseline shape.",
    )
    validate.add_argument(
        "--violations-dir",
        required=True,
        type=Path,
        help="Directory where validation XLSX reports should be written.",
    )
    validate.add_argument(
        "--scheme-slug",
        help="Slug for naming the validation report. Default derived from snapshot filename.",
    )
    validate.add_argument("--pyshacl", default="pyshacl")
    validate.add_argument("--pyshacl-args", default="")
    validate.add_argument(
        "--base-shape",
        default="shapes/scheme-basics.ttl",
        help="Baseline validator applied to every run.",
    )

    normalize = subparsers.add_parser("normalize")
    normalize.add_argument("snapshot", type=Path, help="Snapshot to normalize in place")
    normalize.add_argument("--ontotools", default="ontotools")
    normalize.add_argument("--ontotools-args", default="")

    collection_common = argparse.ArgumentParser(add_help=False)
    collection_common.add_argument(
        "--config",
        type=Path,
        default=COLLECTIONS_CONFIG,
        help=f"Path to collections registry (default: {COLLECTIONS_CONFIG})",
    )
    collection_common.add_argument(
        "--collection",
        help="Run a specific collection (registry id or collection IRI)."
        " If omitted, run all registered collections.",
    )
    collection_common.add_argument(
        "--endpoint",
        help="Endpoint override when --collection is provided but missing from the registry.",
    )
    collection_common.add_argument(
        "--format",
        default="text/turtle",
        help="Serialization format to request from the endpoint (default: text/turtle).",
    )
    collection_common.add_argument(
        "--pull-args", default="", help="Extra arguments for the collection pull script."
    )
    collection_common.add_argument(
        "--max-depth",
        type=int,
        default=3,
        help="Maximum nesting depth of collection members to pull (default: 3).",
    )

    collection_pipeline = subparsers.add_parser(
        "collection-pipeline", parents=[collection_common]
    )
    collection_pipeline.add_argument(
        "--violations-dir",
        required=True,
        type=Path,
        help="Directory where validation XLSX reports should be written.",
    )
    collection_pipeline.add_argument(
        "--ontotools",
        default="ontotools",
        help="ontotools executable (default: ontotools).",
    )
    collection_pipeline.add_argument(
        "--ontotools-args",
        default="",
        help="Extra ontotools arguments (quoted string).",
    )
    collection_pipeline.add_argument(
        "--pyshacl", default="pyshacl", help="pyshacl executable name."
    )
    collection_pipeline.add_argument(
        "--pyshacl-args", default="", help="Extra pyshacl arguments."
    )
    collection_pipeline.add_argument(
        "--base-shape",
        default="shapes/collection-basics.ttl",
        help="Baseline SHACL shapes file (auto-added for every validation run).",
    )

    collection_pipeline.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help=f"Release manifest updated after each validated snapshot (default: {DEFAULT_MANIFEST}).",
    )

    collection_pull = subparsers.add_parser("collection-pull", parents=[collection_common])

    publish = subparsers.add_parser(
        "publish",
        help="Publish the validated snapshots in the release manifest to RVA.",
    )
    publish.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    publish.add_argument(
        "--environment",
        choices=("test", "prod"),
        required=True,
        help="test = demo.vocabs.ardc.edu.au, prod = vocabs.ardc.edu.au",
    )
    publish.add_argument(
        "--only",
        action="append",
        default=[],
        help="Registry id or name to publish (repeatable).",
    )
    publish.add_argument(
        "--all",
        action="store_true",
        help="Publish every manifest entry (instead of --only).",
    )
    publish.add_argument(
        "--version",
        help="RVA version title. Default: the snapshot's pull date (YYYY-MM-DD).",
    )
    publish.add_argument("--note", default=None, help="Optional RVA version note.")
    publish.add_argument(
        "--note-for",
        action="append",
        default=[],
        metavar="NAME=NOTE",
        help="Note for one entry, overriding --note (repeatable).",
    )
    publish.add_argument(
        "--dry-run",
        action="store_true",
        help="Check IDs, files and filters; don't contact RVA.",
    )
    publish.add_argument("--timeout", type=int, default=int(os.getenv("RVA_TIMEOUT", "120")))

    return parser


def _shlex_split(args: str) -> list[str]:
    return shlex.split(args) if args else []


def _run_subprocess(cmd: Sequence[str], **kwargs) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, check=True, text=True, capture_output=True, **kwargs)
    except subprocess.CalledProcessError as exc:  # pragma: no cover - passthrough
        raise WorkflowError(
            f"Command failed ({' '.join(cmd)}): {exc.stderr.strip() or exc.stdout.strip()}"
        ) from exc


def _parse_pull_output(stdout: str) -> tuple[Path, str]:
    snapshot_path: Path | None = None
    slug: str | None = None
    for line in stdout.splitlines():
        if line.startswith("SNAPSHOT_PATH="):
            snapshot_path = Path(line.split("=", 1)[1].strip())
        elif line.startswith("SCHEME_SLUG="):
            slug = line.split("=", 1)[1].strip()
        elif line.startswith("COLLECTION_SLUG="):
            slug = line.split("=", 1)[1].strip()
    if snapshot_path is None or slug is None:
        raise WorkflowError(
            "Pull script did not emit SNAPSHOT_PATH and SCHEME_SLUG/COLLECTION_SLUG metadata."
        )
    return snapshot_path, slug


def strip_deprecated_concepts_from_snapshot(snapshot: Path) -> int:
    """Remove deprecated concepts from a serialized graph on disk."""

    graph = Graph()
    try:
        graph.parse(str(snapshot))
    except Exception as exc:  # pragma: no cover - rdflib provides detailed errors
        raise WorkflowError(
            f"Failed to parse snapshot {snapshot} while stripping deprecated concepts: {exc}"
        ) from exc

    removed = remove_deprecated_concepts(graph)
    if not removed:
        return 0

    suffix = snapshot.suffix.lower().lstrip(".")
    format_hint = guess_format(suffix) or "turtle"
    serialized = graph.serialize(format=format_hint)
    snapshot.write_text(serialized, encoding="utf-8")
    return removed


def _normalize_snapshot(snapshot: Path, ontotools: str, extra_args: str) -> None:
    cmd = [ontotools, "file", "normalize"] + _shlex_split(extra_args) + [str(snapshot)]
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ttl", mode="w+") as tmp:
        tmp_path = Path(tmp.name)
        completed = subprocess.run(cmd, stdout=tmp, stderr=subprocess.PIPE, text=True)
    try:
        if completed.returncode != 0:
            raise WorkflowError(
                f"Normalization failed for {snapshot}: {completed.stderr.strip() if completed.stderr else 'unknown error'}"
            )
        if tmp_path.stat().st_size == 0:
            print(
                f"Normalization produced no output for {snapshot}; leaving snapshot unchanged."
            )
            return
        snapshot.write_text(tmp_path.read_text())
    finally:
        tmp_path.unlink(missing_ok=True)


def _run_pyshacl(
    snapshot: Path,
    validators: Iterable[Path | str],
    pyshacl_exe: str,
    extra_args: str,
) -> Path:
    validators_list = [str(Path(v)) for v in validators]
    # The pyshacl CLI only uses the last -s, so merge the validators into one file.
    shapes = Graph()
    for validator in validators_list:
        try:
            shapes.parse(validator)
        except Exception as exc:  # pragma: no cover - rdflib provides detailed errors
            raise WorkflowError(f"Failed to parse validator {validator}: {exc}") from exc
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ttl", mode="w", encoding="utf-8") as tmp:
        shapes_path = Path(tmp.name)
        tmp.write(shapes.serialize(format="turtle"))
    cmd = [pyshacl_exe, "-s", str(shapes_path)]
    cmd.extend(["-d", str(snapshot)])
    cmd.extend(_shlex_split(extra_args))
    with tempfile.NamedTemporaryFile(delete=False, suffix=".json") as tmp:
        report_path = Path(tmp.name)
    cmd.extend(["-f", "json-ld", "-o", str(report_path)])
    try:
        completed = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        shapes_path.unlink(missing_ok=True)
    if completed.returncode not in (0, 1):
        raise WorkflowError(
            f"pyshacl failed for {snapshot}: {completed.stderr.strip() or completed.stdout.strip()}"
        )
    return report_path


def _export_report(report_path: Path, slug: str, output_dir: Path) -> dict[str, int]:
    rows = load_violations(report_path)
    report_path.unlink(missing_ok=True)
    counts: dict[str, int] = {}
    for row in rows:
        severity = row[3] if len(row) > 3 else "Violation"
        counts[severity] = counts.get(severity, 0) + 1
    if rows:
        destination = export_rows(rows, slug, output_dir.expanduser())
        summary = ", ".join(f"{n} {sev}(s)" for sev, n in sorted(counts.items()))
        print(f"Validation results: {summary}. Report saved to {destination}")
        if not counts.get("Violation"):
            print("No SHACL violations; review the warnings, then it's ready for publication.")
    else:
        print("No SHACL violations detected; all good and ready for publication.")
    return counts


def _prepare_snapshot(snapshot: Path, *, kind: str, root: str, rules: Exclusions) -> None:
    """Apply the release steps (see ``publish.release``) to the snapshot in place."""

    graph = Graph()
    try:
        graph.parse(str(snapshot))
    except Exception as exc:  # pragma: no cover - rdflib provides detailed errors
        raise WorkflowError(f"Failed to parse snapshot {snapshot}: {exc}") from exc
    result = prepare_release_graph(graph, kind=kind, root=root, rules=rules)
    for line in result.lines():
        print(line)
    format_hint = guess_format(snapshot.suffix.lower().lstrip(".")) or "turtle"
    snapshot.write_text(graph.serialize(format=format_hint), encoding="utf-8")


def _snapshot_counts(snapshot: Path) -> dict[str, int]:
    graph = Graph()
    graph.parse(str(snapshot))
    return {
        "triples": len(graph),
        "concepts": len(set(graph.subjects(RDF.type, SKOS.Concept))),
        "collections": len(
            set(graph.subjects(RDF.type, SKOS.Collection))
            | set(graph.subjects(RDF.type, SKOS.OrderedCollection))
        ),
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _repo_relative(path: Path) -> str:
    """Return ``path`` relative to the repository root when possible (no local paths in the manifest)."""

    try:
        return str(path.resolve().relative_to(PROJECT_ROOT.parent))
    except ValueError:
        return str(path)


def _from_repo(ref: str) -> Path:
    path = Path(ref)
    return path if path.is_absolute() else PROJECT_ROOT.parent / path


def _record_in_manifest(
    manifest: Path,
    *,
    identifier: str,
    name: str,
    kind: str,
    config: Path,
    snapshot: Path,
    results: dict[str, int],
) -> None:
    """Record the validated snapshot; ``publish`` uploads exactly this file."""

    data = json.loads(manifest.read_text()) if manifest.exists() else {}
    data[identifier] = {
        "name": name,
        "kind": kind,
        "config": _repo_relative(config),
        "snapshot": _repo_relative(snapshot),
        "pulled": dt.datetime.now(ZoneInfo("Australia/Brisbane")).isoformat(timespec="seconds"),
        "counts": _snapshot_counts(snapshot),
        "validation": results,
        "sha256": _sha256(snapshot),
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Recorded in {manifest}: {data[identifier]['counts']}")


def _run_pull(
    endpoint: str,
    concept_scheme: str,
    request_format: str,
    extra: str,
    keep_deprecated: bool = False,
) -> tuple[Path, str]:
    cmd = [
        sys.executable,
        str(PULL_SCRIPT),
        endpoint,
        concept_scheme,
        "--format",
        request_format,
    ]
    if keep_deprecated:
        cmd.append("--keep-deprecated")
    cmd += _shlex_split(extra)
    completed = _run_subprocess(cmd)
    if completed.stdout:
        print(completed.stdout.strip())
    return _parse_pull_output(completed.stdout)


def _run_collection_pull(
    endpoint: str,
    collection: str,
    request_format: str,
    extra: str,
    max_depth: int | None,
    keep_deprecated: bool = False,
    skip_collections: Iterable[str] = (),
) -> tuple[Path, str]:
    cmd = [
        sys.executable,
        str(PULL_COLLECTION_SCRIPT),
        endpoint,
        collection,
        "--format",
        request_format,
    ]
    if max_depth is not None:
        cmd.extend(["--max-depth", str(max_depth)])
    if keep_deprecated:
        cmd.append("--keep-deprecated")
    for iri in skip_collections:
        cmd.extend(["--exclude", iri])
    cmd += _shlex_split(extra)
    completed = _run_subprocess(cmd)
    if completed.stdout:
        print(completed.stdout.strip())
    return _parse_pull_output(completed.stdout)


def _unique_validators(base_shape: Path, extras: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for path in [base_shape, *extras]:
        normalized = str(Path(path))
        if normalized not in seen:
            seen.add(normalized)
            ordered.append(normalized)
    return ordered


def do_pipeline(args: argparse.Namespace) -> int:
    registry = load_registry(args.config)
    schemes = list(select_schemes(registry, args.scheme, args.endpoint))
    if not schemes:
        raise WorkflowError("No schemes to process.")

    overall_status = 0
    for scheme in schemes:
        print(f"\n=== Processing {scheme.name or scheme.identifier} ===")
        try:
            rules = Exclusions.from_config(scheme.exclude)
            snapshot_path, slug = _run_pull(
                endpoint=scheme.endpoint,
                concept_scheme=scheme.concept_scheme,
                request_format=args.format,
                extra=args.pull_args,
                keep_deprecated=True,
            )
            _prepare_snapshot(snapshot_path, kind="scheme", root=scheme.concept_scheme, rules=rules)
            _normalize_snapshot(snapshot_path, args.ontotools, args.ontotools_args)
            validators = _unique_validators(Path(args.base_shape), scheme.validators)
            print("Using validators:")
            for validator in validators:
                print(f"  - {validator}")
            report_path = _run_pyshacl(
                snapshot=snapshot_path,
                validators=validators,
                pyshacl_exe=args.pyshacl,
                extra_args=args.pyshacl_args,
            )
            results = _export_report(report_path, slug, args.violations_dir)
            _record_in_manifest(
                args.manifest,
                identifier=scheme.identifier,
                name=scheme.name,
                kind="scheme",
                config=args.config,
                snapshot=snapshot_path,
                results=results,
            )
        except (WorkflowError, ValueError) as exc:
            overall_status = 1
            print(f"Error: {exc}", file=sys.stderr)
    return overall_status


def do_collection_pipeline(args: argparse.Namespace) -> int:
    registry = load_collection_registry(args.config)
    collections = list(select_collections(registry, args.collection, args.endpoint))
    if not collections:
        raise WorkflowError("No collections to process.")

    overall_status = 0
    for collection in collections:
        print(f"\n=== Processing {collection.name or collection.identifier} ===")
        try:
            rules = Exclusions.from_config(collection.exclude)
            snapshot_path, slug = _run_collection_pull(
                endpoint=collection.endpoint,
                collection=collection.collection,
                request_format=args.format,
                extra=args.pull_args,
                max_depth=collection.max_depth if collection.max_depth is not None else args.max_depth,
                keep_deprecated=True,
                skip_collections=rules.skip_collections,
            )
            _prepare_snapshot(
                snapshot_path, kind="collection", root=collection.collection, rules=rules
            )
            _normalize_snapshot(snapshot_path, args.ontotools, args.ontotools_args)
            validators = _unique_validators(Path(args.base_shape), collection.validators)
            print("Using validators:")
            for validator in validators:
                print(f"  - {validator}")
            report_path = _run_pyshacl(
                snapshot=snapshot_path,
                validators=validators,
                pyshacl_exe=args.pyshacl,
                extra_args=args.pyshacl_args,
            )
            results = _export_report(report_path, slug, args.violations_dir)
            _record_in_manifest(
                args.manifest,
                identifier=collection.identifier,
                name=collection.name,
                kind="collection",
                config=args.config,
                snapshot=snapshot_path,
                results=results,
            )
        except (WorkflowError, ValueError) as exc:
            overall_status = 1
            print(f"Error: {exc}", file=sys.stderr)
    return overall_status


def do_pull(args: argparse.Namespace) -> int:
    registry = load_registry(args.config)
    schemes = list(select_schemes(registry, args.scheme, args.endpoint))
    if not schemes:
        raise WorkflowError("No schemes to process.")
    for scheme in schemes:
        print(f"\n=== Pulling {scheme.identifier} ===")
        _run_pull(
            endpoint=scheme.endpoint,
            concept_scheme=scheme.concept_scheme,
            request_format=args.format,
            extra=args.pull_args,
        )
    return 0


def do_collection_pull(args: argparse.Namespace) -> int:
    registry = load_collection_registry(args.config)
    collections = list(select_collections(registry, args.collection, args.endpoint))
    if not collections:
        raise WorkflowError("No collections to process.")
    for collection in collections:
        print(f"\n=== Pulling {collection.identifier} ===")
        _run_collection_pull(
            endpoint=collection.endpoint,
            collection=collection.collection,
            request_format=args.format,
            extra=args.pull_args,
            max_depth=args.max_depth,
        )
    return 0


def do_validate(args: argparse.Namespace) -> int:
    snapshot_path = args.snapshot
    if not snapshot_path.exists():
        raise WorkflowError(f"Snapshot {snapshot_path} not found")
    removed = strip_deprecated_concepts_from_snapshot(snapshot_path)
    if removed:
        print(f"Removed {removed} deprecated concept(s) before validation.")
    slug = args.scheme_slug or snapshot_path.stem.split("_", 1)[0]
    validators = _unique_validators(Path(args.base_shape), args.schemes)
    report_path = _run_pyshacl(
        snapshot=snapshot_path,
        validators=validators,
        pyshacl_exe=args.pyshacl,
        extra_args=args.pyshacl_args,
    )
    _export_report(report_path, slug, args.violations_dir)
    return 0


def _registry_entry(kind: str, config: str, identifier: str):
    path = _from_repo(config)
    entries = load_registry(path) if kind == "scheme" else load_collection_registry(path)
    for entry in entries:
        if entry.identifier == identifier:
            return entry
    raise WorkflowError(f"{identifier} is in the manifest but not in {config}.")


def do_publish(args: argparse.Namespace) -> int:
    # Lazy import: only this subcommand needs the RVA client.
    from publish import publish_to_rva

    if not args.manifest.exists():
        raise WorkflowError(f"Manifest {args.manifest} not found. Run the pipelines first.")
    if bool(args.only) == bool(args.all):
        raise WorkflowError("Give either --only <name> (repeatable) or --all.")
    manifest = json.loads(args.manifest.read_text())
    wanted = set(args.only)
    selected = [
        (identifier, item)
        for identifier, item in sorted(manifest.items(), key=lambda kv: kv[1].get("name") or kv[0])
        if not wanted or identifier in wanted or item.get("name") in wanted
    ]
    if not selected:
        raise WorkflowError("Nothing to publish: no manifest entry matches --only.")
    notes = {}
    for pair in args.note_for:
        if "=" not in pair:
            raise WorkflowError(f"--note-for expects NAME=NOTE, got {pair!r}")
        key, value = pair.split("=", 1)
        notes[key.strip()] = value.strip()

    username = password = ""
    if not args.dry_run:
        username = publish_to_rva.resolve_required(None, "RVA_USERNAME", display="RVA username")
        password = publish_to_rva.resolve_required(None, "RVA_PASSWORD", display="RVA password")

    id_key = "demo_id" if args.environment == "test" else "prod_id"
    status = 0
    for identifier, item in selected:
        name = item.get("name") or identifier
        print(f"\n=== {name} → RVA {args.environment} ===")
        try:
            entry = _registry_entry(item["kind"], item["config"], identifier)
            vocabulary_id = str((entry.rva or {}).get(id_key) or "").strip()
            if not vocabulary_id:
                raise WorkflowError(f"No rva.{id_key} for {name} in {item['config']}.")
            web_page_url = str((entry.rva or {}).get("web_page_url") or identifier).strip()
            version = args.version or item["pulled"][:10]
            note = notes.get(name) or notes.get(identifier) or args.note
            snapshot = _from_repo(item["snapshot"])
            expected = item.get("sha256")
            if expected and _sha256(snapshot) != expected:
                raise WorkflowError(
                    f"{snapshot.name} changed after it was validated. Re-run the pipeline."
                )
            _, filter_results = publish_to_rva.assemble_payload(snapshot)
            if (
                filter_results.deprecated_concepts_removed
                or filter_results.broad_matches_removed
                or filter_results.invalid_hierarchy_links_removed
            ):
                raise WorkflowError(
                    f"Publish filters would change {snapshot.name} ({filter_results}); "
                    "it is not the validated file. Re-run the pipeline."
                )
            print(f"File: {snapshot}")
            print(f"Record {vocabulary_id}, version '{version}', web page {web_page_url}")
            if note:
                print(f"Note: {note}")
            print(f"Counts: {item.get('counts')}; validation: {item.get('validation') or 'clean'}")
            if args.dry_run:
                print("Dry run: not published.")
                continue
            publish_to_rva.publish_file(
                snapshot,
                environment=args.environment,
                username=username,
                password=password,
                vocabulary_id=vocabulary_id,
                version=version,
                web_page_url=web_page_url,
                note=note,
                timeout=args.timeout,
            )
        except (WorkflowError, SystemExit) as exc:
            status = 1
            print(f"Error: {exc}", file=sys.stderr)
    return status


def do_normalize(args: argparse.Namespace) -> int:
    snapshot_path = args.snapshot
    if not snapshot_path.exists():
        raise WorkflowError(f"Snapshot {snapshot_path} not found")
    _normalize_snapshot(snapshot_path, args.ontotools, args.ontotools_args)
    print(f"Normalized {snapshot_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    handlers = {
        "pipeline": do_pipeline,
        "collection-pipeline": do_collection_pipeline,
        "pull": do_pull,
        "collection-pull": do_collection_pull,
        "validate": do_validate,
        "normalize": do_normalize,
        "publish": do_publish,
    }

    handler = handlers[args.command]
    try:
        return handler(args)
    except WorkflowError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
