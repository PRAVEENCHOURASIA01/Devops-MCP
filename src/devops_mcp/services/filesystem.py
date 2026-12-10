import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.models import (
    EntryKind,
    FileContent,
    LanguageStat,
    ProjectOverview,
    ProjectSummary,
    SearchMatch,
    SearchResult,
    TreeEntry,
)
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.paths import looks_binary, read_regular_file_bytes

SEARCH_MAX_DEPTH = 32
MAX_QUERY_CHARS = 200
MAX_EXTENSION_FILTERS = 20
EXTENSION_PATTERN = re.compile(r"^\.[a-z0-9_+-]{1,15}$")

LANGUAGE_BY_EXTENSION: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".ipynb": "Jupyter Notebook",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".kt": "Kotlin",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".swift": "Swift",
    ".scala": "Scala",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".sql": "SQL",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".md": "Markdown",
    ".rst": "reStructuredText",
    ".toml": "TOML",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".json": "JSON",
    ".ini": "INI",
    ".cfg": "INI",
}
LANGUAGE_BY_FILENAME: dict[str, str] = {"Dockerfile": "Dockerfile", "Makefile": "Makefile"}


@dataclass(frozen=True)
class WalkEntry:
    path: Path
    kind: EntryKind
    depth: int
    size_bytes: int | None


@dataclass
class WalkStats:
    skipped_excluded_dirs: set[str] = field(default_factory=set)
    skipped_symlinks: int = 0
    unreadable_entries: int = 0
    truncated: bool = False


def walk_project(
    context: ServiceContext, start: Path, max_depth: int, stats: WalkStats
) -> Iterator[WalkEntry]:
    """Yield entries below start in a stable order without following symlinks."""
    guard = context.guard
    visited = 0
    pending: list[tuple[Path, int]] = [(start, 0)]
    while pending:
        directory, depth = pending.pop()
        try:
            with os.scandir(directory) as iterator:
                children = sorted(iterator, key=lambda entry: entry.name)
        except OSError:
            stats.unreadable_entries += 1
            continue
        subdirectories: list[tuple[Path, int]] = []
        for child in children:
            if visited >= context.settings.max_scanned_files:
                stats.truncated = True
                return
            child_path = Path(child.path)
            if child.is_symlink():
                stats.skipped_symlinks += 1
                visited += 1
                yield WalkEntry(child_path, "symlink", depth + 1, None)
            elif child.is_dir(follow_symlinks=False):
                if guard.is_excluded_dir_name(child.name) or guard.is_blocked(child_path):
                    stats.skipped_excluded_dirs.add(child.name)
                    continue
                visited += 1
                yield WalkEntry(child_path, "directory", depth + 1, None)
                if depth + 1 < max_depth:
                    subdirectories.append((child_path, depth + 1))
            elif child.is_file(follow_symlinks=False):
                try:
                    size = child.stat(follow_symlinks=False).st_size
                except OSError:
                    stats.unreadable_entries += 1
                    continue
                visited += 1
                yield WalkEntry(child_path, "file", depth + 1, size)
        pending.extend(reversed(subdirectories))


def language_for(path: Path) -> str | None:
    return LANGUAGE_BY_FILENAME.get(path.name) or LANGUAGE_BY_EXTENSION.get(path.suffix.lower())


def resolve_directory(context: ServiceContext, subpath: str) -> Path:
    directory = context.guard.resolve(subpath)
    if not directory.is_dir():
        raise DevOpsMCPError(ErrorCode.NOT_A_DIRECTORY, f"{subpath!r} is not a directory.")
    return directory


def inspect_project(
    context: ServiceContext, subpath: str = ".", max_depth: int | None = None
) -> ProjectOverview:
    settings = context.settings
    if max_depth is not None and max_depth < 1:
        raise DevOpsMCPError(ErrorCode.INVALID_ARGUMENT, "max_depth must be at least 1.")
    depth_limit = min(max_depth or settings.max_tree_depth, settings.max_tree_depth)
    start = resolve_directory(context, subpath)
    stats = WalkStats()
    entries: list[TreeEntry] = []
    file_count = 0
    directory_count = 0
    languages: Counter[str] = Counter()
    extensions: Counter[str] = Counter()
    for entry in walk_project(context, start, depth_limit, stats):
        if entry.kind == "file":
            file_count += 1
            extensions[entry.path.suffix.lower() or "(none)"] += 1
            language = language_for(entry.path)
            if language:
                languages[language] += 1
        elif entry.kind == "directory":
            directory_count += 1
        if len(entries) < settings.max_tree_entries:
            entries.append(
                TreeEntry(
                    path=context.guard.relative(entry.path),
                    kind=entry.kind,
                    size_bytes=entry.size_bytes,
                )
            )
    summary = ProjectSummary(
        project_name=context.guard.root.name,
        subpath=context.guard.relative(start),
        file_count=file_count,
        directory_count=directory_count,
        languages=[
            LanguageStat(language=name, file_count=count) for name, count in languages.most_common()
        ],
        extension_counts=dict(extensions.most_common()),
        skipped_excluded_dirs=sorted(stats.skipped_excluded_dirs),
        skipped_symlinks=stats.skipped_symlinks,
        scan_truncated=stats.truncated,
    )
    return ProjectOverview(
        **summary.model_dump(),
        max_depth=depth_limit,
        entries=entries,
        entries_truncated=len(entries) < file_count + directory_count + stats.skipped_symlinks,
    )


def summarize_project(context: ServiceContext) -> ProjectSummary:
    overview = inspect_project(context)
    return ProjectSummary.model_validate(
        overview.model_dump(include=set(ProjectSummary.model_fields))
    )


def decode_text(data: bytes, display_path: str) -> str:
    if looks_binary(data):
        raise DevOpsMCPError(
            ErrorCode.UNSUPPORTED_FILE_TYPE, f"{display_path!r} appears to be a binary file."
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DevOpsMCPError(
            ErrorCode.UNSUPPORTED_FILE_TYPE, f"{display_path!r} is not valid UTF-8 text."
        ) from error


def load_text_file(context: ServiceContext, path: Path) -> str:
    """Read a canonical in-root path as UTF-8 text, enforcing size and type limits."""
    display_path = context.guard.relative(path)
    max_bytes = context.settings.max_file_bytes
    if path.is_dir():
        raise DevOpsMCPError(ErrorCode.NOT_A_FILE, f"{display_path!r} is a directory.")
    if not path.is_file():
        raise DevOpsMCPError(
            ErrorCode.UNSUPPORTED_FILE_TYPE, f"{display_path!r} is not a regular file."
        )
    try:
        data = read_regular_file_bytes(path, max_bytes)
    except OSError as error:
        raise DevOpsMCPError(
            ErrorCode.UNSUPPORTED_FILE_TYPE, f"{display_path!r} could not be read safely."
        ) from error
    if len(data) > max_bytes:
        raise DevOpsMCPError(
            ErrorCode.FILE_TOO_LARGE,
            f"{display_path!r} is larger than the {max_bytes}-byte limit.",
        )
    return decode_text(data, display_path)


def read_project_file(
    context: ServiceContext,
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
) -> FileContent:
    resolved = context.guard.resolve(path)
    text = load_text_file(context, resolved)
    lines = text.splitlines(keepends=True)
    total_lines = len(lines)
    first = 1 if start_line is None else start_line
    last = total_lines if end_line is None else min(end_line, total_lines)
    if first < 1 or (end_line is not None and end_line < first):
        raise DevOpsMCPError(
            ErrorCode.INVALID_ARGUMENT, "start_line must be >= 1 and end_line >= start_line."
        )
    if first > max(total_lines, 1):
        raise DevOpsMCPError(
            ErrorCode.INVALID_ARGUMENT,
            f"start_line {first} is beyond the end of the file ({total_lines} lines).",
        )
    return FileContent(
        path=context.guard.relative(resolved),
        size_bytes=resolved.stat().st_size,
        total_lines=total_lines,
        start_line=first,
        end_line=last,
        content="".join(lines[first - 1 : last]),
    )


def normalize_extensions(extensions: list[str] | None) -> list[str]:
    if not extensions:
        return []
    if len(extensions) > MAX_EXTENSION_FILTERS:
        raise DevOpsMCPError(
            ErrorCode.INVALID_ARGUMENT, f"At most {MAX_EXTENSION_FILTERS} extensions are allowed."
        )
    normalized = []
    for raw_extension in extensions:
        extension = raw_extension.strip().lower()
        extension = extension if extension.startswith(".") else f".{extension}"
        if not EXTENSION_PATTERN.match(extension):
            raise DevOpsMCPError(
                ErrorCode.INVALID_ARGUMENT, f"Invalid extension filter {raw_extension!r}."
            )
        normalized.append(extension)
    return sorted(set(normalized))


def validate_query(query: str) -> None:
    if not query or len(query) > MAX_QUERY_CHARS or "\n" in query or "\r" in query:
        raise DevOpsMCPError(
            ErrorCode.INVALID_ARGUMENT,
            f"Query must be 1-{MAX_QUERY_CHARS} characters on a single line.",
        )


def search_codebase(
    context: ServiceContext,
    query: str,
    extensions: list[str] | None = None,
    case_sensitive: bool = False,
    max_results: int | None = None,
) -> SearchResult:
    """Literal substring search across readable text files in the project."""
    settings = context.settings
    validate_query(query)
    extension_filter = normalize_extensions(extensions)
    if max_results is not None and max_results < 1:
        raise DevOpsMCPError(ErrorCode.INVALID_ARGUMENT, "max_results must be at least 1.")
    limit = min(max_results or settings.max_search_results, settings.max_search_results)
    needle = query if case_sensitive else query.casefold()
    stats = WalkStats()
    matches: list[SearchMatch] = []
    files_scanned = 0
    files_skipped = 0
    bytes_read = 0
    truncated = False
    for entry in walk_project(context, context.guard.root, SEARCH_MAX_DEPTH, stats):
        if entry.kind != "file" or context.guard.is_blocked(entry.path):
            continue
        if extension_filter and entry.path.suffix.lower() not in extension_filter:
            continue
        read_cost = min(entry.size_bytes or 0, settings.max_file_bytes)
        if bytes_read + read_cost > settings.max_search_bytes:
            truncated = True
            break
        bytes_read += read_cost
        try:
            text = load_text_file(context, entry.path)
        except DevOpsMCPError:
            files_skipped += 1
            continue
        files_scanned += 1
        for line_number, line in enumerate(text.splitlines(), start=1):
            haystack = line if case_sensitive else line.casefold()
            if needle not in haystack:
                continue
            if len(matches) == limit:
                truncated = True
                break
            clean_line = line.rstrip()
            matches.append(
                SearchMatch(
                    path=context.guard.relative(entry.path),
                    line_number=line_number,
                    line=clean_line[: settings.max_line_chars],
                    line_truncated=len(clean_line) > settings.max_line_chars,
                )
            )
        if truncated:
            break
    return SearchResult(
        query=query,
        case_sensitive=case_sensitive,
        extensions=extension_filter,
        matches=matches,
        files_scanned=files_scanned,
        files_skipped_unreadable=files_skipped,
        truncated=truncated or stats.truncated,
    )
