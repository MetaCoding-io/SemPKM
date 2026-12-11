"""WebDAV collection classes for custom mount directories.

Mount directories appear alongside model directories at the WebDAV root.
Each mount uses a strategy (flat, by-type, by-date, by-tag, by-property)
to organize objects into a folder hierarchy driven by SPARQL queries.

Hierarchy:
  /mount-prefix/                       -> MountRootCollection
  /mount-prefix/folder/                -> StrategyFolderCollection
  /mount-prefix/folder/file.md         -> MountedResourceFile
  /mount-prefix/year/month/file.md     -> MountedResourceFile (by-date)
"""

from __future__ import annotations

import hashlib
import logging
import re

from wsgidav.dav_provider import DAVCollection
from wsgidav.dav_error import DAVError, HTTP_FORBIDDEN

from app.triplestore.sync_client import SyncTriplestoreClient
from app.vfs.cache import cached_get_member_names
from app.vfs.mount_service import MountDefinition
from app.vfs.strategies import (
    DirectoryStrategy,
    build_chain_narrowing_filter,
    build_scope_filter,
    query_date_month_folders,
    query_date_year_folders,
    query_flat_objects,
    query_has_uncategorized,
    query_objects_by_date,
    query_objects_by_property,
    query_objects_by_tag,
    query_objects_by_type,
    query_property_folders,
    query_tag_folders,
    query_type_folders,
    query_uncategorized_objects,
)
from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

_UNCATEGORIZED = "_uncategorized"

# Month name lookup for by-date folder labels
_MONTH_NAMES = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December",
}


def _slugify(text: str) -> str:
    """Convert text to a filesystem-safe slug."""
    slug = text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    slug = slug.strip("-")
    return slug or "untitled"


def _build_file_map_from_bindings(
    bindings: list[dict],
    filename_template: str | None = None,
    type_labels: dict[str, str] | None = None,
) -> dict[str, dict]:
    """Build filename -> {iri, label, type_iri} map from SPARQL bindings.

    If filename_template is provided, template variables are expanded before
    slugification. Supported variables: {title}, {date}, {type}, {id}.
    Handles slug deduplication by appending IRI hash suffix.
    """
    entries = []
    slug_counts: dict[str, int] = {}
    for b in bindings:
        iri = b["iri"]["value"]
        label = b["label"]["value"]
        type_iri = b.get("typeIri", {}).get("value", "")

        if filename_template:
            expanded = filename_template
            expanded = expanded.replace("{title}", label)
            expanded = expanded.replace("{id}", hashlib.sha256(iri.encode()).hexdigest()[:8])
            if "{date}" in expanded:
                date_val = b.get("created", {}).get("value", "")
                date_str = date_val[:10] if date_val else "undated"
                expanded = expanded.replace("{date}", date_str)
            if "{type}" in expanded:
                type_label = ""
                if type_labels and type_iri:
                    type_label = type_labels.get(type_iri, "")
                if not type_label and type_iri:
                    type_label = type_iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]
                expanded = expanded.replace("{type}", type_label or "unknown")
            slug = _slugify(expanded)
            logger.debug(
                "filename_template expanded: template=%r iri=%s slug=%s",
                filename_template, iri, slug,
            )
        else:
            slug = _slugify(label)

        slug_counts[slug] = slug_counts.get(slug, 0) + 1
        entries.append({"iri": iri, "label": label, "slug": slug, "type_iri": type_iri})

    file_map: dict[str, dict] = {}
    for entry in entries:
        slug = entry["slug"]
        if slug_counts[slug] > 1:
            iri_hash = hashlib.sha256(entry["iri"].encode()).hexdigest()[:6]
            filename = f"{slug}--{iri_hash}.md"
        else:
            filename = f"{slug}.md"
        file_map[filename] = {
            "iri": entry["iri"],
            "label": entry["label"],
            "type_iri": entry["type_iri"],
        }
    return file_map


class MountRootCollection(DAVCollection):
    """Top-level directory for a mount (e.g., /my-notes/).

    Dispatches to strategy-specific sub-collections or flat file listing.
    """

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._event_store = event_store
        if mount.is_template:
            self._strategy = DirectoryStrategy.TEMPLATE
        else:
            self._strategy = DirectoryStrategy(mount.strategy)
        self._scope_filter = build_scope_filter(mount, sync_client=client)
        # Cached file map for flat strategy
        self._flat_file_map: dict[str, dict] | None = None

    def get_member_names(self) -> list[str]:
        """Return folder names (or file names for flat/template strategy)."""
        if self._strategy == DirectoryStrategy.TEMPLATE:
            from app.vfs.template_strategy import load_template_tree_sync
            tree = load_template_tree_sync(self._mount, self._client, self._scope_filter)
            return tree.get_member_names(())

        cache_key = f"mount:{self._mount.id}:folders"

        def _load():
            strategy = self._strategy
            if strategy == DirectoryStrategy.FLAT:
                return list(self._get_flat_file_map().keys())
            elif strategy == DirectoryStrategy.BY_TYPE:
                return self._load_type_folders()
            elif strategy == DirectoryStrategy.BY_DATE:
                return self._load_date_year_folders()
            elif strategy == DirectoryStrategy.BY_TAG:
                return self._load_tag_folders()
            elif strategy == DirectoryStrategy.BY_PROPERTY:
                return self._load_property_folders()
            return []

        return cached_get_member_names(cache_key, _load)

    def get_member(self, name: str):
        """Return child collection or resource for the given name."""
        member_path = f"{self.path.rstrip('/')}/{name}"

        strategy = self._strategy
        if strategy == DirectoryStrategy.TEMPLATE:
            from app.vfs.template_strategy import load_template_tree_sync
            tree = load_template_tree_sync(self._mount, self._client, self._scope_filter)
            obj = tree.files_by_dir.get((), {}).get(name)
            if obj is not None:
                from app.vfs.mount_resource import MountedResourceFile
                return MountedResourceFile(
                    member_path,
                    self.environ,
                    self._client,
                    object_iri=obj["iri"],
                    object_label=obj["label"],
                    type_iri=obj["type_iri"],
                    event_store=self._event_store,
                    read_only=self._mount.read_only,
                    mount_id=self._mount.id,
                )
            if name in tree.folders_by_dir.get((), []):
                return TemplateFolderCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    dir_tuple=(name,),
                    template_tree=tree,
                    event_store=self._event_store,
                )
            return None

        if strategy == DirectoryStrategy.FLAT:
            # Flat: children are .md files
            obj = self._get_flat_file_map().get(name)
            if obj is None:
                return None
            from app.vfs.mount_resource import MountedResourceFile
            return MountedResourceFile(
                member_path,
                self.environ,
                self._client,
                object_iri=obj["iri"],
                object_label=obj["label"],
                type_iri=obj["type_iri"],
                event_store=self._event_store,
                read_only=self._mount.read_only,
                mount_id=self._mount.id,
            )
        else:
            # Other strategies: children are folders
            return StrategyFolderCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                folder_value=name,
                event_store=self._event_store,
            )

    # ── Strategy-specific folder loaders ──────────────────────────────

    def _get_flat_file_map(self) -> dict[str, dict]:
        """Lazily build flat file map."""
        if self._flat_file_map is None:
            sparql = query_flat_objects(self._scope_filter)
            result = self._client.query(sparql)
            self._flat_file_map = _build_file_map_from_bindings(
                result["results"]["bindings"],
                filename_template=self._mount.filename_template,
            )
        return self._flat_file_map

    def _load_type_folders(self) -> list[str]:
        sparql = query_type_folders(self._scope_filter)
        result = self._client.query(sparql)
        return list(
            dict.fromkeys(
                b["typeLabel"]["value"]
                for b in result["results"]["bindings"]
                if b.get("typeLabel", {}).get("value")
            )
        )

    def _load_date_year_folders(self) -> list[str]:
        if not self._mount.date_property:
            return []
        sparql = query_date_year_folders(self._mount.date_property, self._scope_filter)
        result = self._client.query(sparql)
        return list(
            dict.fromkeys(
                b["year"]["value"]
                for b in result["results"]["bindings"]
                if b.get("year", {}).get("value")
            )
        )

    def _load_tag_folders(self) -> list[str]:
        if not self._mount.group_by_property:
            return []
        sparql = query_tag_folders(self._mount.group_by_property, self._scope_filter)
        result = self._client.query(sparql)
        folders = list(
            dict.fromkeys(
                b["tagValue"]["value"]
                for b in result["results"]["bindings"]
                if b.get("tagValue", {}).get("value")
            )
        )
        # Check for uncategorized objects
        if self._has_uncategorized() and _UNCATEGORIZED not in folders:
            folders.append(_UNCATEGORIZED)
        return folders

    def _load_property_folders(self) -> list[str]:
        if not self._mount.group_by_property:
            return []
        sparql = query_property_folders(
            self._mount.group_by_property, self._scope_filter
        )
        result = self._client.query(sparql)
        folders = list(
            dict.fromkeys(
                b["groupLabel"]["value"]
                for b in result["results"]["bindings"]
                if b.get("groupLabel", {}).get("value")
            )
        )
        # Check for uncategorized objects
        if self._has_uncategorized() and _UNCATEGORIZED not in folders:
            folders.append(_UNCATEGORIZED)
        return folders

    def _has_uncategorized(self) -> bool:
        """Check if any objects are missing the grouping property."""
        if not self._mount.group_by_property:
            return False
        sparql = query_has_uncategorized(
            self._mount.group_by_property, self._scope_filter
        )
        result = self._client.query(sparql)
        return result.get("boolean", False)

    # Read-only enforcement
    def create_empty_resource(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="Creating new files via WebDAV is not supported",
        )

    def create_collection(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="MKCOL is not supported via WebDAV",
        )

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Delete not supported via WebDAV")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Move not supported via WebDAV")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "Copy not supported via WebDAV")


class TemplateFolderCollection(DAVCollection):
    """Directory node within a template-driven mount at arbitrary depth."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        dir_tuple: tuple[str, ...],
        template_tree=None,
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._dir_tuple = dir_tuple
        self._template_tree = template_tree
        self._event_store = event_store

    def _get_tree(self):
        if self._template_tree is None:
            from app.vfs.template_strategy import load_template_tree_sync
            scope_filter = build_scope_filter(self._mount, sync_client=self._client)
            self._template_tree = load_template_tree_sync(
                self._mount, self._client, scope_filter
            )
        return self._template_tree

    def get_member_names(self) -> list[str]:
        return self._get_tree().get_member_names(self._dir_tuple)

    def get_member(self, name: str):
        tree = self._get_tree()
        member_path = f"{self.path.rstrip('/')}/{name}"
        obj = tree.files_by_dir.get(self._dir_tuple, {}).get(name)
        if obj is not None:
            from app.vfs.mount_resource import MountedResourceFile
            return MountedResourceFile(
                member_path,
                self.environ,
                self._client,
                object_iri=obj["iri"],
                object_label=obj["label"],
                type_iri=obj["type_iri"],
                event_store=self._event_store,
                read_only=self._mount.read_only,
                mount_id=self._mount.id,
            )
        if name in tree.folders_by_dir.get(self._dir_tuple, []):
            return TemplateFolderCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                dir_tuple=self._dir_tuple + (name,),
                template_tree=tree,
                event_store=self._event_store,
            )
        return None

    def create_empty_resource(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="Creating new files via WebDAV is not supported",
        )

    def create_collection(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="MKCOL is not supported via WebDAV",
        )

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Delete not supported via WebDAV")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Move not supported via WebDAV")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "Copy not supported via WebDAV")


class StrategyFolderCollection(DAVCollection):
    """A subfolder within a mount (e.g., /my-notes/machine-learning/).

    folder_value holds the raw value that defines this folder:
      - by-type: type local name (e.g., "Note")
      - by-date at year level: year string (e.g., "2024")
      - by-date at month level: "MM-MonthName" (e.g., "01-January")
      - by-tag: tag literal value
      - by-property: property value label
    """

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        folder_value: str,
        parent_folder_value: str | None = None,
        chain: list[str] | None = None,
        chain_depth: int = 0,
        chain_folder_values: list[str] | None = None,
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._folder_value = folder_value
        self._parent_folder_value = parent_folder_value
        self._event_store = event_store
        self._chain = chain
        self._chain_depth = chain_depth
        self._chain_folder_values = chain_folder_values or []

        # Compute effective strategy: chain-aware or single
        if chain is not None:
            self._strategy = DirectoryStrategy(chain[chain_depth])
        else:
            self._strategy = DirectoryStrategy(mount.strategy)

        # Compute terminal status
        if chain is not None:
            self._is_terminal = chain_depth >= len(chain) - 1
        else:
            # Non-chain: terminal unless it's by-date at year level (existing behavior)
            self._is_terminal = not (
                self._strategy == DirectoryStrategy.BY_DATE
                and self._parent_folder_value is None
            )

        # Build scope filter with cumulative chain narrowing
        self._scope_filter = self._build_cumulative_scope_filter()
        self._file_map: dict[str, dict] | None = None

    def _build_cumulative_scope_filter(self) -> str:
        """Build scope filter combining base scope + all parent chain narrowing filters."""
        base_filter = build_scope_filter(self._mount, sync_client=self._client)
        if self._chain is None:
            return base_filter

        parts = [base_filter] if base_filter else []
        # Add narrowing from each parent chain level
        for depth, folder_val in enumerate(self._chain_folder_values):
            strategy_at_depth = self._chain[depth]
            # For by-date, determine if this is year or month level
            parent_val = None
            if strategy_at_depth == "by-date" and depth > 0:
                # Check if previous level in chain_folder_values provides year context
                # This is a simplification — by-date in a chain uses the folder value as year
                pass
            narrowing = build_chain_narrowing_filter(
                strategy_at_depth, folder_val, self._mount,
                parent_folder_value=parent_val,
            )
            if narrowing:
                parts.append(narrowing)
                logger.debug(
                    "Chain narrowing at depth %d (strategy=%s, value=%s): %s",
                    depth, strategy_at_depth, folder_val, narrowing,
                )

        return "\n  ".join(parts)

    def get_member_names(self) -> list[str]:
        """Return file names or sub-folder names."""
        strategy = self._strategy

        # ── Chain-aware dispatch ──
        if self._chain is not None:
            if self._is_terminal:
                # Terminal chain depth: return files
                cache_key = f"mount:{self._mount.id}:chain:{self._chain_depth}:{self._folder_value}:files"

                def _load():
                    return list(self._ensure_file_map().keys())

                return cached_get_member_names(cache_key, _load)
            else:
                # Non-terminal: return sub-folder names using NEXT strategy's folder query
                next_strategy = DirectoryStrategy(self._chain[self._chain_depth + 1])
                cache_key = f"mount:{self._mount.id}:chain:{self._chain_depth}:{self._folder_value}:subfolders"

                def _load_subfolders():
                    return self._load_chain_subfolders(next_strategy)

                return cached_get_member_names(cache_key, _load_subfolders)

        # ── Non-chain: existing behavior ──
        cache_key = f"mount:{self._mount.id}:{self._folder_value}:files"

        # by-date year level: return month folders, not files
        if strategy == DirectoryStrategy.BY_DATE and self._parent_folder_value is None:
            cache_key = f"mount:{self._mount.id}:{self._folder_value}:months"

            def _load_months():
                return self._load_month_folders()

            return cached_get_member_names(cache_key, _load_months)

        def _load():
            return list(self._ensure_file_map().keys())

        return cached_get_member_names(cache_key, _load)

    def get_member(self, name: str):
        """Return child resource or sub-collection."""
        member_path = f"{self.path.rstrip('/')}/{name}"

        strategy = self._strategy

        # ── Chain-aware dispatch ──
        if self._chain is not None:
            if self._is_terminal:
                # Terminal: children are .md files
                obj = self._ensure_file_map().get(name)
                if obj is None:
                    return None
                from app.vfs.mount_resource import MountedResourceFile
                return MountedResourceFile(
                    member_path,
                    self.environ,
                    self._client,
                    object_iri=obj["iri"],
                    object_label=obj["label"],
                    type_iri=obj["type_iri"],
                    event_store=self._event_store,
                    read_only=self._mount.read_only,
                    mount_id=self._mount.id,
                )
            else:
                # Non-terminal: children are sub-folders at next chain depth
                new_folder_values = self._chain_folder_values + [self._folder_value]
                return StrategyFolderCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    folder_value=name,
                    chain=self._chain,
                    chain_depth=self._chain_depth + 1,
                    chain_folder_values=new_folder_values,
                    event_store=self._event_store,
                )

        # ── Non-chain: existing behavior ──

        # by-date year level: children are month folders
        if strategy == DirectoryStrategy.BY_DATE and self._parent_folder_value is None:
            return StrategyFolderCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                folder_value=name,
                parent_folder_value=self._folder_value,  # year
                event_store=self._event_store,
            )

        # All other cases: children are .md files
        obj = self._ensure_file_map().get(name)
        if obj is None:
            return None
        from app.vfs.mount_resource import MountedResourceFile
        return MountedResourceFile(
            member_path,
            self.environ,
            self._client,
            object_iri=obj["iri"],
            object_label=obj["label"],
            type_iri=obj["type_iri"],
            event_store=self._event_store,
            read_only=self._mount.read_only,
            mount_id=self._mount.id,
        )

    def get_object_by_filename(self, filename: str) -> dict | None:
        """Return object info for a filename."""
        return self._ensure_file_map().get(filename)

    # ── File map builders ─────────────────────────────────────────────

    def _ensure_file_map(self) -> dict[str, dict]:
        """Lazily build and cache the file map."""
        if self._file_map is None:
            self._file_map = self._build_file_map()
        return self._file_map

    def _build_file_map(self) -> dict[str, dict]:
        """Build filename -> object info map for this folder's strategy.

        For chain mounts, scope narrowing from parent levels is already
        included in self._scope_filter (cumulative). Additionally, the
        current folder's own constraint is added.
        """
        strategy = self._strategy
        sf = self._scope_filter

        # Add current folder's own narrowing to the scope filter
        if self._chain is not None:
            current_narrowing = build_chain_narrowing_filter(
                self._chain[self._chain_depth],
                self._folder_value,
                self._mount,
                parent_folder_value=self._parent_folder_value,
            )
            if current_narrowing:
                sf = f"{sf}\n  {current_narrowing}" if sf else current_narrowing

        if strategy == DirectoryStrategy.BY_TYPE:
            sparql = self._build_by_type_query(sf)
        elif strategy == DirectoryStrategy.BY_DATE:
            sparql = self._build_by_date_query(sf)
        elif strategy == DirectoryStrategy.BY_TAG:
            sparql = self._build_by_tag_query(sf)
        elif strategy == DirectoryStrategy.BY_PROPERTY:
            sparql = self._build_by_property_query(sf)
        else:
            return {}

        result = self._client.query(sparql)
        return _build_file_map_from_bindings(
            result["results"]["bindings"],
            filename_template=self._mount.filename_template,
        )

    def _load_chain_subfolders(self, next_strategy: DirectoryStrategy) -> list[str]:
        """Load sub-folder names for a non-terminal chain level.

        Uses the NEXT strategy's folder query builder with the current
        cumulative scope filter + this folder's own narrowing.
        """
        sf = self._scope_filter

        # Add current folder's own narrowing
        current_narrowing = build_chain_narrowing_filter(
            self._chain[self._chain_depth],
            self._folder_value,
            self._mount,
            parent_folder_value=self._parent_folder_value,
        )
        if current_narrowing:
            sf = f"{sf}\n  {current_narrowing}" if sf else current_narrowing

        if next_strategy == DirectoryStrategy.BY_TYPE:
            sparql = query_type_folders(sf)
            result = self._client.query(sparql)
            return list(
                dict.fromkeys(
                    b["typeLabel"]["value"]
                    for b in result["results"]["bindings"]
                    if b.get("typeLabel", {}).get("value")
                )
            )

        elif next_strategy == DirectoryStrategy.BY_DATE:
            if not self._mount.date_property:
                return []
            sparql = query_date_year_folders(self._mount.date_property, sf)
            result = self._client.query(sparql)
            return list(
                dict.fromkeys(
                    b["year"]["value"]
                    for b in result["results"]["bindings"]
                    if b.get("year", {}).get("value")
                )
            )

        elif next_strategy == DirectoryStrategy.BY_TAG:
            if not self._mount.group_by_property:
                return []
            sparql = query_tag_folders(self._mount.group_by_property, sf)
            result = self._client.query(sparql)
            return list(
                dict.fromkeys(
                    b["tagValue"]["value"]
                    for b in result["results"]["bindings"]
                    if b.get("tagValue", {}).get("value")
                )
            )

        elif next_strategy == DirectoryStrategy.BY_PROPERTY:
            if not self._mount.group_by_property:
                return []
            sparql = query_property_folders(self._mount.group_by_property, sf)
            result = self._client.query(sparql)
            return list(
                dict.fromkeys(
                    b["groupLabel"]["value"]
                    for b in result["results"]["bindings"]
                    if b.get("groupLabel", {}).get("value")
                )
            )

        elif next_strategy == DirectoryStrategy.FLAT:
            # Flat at a sub-level: return files directly
            sparql = query_flat_objects(sf)
            result = self._client.query(sparql)
            fm = _build_file_map_from_bindings(
                result["results"]["bindings"],
                filename_template=self._mount.filename_template,
            )
            return list(fm.keys())

        return []

    def _build_by_type_query(self, scope_filter: str | None = None) -> str:
        """Query objects of the type matching this folder's label."""
        sf = scope_filter if scope_filter is not None else self._scope_filter
        # Resolve the type IRI from the type label
        type_iri = self._resolve_type_iri_from_label(self._folder_value)
        if type_iri:
            return query_objects_by_type(type_iri, sf)
        # Fallback: no objects
        return f"SELECT ?iri ?label ?typeIri FROM <{CURRENT_GRAPH}> WHERE {{ FILTER(false) }}"

    def _build_by_date_query(self, scope_filter: str | None = None) -> str:
        """Query objects for a specific year+month."""
        sf = scope_filter if scope_filter is not None else self._scope_filter
        if not self._mount.date_property or not self._parent_folder_value:
            return f"SELECT ?iri ?label ?typeIri FROM <{CURRENT_GRAPH}> WHERE {{ FILTER(false) }}"

        year = self._parent_folder_value
        # Parse month from "MM-MonthName" format
        month = self._parse_month_number(self._folder_value)
        if month is None:
            return f"SELECT ?iri ?label ?typeIri FROM <{CURRENT_GRAPH}> WHERE {{ FILTER(false) }}"

        return query_objects_by_date(
            self._mount.date_property, year, month, sf
        )

    def _build_by_tag_query(self, scope_filter: str | None = None) -> str:
        """Query objects with a specific tag value."""
        sf = scope_filter if scope_filter is not None else self._scope_filter
        if not self._mount.group_by_property:
            return f"SELECT ?iri ?label ?typeIri FROM <{CURRENT_GRAPH}> WHERE {{ FILTER(false) }}"

        if self._folder_value == _UNCATEGORIZED:
            return query_uncategorized_objects(
                self._mount.group_by_property, sf
            )
        return query_objects_by_tag(
            self._mount.group_by_property, self._folder_value, sf
        )

    def _build_by_property_query(self, scope_filter: str | None = None) -> str:
        """Query objects with a specific property value."""
        sf = scope_filter if scope_filter is not None else self._scope_filter
        if not self._mount.group_by_property:
            return f"SELECT ?iri ?label ?typeIri FROM <{CURRENT_GRAPH}> WHERE {{ FILTER(false) }}"

        if self._folder_value == _UNCATEGORIZED:
            return query_uncategorized_objects(
                self._mount.group_by_property, sf
            )

        # Try to resolve folder label back to IRI or literal value
        group_value, is_iri = self._resolve_group_value(self._folder_value)
        return query_objects_by_property(
            self._mount.group_by_property, group_value, is_iri, sf
        )

    # ── Helpers ───────────────────────────────────────────────────────

    def _resolve_type_iri_from_label(self, type_label: str) -> str | None:
        """Resolve type IRI from its local name label via shapes graphs."""
        result = self._client.query(
            f"""
            PREFIX sh: <http://www.w3.org/ns/shacl#>
            SELECT ?class WHERE {{
              GRAPH ?g {{
                ?shape sh:targetClass ?class .
                FILTER(STRSTARTS(STR(?g), "urn:sempkm:model:") && STRENDS(STR(?g), ":shapes"))
              }}
              FILTER(REPLACE(STR(?class), ".*[/:#]", "") = "{type_label}")
            }}
            LIMIT 1
            """
        )
        bindings = result["results"]["bindings"]
        return bindings[0]["class"]["value"] if bindings else None

    def _resolve_group_value(self, folder_label: str) -> tuple[str, bool]:
        """Resolve a folder label back to its original property value.

        Returns (value_string, is_iri). For IRI values where the label was
        derived from the IRI local name, we need to find the original IRI.
        For literal values, the label IS the value.
        """
        if not self._mount.group_by_property:
            return folder_label, False

        # Try to find an IRI value whose resolved label matches
        sparql = f"""
SELECT ?groupValue
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?iri <{self._mount.group_by_property}> ?groupValue .
  FILTER(isIRI(?groupValue))
  OPTIONAL {{ ?groupValue <http://purl.org/dc/terms/title> ?gt }}
  OPTIONAL {{ ?groupValue <http://www.w3.org/2000/01/rdf-schema#label> ?gr }}
  OPTIONAL {{ ?groupValue <http://www.w3.org/2004/02/skos/core#prefLabel> ?gs }}
  OPTIONAL {{ ?groupValue <http://xmlns.com/foaf/0.1/name> ?gf }}
  BIND(COALESCE(?gt, ?gr, ?gs, ?gf, REPLACE(STR(?groupValue), ".*[/:#]", "")) AS ?resolvedLabel)
  FILTER(STR(?resolvedLabel) = "{folder_label}")
}}
LIMIT 1
"""
        result = self._client.query(sparql)
        bindings = result["results"]["bindings"]
        if bindings:
            return bindings[0]["groupValue"]["value"], True

        # Fall back to literal match
        return folder_label, False

    def _load_month_folders(self) -> list[str]:
        """Load month folders for a by-date year folder."""
        if not self._mount.date_property:
            return []
        sparql = query_date_month_folders(
            self._mount.date_property, self._folder_value, self._scope_filter
        )
        result = self._client.query(sparql)
        folders = []
        for b in result["results"]["bindings"]:
            month_num_str = b.get("monthNum", {}).get("value", "")
            try:
                month_num = int(float(month_num_str))
                month_name = _MONTH_NAMES.get(month_num, "Unknown")
                folders.append(f"{month_num:02d}-{month_name}")
            except (ValueError, TypeError):
                continue
        return folders

    @staticmethod
    def _parse_month_number(month_folder: str) -> int | None:
        """Parse month number from 'MM-MonthName' folder format."""
        if "-" in month_folder:
            try:
                return int(month_folder.split("-")[0])
            except ValueError:
                return None
        return None

    # Read-only enforcement
    def create_empty_resource(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="Creating new files via WebDAV is not supported",
        )

    def create_collection(self, name: str):
        from app.vfs.auth import check_webdav_write_permission

        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="MKCOL is not supported via WebDAV",
        )

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Delete not supported via WebDAV")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Move not supported via WebDAV")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "Copy not supported via WebDAV")


# ══════════════════════════════════════════════════════════════════════
# Multi-Subtree VFS Projections, Write-Through & Inspector Path Mapping
# ══════════════════════════════════════════════════════════════════════

_PLACEHOLDER_TOKEN_RE = re.compile(r"\{([^{}]+)\}")
_YEAR_DIR_RE = re.compile(r"^\d{4}$")
_MONTH_DIR_RE = re.compile(r"^(0?[1-9]|1[0-2])(?:-[A-Za-z]+)?$")
_DAY_DIR_RE = re.compile(r"^(0?[1-9]|[12]\d|3[01])$")


def _extract_local_name(iri: str) -> str:
    if not iri:
        return ""
    return iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1].rsplit(":", 1)[-1]


def _sanitize_blob_filename(name: str) -> str:
    """Sanitize a non-markdown blob filename preserving its extension."""
    from pathlib import Path
    from app.vfs.template_strategy import sanitize_path_segment

    p = Path(str(name or "blob"))
    ext = p.suffix
    stem = p.stem or "blob"
    safe_stem = sanitize_path_segment(stem, fallback="blob")
    if ext:
        clean_ext = re.sub(r"[^a-zA-Z0-9.]+", "", ext)
        return f"{safe_stem}{clean_ext}"
    return safe_stem


def _build_subtree_sparql(mount: MountDefinition, subtree, scope_filter: str = "") -> str:
    """Build SPARQL query returning all objects matching ``subtree.filter`` (+ mount scope)."""
    from app.vfs.blobs import BPKM_BLOB_REF, BPKM_NS, DCTERMS_FORMAT, NFO_FILE_NAME
    from app.vfs.mount_service import compile_filter_to_sparql
    from app.vfs.strategies import _LABEL_COALESCE, _LABEL_OPTIONALS

    filter_clause = compile_filter_to_sparql(subtree.filter)
    date_prop = subtree.effective_date_property
    tag_prop = subtree.effective_tag_property

    return f"""
SELECT DISTINCT ?iri ?label ?typeIri ?created ?dateVal ?fileName ?blobRef ?mimeType
FROM <{CURRENT_GRAPH}>
WHERE {{
  ?iri a ?typeIri .
  {_LABEL_OPTIONALS}
  OPTIONAL {{ ?iri <{NFO_FILE_NAME}> ?fileName }}
  BIND(COALESCE(?t, ?r, ?s, ?sn, ?f, ?fileName, REPLACE(STR(?iri), ".*[/:#]", "")) AS ?label)
  OPTIONAL {{ ?iri <http://purl.org/dc/terms/created> ?created }}
  OPTIONAL {{ ?iri <{date_prop}> ?dateVal }}
  OPTIONAL {{ ?iri <{BPKM_BLOB_REF}> ?blobRef }}
  OPTIONAL {{ ?iri <{DCTERMS_FORMAT}> ?mimeType }}
  {scope_filter}
  {filter_clause}
  FILTER(?typeIri != <http://www.w3.org/2000/01/rdf-schema#Resource>)
}}
ORDER BY ?label
"""


def _query_subtree_extra_props_sync(
    client: SyncTriplestoreClient,
    iris: list[str],
    subtree,
) -> dict[str, dict[str, list[str]]]:
    """Fetch tag and arbitrary property values for objects in a subtree."""
    if not iris:
        return {}
    out: dict[str, dict[str, list[str]]] = {}
    for i in range(0, len(iris), 100):
        chunk = iris[i : i + 100]
        values = " ".join(f"<{iri}>" for iri in chunk)
        res = client.query(
            f"""
            SELECT ?iri ?p ?o FROM <{CURRENT_GRAPH}>
            WHERE {{
              VALUES ?iri {{ {values} }}
              ?iri ?p ?o .
            }}
            """
        )
        for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []):
            iri_val = b.get("iri", {}).get("value", "")
            pred_val = b.get("p", {}).get("value", "")
            obj_val = b.get("o", {}).get("value", "")
            if iri_val and pred_val and obj_val:
                out.setdefault(iri_val, {}).setdefault(pred_val, []).append(obj_val)
    return out


class SubtreeTree:
    """Resolved virtual directory/file tree for a single ``SubtreeSpec``."""

    def __init__(self, subtree_name: str) -> None:
        self.subtree_name = subtree_name
        self.folders_by_dir: dict[tuple[str, ...], list[str]] = {}
        self.files_by_dir: dict[tuple[str, ...], dict[str, dict]] = {}
        self.file_by_relpath: dict[tuple[str, ...], dict] = {}
        self.paths_by_iri: dict[str, list[str]] = {}

    def get_member_names(self, dir_tuple: tuple[str, ...] = ()) -> list[str]:
        subfolders = list(self.folders_by_dir.get(dir_tuple, []))
        files = list(self.files_by_dir.get(dir_tuple, {}).keys())
        return subfolders + files

    def is_folder(self, dir_tuple: tuple[str, ...]) -> bool:
        return (
            dir_tuple in self.folders_by_dir
            or dir_tuple in self.files_by_dir
            or dir_tuple == ()
        )

    def get_file(self, rel_parts: tuple[str, ...]) -> dict | None:
        return self.file_by_relpath.get(rel_parts)


def _expand_subtree_rel_dirs_for_object(
    subtree,
    *,
    iri: str,
    label: str,
    type_iri: str,
    created: str,
    date_val: str,
    file_name: str,
    is_blob: bool,
    obj_preds: dict[str, list[str]],
) -> tuple[list[tuple[str, ...]], str | None]:
    """Expand dynamic directory segments and optional filename template for one object.

    Returns ``(list_of_rel_dir_tuples, explicit_filename_template_or_None)``.
    """
    import itertools
    from pathlib import Path
    from app.vfs.template_strategy import (
        _parse_date_parts,
        _resolve_property_values,
        sanitize_path_segment,
        slugify_segment,
    )

    dyn = subtree.dynamic_pattern
    if not dyn:
        return [()], None

    segs = [s for s in dyn.split("/") if s]
    file_tpl: str | None = None
    if segs and (
        segs[-1].endswith(".md")
        or any(tok in segs[-1] for tok in ("{slug}", "{title}", "{label}", "{id}"))
    ):
        file_tpl = segs[-1]
        dir_segs = segs[:-1]
    else:
        dir_segs = segs

    year, month, day, date_full = _parse_date_parts(date_val or created)
    month_num = int(month) if month.isdigit() else 0
    month_label = f"{month_num:02d}-{_MONTH_NAMES.get(month_num, 'Unknown')}" if month_num else "undated"
    type_local = _extract_local_name(type_iri) or "unknown"
    ext = Path(file_name or (f"{label}.md" if not is_blob else "")).suffix.lstrip(".").lower() or (
        "md" if not is_blob else "bin"
    )

    tag_prop = subtree.effective_tag_property
    tags = list(obj_preds.get(tag_prop) or obj_preds.get("https://schema.org/keywords") or [])

    def _token_vals(token: str) -> list[str]:
        if token in ("YYYY", "year"):
            return [sanitize_path_segment(year, fallback="undated")]
        if token == "MM":
            return [sanitize_path_segment(month, fallback="undated")]
        if token == "month":
            return [sanitize_path_segment(month_label, fallback="undated")]
        if token in ("DD", "day"):
            return [sanitize_path_segment(day, fallback="undated")]
        if token in ("YYYY-MM-DD", "date"):
            return [sanitize_path_segment(date_full, fallback="undated")]
        if token == "type":
            return [sanitize_path_segment(type_local, fallback="unknown")]
        if token == "ext":
            return [sanitize_path_segment(ext, fallback="bin")]
        if token == "tag":
            if not tags:
                return [_UNCATEGORIZED]
            return [sanitize_path_segment(t, fallback=_UNCATEGORIZED) for t in tags[:10]]
        if token == "slug":
            return [slugify_segment(label)]
        if token in ("title", "label"):
            return [sanitize_path_segment(label, fallback="untitled")]
        if token == "id":
            return [hashlib.sha256(iri.encode()).hexdigest()[:8]]
        if token.startswith("property:"):
            spec = token[len("property:"):]
            vals = _resolve_property_values(spec, obj_preds)
            if not vals:
                return [_UNCATEGORIZED]
            return [sanitize_path_segment(v, fallback=_UNCATEGORIZED) for v in vals[:10]]
        return [_UNCATEGORIZED]

    if not dir_segs:
        return [()], file_tpl

    seg_choices: list[list[str]] = []
    for seg in dir_segs:
        matches = list(_PLACEHOLDER_TOKEN_RE.finditer(seg))
        if not matches:
            seg_choices.append([sanitize_path_segment(seg, fallback="_uncategorized")])
            continue
        choice_lists = [_token_vals(m.group(1)) for m in matches]
        static_parts = []
        pos = 0
        for m in matches:
            static_parts.append(seg[pos : m.start()])
            pos = m.end()
        static_parts.append(seg[pos:])
        expanded_seg: list[str] = []
        for combo in itertools.product(*choice_lists):
            buf = [static_parts[0]]
            for val, suf in zip(combo, static_parts[1:]):
                buf.append(val)
                buf.append(suf)
            safe = sanitize_path_segment("".join(buf), fallback="_uncategorized")
            if safe not in expanded_seg:
                expanded_seg.append(safe)
        seg_choices.append(expanded_seg or [_UNCATEGORIZED])

    dirs = [tuple(c) for c in itertools.product(*seg_choices)]
    return dirs or [()], file_tpl


def build_subtree_tree_from_bindings(
    subtree,
    bindings: list[dict],
    extra_props: dict[str, dict[str, list[str]]] | None = None,
    virtual_dirs: set[tuple[str, ...]] | None = None,
) -> SubtreeTree:
    """Build a ``SubtreeTree`` from SPARQL bindings and optional virtual MKCOL dirs."""
    from pathlib import Path
    from app.vfs.blobs import BPKM_FILE
    from app.vfs.template_strategy import slugify_segment

    tree = SubtreeTree(subtree.name)
    props_map = extra_props or {}

    # Register virtual MKCOL directories first so empty date folders exist
    for vdir in sorted(virtual_dirs or set()):
        for depth in range(len(vdir)):
            parent_dt = vdir[:depth]
            child_name = vdir[depth]
            flist = tree.folders_by_dir.setdefault(parent_dt, [])
            if child_name not in flist:
                flist.append(child_name)
        tree.folders_by_dir.setdefault(vdir, [])

    per_dir_entries: dict[tuple[str, ...], list[dict]] = {}
    stem_counts: dict[tuple[str, ...], dict[tuple[str, str], int]] = {}
    seen_iri_dir: set[tuple[tuple[str, ...], str]] = set()

    # Deduplicate multiple type rows per IRI (e.g., promoted blobs with bpkm:File + higher type)
    by_iri: dict[str, dict] = {}
    for b in bindings:
        iri = b["iri"]["value"]
        type_iri = b.get("typeIri", {}).get("value", "")
        if iri not in by_iri:
            by_iri[iri] = {
                "iri": iri,
                "label": b.get("label", {}).get("value") or _extract_local_name(iri) or "untitled",
                "type_iri": type_iri,
                "types": [type_iri] if type_iri else [],
                "created": b.get("created", {}).get("value", ""),
                "date_val": b.get("dateVal", {}).get("value", ""),
                "file_name": b.get("fileName", {}).get("value", ""),
                "blob_ref": b.get("blobRef", {}).get("value", ""),
                "mime_type": b.get("mimeType", {}).get("value", ""),
            }
        else:
            if type_iri and type_iri not in by_iri[iri]["types"]:
                by_iri[iri]["types"].append(type_iri)
            if not by_iri[iri]["blob_ref"] and b.get("blobRef", {}).get("value"):
                by_iri[iri]["blob_ref"] = b["blobRef"]["value"]
            if not by_iri[iri]["file_name"] and b.get("fileName", {}).get("value"):
                by_iri[iri]["file_name"] = b["fileName"]["value"]
            # Prefer non-File higher type as display primary type if promoted
            if by_iri[iri]["type_iri"] == BPKM_FILE and type_iri and type_iri != BPKM_FILE:
                by_iri[iri]["type_iri"] = type_iri

    for iri, obj in by_iri.items():
        is_blob = bool(obj["blob_ref"]) or (BPKM_FILE in obj["types"])
        obj_preds = props_map.get(iri, {})
        rel_dirs, file_tpl = _expand_subtree_rel_dirs_for_object(
            subtree,
            iri=iri,
            label=obj["label"],
            type_iri=obj["type_iri"],
            created=obj["created"],
            date_val=obj["date_val"],
            file_name=obj["file_name"],
            is_blob=is_blob,
            obj_preds=obj_preds,
        )

        if is_blob:
            safe_fn = _sanitize_blob_filename(obj["file_name"] or obj["label"])
            p = Path(safe_fn)
            stem, ext = p.stem or "blob", p.suffix
        else:
            if file_tpl:
                # Expand simple filename template tokens
                stem_raw = file_tpl[:-3] if file_tpl.endswith(".md") else file_tpl
                stem_raw = stem_raw.replace("{title}", obj["label"]).replace("{label}", obj["label"])
                stem_raw = stem_raw.replace("{slug}", slugify_segment(obj["label"]))
                stem_raw = stem_raw.replace("{id}", hashlib.sha256(iri.encode()).hexdigest()[:8])
                if "{YYYY-MM-DD}" in stem_raw or "{date}" in stem_raw:
                    dval = (obj["date_val"] or obj["created"] or "")[:10] or "undated"
                    stem_raw = stem_raw.replace("{YYYY-MM-DD}", dval).replace("{date}", dval)
                stem = slugify_segment(stem_raw)
            else:
                stem = _slugify(obj["label"])
            ext = ".md"

        for dt in rel_dirs:
            if (dt, iri) in seen_iri_dir:
                continue
            seen_iri_dir.add((dt, iri))

            per_dir_entries.setdefault(dt, []).append({
                "iri": iri,
                "label": obj["label"],
                "type_iri": obj["type_iri"],
                "types": obj["types"],
                "is_blob": is_blob,
                "stem": stem,
                "ext": ext,
                "mime_type": obj["mime_type"],
            })
            counts = stem_counts.setdefault(dt, {})
            counts[(stem, ext)] = counts.get((stem, ext), 0) + 1

            for depth in range(len(dt)):
                parent_dt = dt[:depth]
                child_name = dt[depth]
                flist = tree.folders_by_dir.setdefault(parent_dt, [])
                if child_name not in flist:
                    flist.append(child_name)
            tree.folders_by_dir.setdefault(dt, [])

    for dt in tree.folders_by_dir:
        tree.folders_by_dir[dt].sort()

    for dt, entries in per_dir_entries.items():
        counts = stem_counts[dt]
        fmap: dict[str, dict] = {}
        for entry in entries:
            key = (entry["stem"], entry["ext"])
            if counts[key] > 1:
                h = hashlib.sha256(entry["iri"].encode()).hexdigest()[:6]
                filename = f"{entry['stem']}--{h}{entry['ext']}"
            else:
                filename = f"{entry['stem']}{entry['ext']}"
            info = {
                "iri": entry["iri"],
                "label": entry["label"],
                "type_iri": entry["type_iri"],
                "types": entry["types"],
                "is_blob": entry["is_blob"],
                "mime_type": entry["mime_type"],
            }
            fmap[filename] = info
            tree.file_by_relpath[dt + (filename,)] = info
            rel_str = "/".join((*subtree.static_prefix, *dt, filename))
            tree.paths_by_iri.setdefault(entry["iri"], []).append(rel_str)
        tree.files_by_dir[dt] = dict(sorted(fmap.items()))

    return tree


def load_subtree_tree_sync(
    mount: MountDefinition,
    subtree,
    client: SyncTriplestoreClient,
    scope_filter: str = "",
) -> SubtreeTree:
    """Query triplestore synchronously and build ``SubtreeTree`` (with TTL cache)."""
    from app.vfs.cache import get_virtual_date_dirs, listing_cache, _cache_lock

    cache_key = f"mount:{mount.id}:subtree:{subtree.name}:tree"
    cached = listing_cache.get(cache_key)
    virtual_dirs = get_virtual_date_dirs(mount.id, subtree.name)
    if cached is not None and not virtual_dirs:
        return cached

    sparql = _build_subtree_sparql(mount, subtree, scope_filter=scope_filter)
    result = client.query(sparql)
    bindings = result.get("results", {}).get("bindings", []) if isinstance(result, dict) else []

    extra_props: dict[str, dict[str, list[str]]] = {}
    if bindings and ("{" in subtree.dynamic_pattern):
        iris = list({b["iri"]["value"] for b in bindings})
        extra_props = _query_subtree_extra_props_sync(client, iris, subtree)

    tree = build_subtree_tree_from_bindings(
        subtree,
        bindings,
        extra_props=extra_props,
        virtual_dirs=virtual_dirs,
    )
    if not virtual_dirs:
        with _cache_lock:
            listing_cache[cache_key] = tree
    return tree


def _dir_context_from_rel_dir(subtree, rel_dir: tuple[str, ...]) -> dict[str, Any]:
    """Extract semantic directory context (e.g. year/month or tag) from ``rel_dir``."""
    dyn = subtree.dynamic_pattern
    if not dyn or not rel_dir:
        return {}
    segs = [s for s in dyn.split("/") if s]
    ctx: dict[str, Any] = {}
    for seg_tpl, actual in zip(segs, rel_dir):
        if seg_tpl in ("{YYYY}", "{year}"):
            ctx["year"] = actual
        elif seg_tpl in ("{MM}", "{month}"):
            m = _MONTH_DIR_RE.match(actual)
            if m:
                ctx["month"] = int(m.group(1))
        elif seg_tpl in ("{DD}", "{day}"):
            if actual.isdigit():
                ctx["day"] = int(actual)
        elif seg_tpl == "{tag}" and actual != _UNCATEGORIZED:
            ctx["tag"] = actual
    return ctx


def _make_subtree_member_resource(
    member_path: str,
    environ: dict,
    client: SyncTriplestoreClient,
    mount: MountDefinition,
    subtree,
    obj: dict,
    event_store=None,
):
    from app.vfs.mount_resource import BlobResourceFile, MountedResourceFile

    effective_ro = bool(mount.read_only or subtree.read_only)
    if obj.get("is_blob"):
        return BlobResourceFile(
            member_path,
            environ,
            client,
            object_iri=obj["iri"],
            object_label=obj["label"],
            type_iri=obj["type_iri"],
            event_store=event_store,
            read_only=effective_ro,
            mount_id=mount.id,
            mount=mount,
            subtree=subtree,
            write_through=mount.is_write_through,
        )
    return MountedResourceFile(
        member_path,
        environ,
        client,
        object_iri=obj["iri"],
        object_label=obj["label"],
        type_iri=obj["type_iri"],
        event_store=event_store,
        read_only=effective_ro,
        mount_id=mount.id,
        mount=mount,
        subtree=subtree,
        write_through=mount.is_write_through,
        frontmatter_mode=subtree.frontmatter_mode,
        allow_arbitrary_typing=subtree.allow_arbitrary_typing,
    )


class MultiSubtreeRootCollection(DAVCollection):
    """Top-level WebDAV directory for a multi-subtree mount."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._event_store = event_store
        self._scope_filter = build_scope_filter(mount, sync_client=client)

    def _root_subtrees(self):
        return [st for st in self._mount.subtrees if st.static_prefix == ()]

    def _child_namespaces(self) -> list[str]:
        names: list[str] = []
        for st in self._mount.subtrees:
            if st.static_prefix:
                first = st.static_prefix[0]
                if first not in names:
                    names.append(first)
        return names

    def get_member_names(self) -> list[str]:
        names = self._child_namespaces()
        for st in self._root_subtrees():
            tree = load_subtree_tree_sync(self._mount, st, self._client, self._scope_filter)
            for item in tree.get_member_names(()):
                if item not in names:
                    names.append(item)
        return names

    def get_member(self, name: str):
        member_path = f"{self.path.rstrip('/')}/{name}"
        # Check exact static_prefix == (name,)
        for st in self._mount.subtrees:
            if st.static_prefix == (name,):
                return SubtreeCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    st,
                    rel_dir=(),
                    scope_filter=self._scope_filter,
                    event_store=self._event_store,
                )
        # Check namespace prefix (e.g. /Views/...)
        if any(len(st.static_prefix) > 1 and st.static_prefix[0] == name for st in self._mount.subtrees):
            return SubtreeNamespaceCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                prefix=(name,),
                scope_filter=self._scope_filter,
                event_store=self._event_store,
            )
        # Check root-level subtree members (static_prefix == ())
        for st in self._root_subtrees():
            tree = load_subtree_tree_sync(self._mount, st, self._client, self._scope_filter)
            obj = tree.files_by_dir.get((), {}).get(name)
            if obj is not None:
                return _make_subtree_member_resource(
                    member_path, self.environ, self._client, self._mount, st, obj, self._event_store
                )
            if name in tree.folders_by_dir.get((), []):
                return SubtreeCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    st,
                    rel_dir=(name,),
                    tree=tree,
                    scope_filter=self._scope_filter,
                    event_store=self._event_store,
                )
        return None

    def create_empty_resource(self, name: str):
        root_subtrees = self._root_subtrees()
        if root_subtrees:
            col = SubtreeCollection(
                self.path,
                self.environ,
                self._client,
                self._mount,
                root_subtrees[0],
                rel_dir=(),
                scope_filter=self._scope_filter,
                event_store=self._event_store,
            )
            return col.create_empty_resource(name)
        from app.vfs.auth import check_webdav_write_permission
        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="Cannot create files directly at multi-subtree mount root; place files inside a subtree folder",
        )

    def create_collection(self, name: str):
        root_subtrees = self._root_subtrees()
        if root_subtrees and root_subtrees[0].is_date_subtree:
            col = SubtreeCollection(
                self.path,
                self.environ,
                self._client,
                self._mount,
                root_subtrees[0],
                rel_dir=(),
                scope_filter=self._scope_filter,
                event_store=self._event_store,
            )
            return col.create_collection(name)
        from app.vfs.auth import check_webdav_write_permission
        check_webdav_write_permission(
            self.environ,
            read_only_mount=self._mount.read_only,
            projection_reason="MKCOL is only allowed inside date-strategy subtrees",
        )

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Cannot delete mount root via WebDAV")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Cannot move mount root via WebDAV")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "COPY is not supported via WebDAV")


class SubtreeNamespaceCollection(DAVCollection):
    """Intermediate folder grouping multiple subtrees under a shared static prefix."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        prefix: tuple[str, ...],
        scope_filter: str = "",
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._prefix = prefix
        self._scope_filter = scope_filter
        self._event_store = event_store

    def get_member_names(self) -> list[str]:
        plen = len(self._prefix)
        names: list[str] = []
        for st in self._mount.subtrees:
            if len(st.static_prefix) > plen and st.static_prefix[:plen] == self._prefix:
                seg = st.static_prefix[plen]
                if seg not in names:
                    names.append(seg)
        return names

    def get_member(self, name: str):
        next_prefix = self._prefix + (name,)
        member_path = f"{self.path.rstrip('/')}/{name}"
        for st in self._mount.subtrees:
            if st.static_prefix == next_prefix:
                return SubtreeCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    st,
                    rel_dir=(),
                    scope_filter=self._scope_filter,
                    event_store=self._event_store,
                )
        if any(
            len(st.static_prefix) > len(next_prefix) and st.static_prefix[: len(next_prefix)] == next_prefix
            for st in self._mount.subtrees
        ):
            return SubtreeNamespaceCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                prefix=next_prefix,
                scope_filter=self._scope_filter,
                event_store=self._event_store,
            )
        return None

    def create_empty_resource(self, name: str):
        raise DAVError(HTTP_FORBIDDEN, "Cannot create files in subtree namespace folder")

    def create_collection(self, name: str):
        raise DAVError(HTTP_FORBIDDEN, "MKCOL is only allowed inside date-strategy subtrees")

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Cannot delete subtree namespace folder")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Cannot move subtree namespace folder")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "COPY is not supported via WebDAV")


class SubtreeCollection(DAVCollection):
    """Collection representing a directory inside a ``SubtreeSpec``."""

    def __init__(
        self,
        path: str,
        environ: dict,
        client: SyncTriplestoreClient,
        mount: MountDefinition,
        subtree,
        *,
        rel_dir: tuple[str, ...] = (),
        tree: SubtreeTree | None = None,
        scope_filter: str = "",
        event_store=None,
    ) -> None:
        super().__init__(path, environ)
        self._client = client
        self._mount = mount
        self._subtree = subtree
        self._rel_dir = rel_dir
        self._tree = tree
        self._scope_filter = scope_filter
        self._event_store = event_store

    def _get_tree(self) -> SubtreeTree:
        if self._tree is None:
            self._tree = load_subtree_tree_sync(
                self._mount, self._subtree, self._client, self._scope_filter
            )
        return self._tree

    def get_member_names(self) -> list[str]:
        return self._get_tree().get_member_names(self._rel_dir)

    def get_member(self, name: str):
        tree = self._get_tree()
        member_path = f"{self.path.rstrip('/')}/{name}"
        obj = tree.files_by_dir.get(self._rel_dir, {}).get(name)
        if obj is not None:
            return _make_subtree_member_resource(
                member_path,
                self.environ,
                self._client,
                self._mount,
                self._subtree,
                obj,
                self._event_store,
            )
        if name in tree.folders_by_dir.get(self._rel_dir, []):
            return SubtreeCollection(
                member_path,
                self.environ,
                self._client,
                self._mount,
                self._subtree,
                rel_dir=self._rel_dir + (name,),
                tree=tree,
                scope_filter=self._scope_filter,
                event_store=self._event_store,
            )
        # Allow implicit parent bucket creation on PUT/MOVE for non-date dynamic
        # segments like {ext}, {tag}, {property} (where MKCOL is forbidden).
        if self.environ.get("REQUEST_METHOD") in ("PUT", "MOVE"):
            dyn_segs = [
                s for s in self._subtree.dynamic_pattern.split("/")
                if s and not s.endswith(".md")
            ]
            depth = len(self._rel_dir)
            if (
                depth < len(dyn_segs)
                and dyn_segs[depth] in ("{ext}", "{tag}", "{property}")
                and name
                and "/" not in name
                and not name.startswith(".")
            ):
                return SubtreeCollection(
                    member_path,
                    self.environ,
                    self._client,
                    self._mount,
                    self._subtree,
                    rel_dir=self._rel_dir + (name,),
                    tree=tree,
                    scope_filter=self._scope_filter,
                    event_store=self._event_store,
                )
        return None

    def create_empty_resource(self, name: str):
        from wsgidav.dav_error import HTTP_MEDIATYPE_NOT_SUPPORTED
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.blobs import is_markdown_filename
        from app.vfs.mount_resource import NewBlobResourceFile, NewMountedResourceFile

        check_webdav_write_permission(
            self.environ,
            read_only_mount=bool(self._mount.read_only or self._subtree.read_only),
        )

        sat = self._subtree.check_satisfiability()
        if not sat.satisfiable:
            raise DAVError(
                HTTP_FORBIDDEN,
                f"Cannot create file in read-only subtree '{self._subtree.name}': {sat.reason}",
            )

        is_md = is_markdown_filename(name, self.environ.get("CONTENT_TYPE"))
        if is_md and "markdown" not in self._subtree.accepts:
            raise DAVError(
                HTTP_MEDIATYPE_NOT_SUPPORTED,
                f"Subtree '{self._subtree.name}' does not accept markdown files (accepts: {self._subtree.accepts})",
            )
        if not is_md and "blob" not in self._subtree.accepts:
            raise DAVError(
                HTTP_MEDIATYPE_NOT_SUPPORTED,
                f"Subtree '{self._subtree.name}' does not accept non-markdown blob files (accepts: {self._subtree.accepts})",
            )

        member_path = f"{self.path.rstrip('/')}/{name}"
        dir_ctx = _dir_context_from_rel_dir(self._subtree, self._rel_dir)

        if is_md:
            return NewMountedResourceFile(
                member_path,
                self.environ,
                self._client,
                mount=self._mount,
                subtree=self._subtree,
                filename=name,
                dir_context=dir_ctx,
                event_store=self._event_store,
            )
        return NewBlobResourceFile(
            member_path,
            self.environ,
            self._client,
            mount=self._mount,
            subtree=self._subtree,
            filename=name,
            dir_context=dir_ctx,
            event_store=self._event_store,
        )

    def create_collection(self, name: str):
        from app.vfs.auth import check_webdav_write_permission
        from app.vfs.cache import register_virtual_date_dir

        check_webdav_write_permission(
            self.environ,
            read_only_mount=bool(self._mount.read_only or self._subtree.read_only),
        )

        if not self._subtree.is_date_subtree:
            raise DAVError(
                HTTP_FORBIDDEN,
                f"MKCOL is only allowed for date-strategy subtrees, not '{self._subtree.name}'",
            )

        # Validate folder name against date pattern at this depth
        dyn_segs = [s for s in self._subtree.dynamic_pattern.split("/") if s and not s.endswith(".md")]
        depth = len(self._rel_dir)
        if depth < len(dyn_segs):
            expected_tok = dyn_segs[depth]
            if expected_tok in ("{YYYY}", "{year}") and not _YEAR_DIR_RE.match(name):
                raise DAVError(
                    HTTP_FORBIDDEN,
                    f"Expected 4-digit year folder (YYYY), got '{name}'",
                )
            if expected_tok in ("{MM}", "{month}") and not _MONTH_DIR_RE.match(name):
                raise DAVError(
                    HTTP_FORBIDDEN,
                    f"Expected month folder (01-12), got '{name}'",
                )
            if expected_tok in ("{DD}", "{day}") and not _DAY_DIR_RE.match(name):
                raise DAVError(
                    HTTP_FORBIDDEN,
                    f"Expected day folder (01-31), got '{name}'",
                )

        new_rel = self._rel_dir + (name,)
        register_virtual_date_dir(self._mount.id, self._subtree.name, new_rel)
        member_path = f"{self.path.rstrip('/')}/{name}"
        return SubtreeCollection(
            member_path,
            self.environ,
            self._client,
            self._mount,
            self._subtree,
            rel_dir=new_rel,
            scope_filter=self._scope_filter,
            event_store=self._event_store,
        )

    def handle_delete(self):
        raise DAVError(HTTP_FORBIDDEN, "Deleting entire subtree directories via WebDAV is not supported")

    def handle_move(self, dest_path):
        raise DAVError(HTTP_FORBIDDEN, "Moving entire subtree directories via WebDAV is not supported")

    def handle_copy(self, dest_path, *, depth_infinity=None):
        raise DAVError(HTTP_FORBIDDEN, "COPY is not supported via WebDAV")


def resolve_subtree_for_path(mount: MountDefinition, rel_parts: list[str]):
    """Match ``rel_parts`` (parts after mount prefix) to ``(subtree, inside_parts)``."""
    best = None
    best_len = -1
    rel_tuple = tuple(rel_parts)
    for st in mount.subtrees:
        sp = st.static_prefix
        if len(rel_tuple) >= len(sp) and rel_tuple[: len(sp)] == sp:
            if len(sp) > best_len:
                best = (st, list(rel_tuple[len(sp) :]))
                best_len = len(sp)
    return best


def perform_within_subtree_move(
    *,
    src_resource,
    dest_path: str,
    client: SyncTriplestoreClient,
    mount: MountDefinition,
    src_subtree,
    event_store,
    environ: dict,
    is_blob: bool = False,
) -> bool:
    """Execute a within-subtree WebDAV MOVE (title/slug rename or date/tag reclassification).

    Blocks cross-subtree or cross-mount MOVEs with 403 Forbidden and an
    explanatory message.
    """
    from pathlib import Path
    from app.vfs.blobs import DCTERMS_TITLE, NFO_FILE_NAME
    from app.vfs.cache import clear_mount_cache
    from app.vfs.mount_resource import _stem_to_title
    from app.vfs.write import write_properties_via_event_store

    dest_parts = [p for p in dest_path.strip("/").split("/") if p]
    if dest_parts and dest_parts[0] == "dav" and mount.path != "dav":
        dest_parts = dest_parts[1:]

    if not dest_parts or dest_parts[0] != mount.path:
        raise DAVError(
            HTTP_FORBIDDEN,
            "Cross-mount MOVE is not permitted; change object semantics via the workspace UI instead.",
        )

    dest_rel = dest_parts[1:]
    matched = resolve_subtree_for_path(mount, dest_rel)
    if matched is None:
        raise DAVError(
            HTTP_FORBIDDEN,
            "Cross-subtree MOVE is not permitted; destination is outside any valid subtree.",
        )
    dest_subtree, dest_inside = matched
    if dest_subtree.name != src_subtree.name:
        raise DAVError(
            HTTP_FORBIDDEN,
            f"Cross-subtree MOVE from '{src_subtree.name}' to '{dest_subtree.name}' is not permitted; change object semantics via the workspace UI instead.",
        )
    if not dest_inside:
        raise DAVError(HTTP_FORBIDDEN, "MOVE destination must include a filename.")

    dest_filename = dest_inside[-1]
    dest_dir_tuple = tuple(dest_inside[:-1])

    src_parts = [p for p in src_resource.path.strip("/").split("/") if p]
    if src_parts and src_parts[0] == "dav" and mount.path != "dav":
        src_parts = src_parts[1:]
    src_rel = src_parts[1:]
    src_matched = resolve_subtree_for_path(mount, src_rel)
    src_inside = src_matched[1] if src_matched else [src_resource.name]
    src_filename = src_inside[-1]
    src_dir_tuple = tuple(src_inside[:-1])

    props_to_patch: dict[str, object] = {}
    old_title = src_resource._object_label
    new_title: str | None = None

    # 1. Slug / filename rename
    if dest_filename != src_filename:
        if is_blob:
            props_to_patch[NFO_FILE_NAME] = dest_filename
            props_to_patch[DCTERMS_TITLE] = dest_filename
        else:
            new_title = _stem_to_title(dest_filename)
            props_to_patch[DCTERMS_TITLE] = new_title

    # 2. Folder reclassification (date or tag)
    if dest_dir_tuple != src_dir_tuple:
        dest_ctx = _dir_context_from_rel_dir(src_subtree, dest_dir_tuple)
        src_ctx = _dir_context_from_rel_dir(src_subtree, src_dir_tuple)
        if src_subtree.is_date_subtree and (dest_ctx.get("year") or dest_ctx.get("month")):
            yr = str(dest_ctx.get("year") or src_ctx.get("year") or "2026")
            mo = int(dest_ctx.get("month") or src_ctx.get("month") or 1)
            day = int(dest_ctx.get("day") or src_ctx.get("day") or 1)
            props_to_patch[src_subtree.effective_date_property] = (
                f"{yr}-{mo:02d}-{day:02d}T00:00:00+00:00"
            )
        elif dest_ctx.get("tag") and dest_ctx.get("tag") != src_ctx.get("tag"):
            tag_prop = src_subtree.effective_tag_property
            # Fetch existing tags, swap old folder tag -> new folder tag
            res = client.query(
                f"""
                SELECT ?tv FROM <{CURRENT_GRAPH}>
                WHERE {{ <{src_resource._object_iri}> <{tag_prop}> ?tv . }}
                """
            )
            cur_tags = [
                b["tv"]["value"]
                for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else [])
                if b.get("tv", {}).get("value")
            ]
            old_tag = src_ctx.get("tag")
            updated_tags = [t for t in cur_tags if t != old_tag]
            if dest_ctx["tag"] not in updated_tags:
                updated_tags.append(dest_ctx["tag"])
            props_to_patch[tag_prop] = updated_tags

    if not props_to_patch:
        return True

    user_id = environ.get("sempkm.user_id")
    user_role = environ.get("sempkm.user_role", "member")
    user_iri_str = f"urn:sempkm:user:{user_id}" if user_id else None

    write_properties_via_event_store(
        object_iri=src_resource._object_iri,
        properties=props_to_patch,
        event_store=event_store,
        user_iri=user_iri_str,
        user_role=user_role,
    )
    clear_mount_cache()

    if new_title and old_title and new_title != old_title:
        try:
            from app.vfs.wikilink_sync import propagate_title_rename_sync
            propagate_title_rename_sync(
                target_iri=src_resource._object_iri,
                old_title=old_title,
                new_title=new_title,
                client=client,
                event_store=event_store,
                user_iri=user_iri_str,
                user_role=user_role,
            )
        except Exception:
            logger.warning("Title rename propagation failed during MOVE for %s", src_resource._object_iri, exc_info=True)

    return True


def _compute_appears_at_from_data(
    *,
    object_iri: str,
    label: str,
    types: list[str],
    created: str,
    obj_preds: dict[str, list[str]],
    mounts: list[MountDefinition],
    models: list[tuple[str, list[str]]],  # (model_id, type_iris)
    blobs_info: dict[str, str],
) -> list[dict]:
    """Compute all VFS paths where ``object_iri`` appears across models and custom mounts."""
    from pathlib import Path
    from app.vfs.blobs import BPKM_FILE
    from app.vfs.mount_service import match_object_against_filter

    appears: list[dict] = []
    primary_type = next((t for t in types if t != BPKM_FILE), types[0] if types else "")
    is_blob = BPKM_FILE in types or bool(blobs_info.get("blob_ref"))
    file_name = blobs_info.get("file_name", "")

    # 1. Model mounts
    slug = _slugify(label)
    for model_id, model_types in models:
        for t in types:
            if t in model_types:
                type_label = _extract_local_name(t)
                appears.append({
                    "mount_id": f"model:{model_id}",
                    "mount_name": model_id,
                    "mount_path": model_id,
                    "subtree_name": type_label,
                    "vfs_path": f"/dav/{model_id}/{type_label}/{slug}.md",
                    "writable": False,
                })

    # 2. Custom mounts
    obj_data = {
        "iri": object_iri,
        "types": types,
        "type_iri": primary_type,
        "properties": obj_preds,
        "body": (obj_preds.get("urn:sempkm:body") or obj_preds.get("urn:sempkm:model:basic-pkm:body") or [""])[0],
    }
    for mount in mounts:
        if mount.has_subtrees:
            for st in mount.subtrees:
                if not match_object_against_filter(obj_data, st.filter):
                    continue
                date_vals = obj_preds.get(st.effective_date_property) or []
                date_val = date_vals[0] if date_vals else created
                rel_dirs, _ = _expand_subtree_rel_dirs_for_object(
                    st,
                    iri=object_iri,
                    label=label,
                    type_iri=primary_type,
                    created=created,
                    date_val=date_val,
                    file_name=file_name,
                    is_blob=is_blob,
                    obj_preds=obj_preds,
                )
                fname = _sanitize_blob_filename(file_name or label) if is_blob else f"{slug}.md"
                for dt in rel_dirs:
                    full_parts = (mount.path, *st.static_prefix, *dt, fname)
                    appears.append({
                        "mount_id": mount.id,
                        "mount_name": mount.name,
                        "mount_path": mount.path,
                        "subtree_name": st.name,
                        "vfs_path": "/dav/" + "/".join(p for p in full_parts if p),
                        "writable": not (mount.read_only or st.read_only),
                    })
        else:
            # Legacy single-strategy mount
            if mount.type_filter and not any(t in mount.type_filter for t in types):
                continue
            st = mount.effective_subtrees()[0]
            date_vals = obj_preds.get(mount.date_property or "http://purl.org/dc/terms/created") or []
            date_val = date_vals[0] if date_vals else created
            rel_dirs, _ = _expand_subtree_rel_dirs_for_object(
                st,
                iri=object_iri,
                label=label,
                type_iri=primary_type,
                created=created,
                date_val=date_val,
                file_name=file_name,
                is_blob=is_blob,
                obj_preds=obj_preds,
            )
            for dt in rel_dirs:
                full_parts = (mount.path, *dt, f"{slug}.md")
                appears.append({
                    "mount_id": mount.id,
                    "mount_name": mount.name,
                    "mount_path": mount.path,
                    "subtree_name": mount.name,
                    "vfs_path": "/dav/" + "/".join(p for p in full_parts if p),
                    "writable": not mount.read_only,
                })

    return appears


def compute_object_appears_at_sync(
    object_iri: str,
    client: SyncTriplestoreClient,
    user_iri: str = "",
) -> list[str]:
    """Return list of ``/dav/...`` VFS paths where ``object_iri`` appears."""
    from app.vfs.blobs import BPKM_BLOB_REF, NFO_FILE_NAME
    from app.vfs.mount_service import SyncMountService

    res = client.query(
        f"""
        SELECT ?p ?o FROM <{CURRENT_GRAPH}>
        WHERE {{ <{object_iri}> ?p ?o . }}
        """
    )
    types: list[str] = []
    obj_preds: dict[str, list[str]] = {}
    for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []):
        p = b.get("p", {}).get("value", "")
        o = b.get("o", {}).get("value", "")
        if not p or not o:
            continue
        if p == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type":
            if o not in types:
                types.append(o)
        else:
            obj_preds.setdefault(p, []).append(o)

    label = (
        (obj_preds.get("http://purl.org/dc/terms/title") or [None])[0]
        or (obj_preds.get("http://www.w3.org/2000/01/rdf-schema#label") or [None])[0]
        or (obj_preds.get(NFO_FILE_NAME) or [None])[0]
        or _extract_local_name(object_iri)
    )
    created = (obj_preds.get("http://purl.org/dc/terms/created") or [""])[0]
    blobs_info = {
        "blob_ref": (obj_preds.get(BPKM_BLOB_REF) or [""])[0],
        "file_name": (obj_preds.get(NFO_FILE_NAME) or [""])[0],
    }

    mounts = SyncMountService(client).list_mounts(user_iri)
    entries = _compute_appears_at_from_data(
        object_iri=object_iri,
        label=label,
        types=types,
        created=created,
        obj_preds=obj_preds,
        mounts=mounts,
        models=[],
        blobs_info=blobs_info,
    )
    return [e["vfs_path"] for e in entries]

