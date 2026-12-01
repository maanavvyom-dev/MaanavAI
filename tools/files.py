import ctypes
import os
import uuid
from pathlib import Path
import re
import shutil
import time
import zipfile
import xml.etree.ElementTree as ET


TEXT_EXTENSIONS = {
    ".txt", ".md", ".rst", ".py", ".js", ".ts", ".tsx", ".jsx", ".json",
    ".csv", ".tsv", ".html", ".htm", ".css", ".xml", ".yaml", ".yml",
    ".ini", ".cfg", ".log", ".ps1", ".bat", ".cmd", ".sql", ".java",
    ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".toml", ".rtf",
}


_SEARCH_SKIP_DIRS = {
    "$recycle.bin", "system volume information", "windows", "program files",
    "program files (x86)", "programdata", "windowsapps", "wpsystem", "recovery",
    "$winreagent", "perflogs", "appdata", "node_modules", ".git", ".venv",
    "venv", "__pycache__", ".cache",
}
_MAX_DIRECT_SCAN_SECONDS = 3.0
_MAX_DIRECT_SCAN_ENTRIES = 50000
_INDEX_QUERY_LIMIT = 200
_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}


def _all_drive_roots(*, include_remote=True):
    """Return mounted drive roots on Windows."""
    if os.name != "nt":
        return []
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        drive_mask = kernel32.GetLogicalDrives()
        get_drive_type = kernel32.GetDriveTypeW
        get_drive_type.argtypes = (ctypes.c_wchar_p,)
        get_drive_type.restype = ctypes.c_uint
    except (AttributeError, OSError):
        return []

    roots = []
    # DRIVE_REMOVABLE, DRIVE_FIXED, and (optionally) DRIVE_REMOTE.
    supported_types = {2, 3, 4} if include_remote else {2, 3}
    for index in range(26):
        if not drive_mask & (1 << index):
            continue
        root = f"{chr(ord('A') + index)}:\\"
        try:
            if get_drive_type(root) in supported_types and os.path.isdir(root):
                roots.append(Path(root))
        except OSError:
            continue
    return roots


def _search_roots(extra_roots=(), all_drives=False, *, include_remote=True):
    """Return standard folders, configured folders, and optional mounted drives."""
    roots = []
    candidates = [*(extra_roots or ()), *FOLDERS.values()]
    if all_drives:
        candidates.extend(_all_drive_roots(include_remote=include_remote))
    for raw in candidates:
        if not raw:
            continue
        try:
            path = Path(raw).expanduser().resolve()
            if path.is_dir() and path not in roots:
                roots.append(path)
        except (OSError, TypeError, ValueError):
            continue
    return roots


def _windows_index_search(query, *, max_results=20, filenames=True, contents=True):
    """Search Windows' local full-text index, including indexed documents/images."""
    if os.name != "nt" or not query:
        return []
    connection = None
    recordset = None
    initialized = False
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        initialized = True
        connection = win32com.client.Dispatch("ADODB.Connection")
        connection.CommandTimeout = 4
        connection.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")

        # SQL string escaping is separate from the full-text query language.
        term = str(query).strip().replace("'", "''")
        predicates = []
        if filenames:
            predicates.append(f"CONTAINS(System.ItemName, '{term}')")
        if contents:
            predicates.append(f"CONTAINS(System.Search.Contents, '{term}')")
        if not predicates:
            return []
        limit = max(1, min(int(max_results), _INDEX_QUERY_LIMIT))
        statement = (
            "SELECT TOP " + str(limit)
            + " System.ItemPathDisplay, System.Search.Rank FROM SystemIndex "
            + "WHERE scope='file:' AND (" + " OR ".join(predicates) + ") "
            + "ORDER BY System.Search.Rank DESC"
        )
        recordset, _affected = connection.Execute(statement)
        matches = []
        while not recordset.EOF and len(matches) < limit:
            path = recordset.Fields.Item("System.ItemPathDisplay").Value
            rank = recordset.Fields.Item("System.Search.Rank").Value
            if path:
                matches.append((str(path), float(rank or 0)))
            recordset.MoveNext()
        return matches
    except Exception as error:
        # Windows Search may be disabled or its index may not be ready. The
        # bounded filesystem scan below remains available in that case.
        print("Windows Search index lookup unavailable:", type(error).__name__)
        return []
    finally:
        if recordset is not None:
            try:
                recordset.Close()
            except Exception:
                pass
        if connection is not None:
            try:
                connection.Close()
            except Exception:
                pass
        if initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _name_match_score(query, name):
    """Score likely filename/folder matches above weaker partial matches."""
    query_text = str(query or "").casefold().strip()
    stem = Path(str(name)).stem.casefold()
    full_name = str(name).casefold()
    if not query_text:
        return 0
    if stem == query_text:
        return 120
    if full_name == query_text:
        return 115
    if stem.startswith(query_text):
        return 100
    if query_text in stem:
        return 90
    tokens = [token for token in re.findall(r"[\w-]+", query_text) if token]
    if tokens and all(token in full_name for token in tokens):
        return 75
    if tokens and any(token in full_name for token in tokens):
        return 50
    return 0


def _walk_entries(extra_roots=(), all_drives=False, *, max_seconds=None, max_entries=None):
    """Yield paths from accessible roots without following hidden/system links."""
    started = time.monotonic()
    visited_dirs = set()
    visited_entries = 0
    # Network locations are searched through the Windows index. Recursing a
    # mapped share can block on a sleeping/offline server, so direct scans are
    # limited to local/removable drives and folders the user explicitly added.
    for location in _search_roots(
        extra_roots, all_drives=all_drives, include_remote=False
    ):
        pending = [location]
        while pending:
            if max_seconds is not None and time.monotonic() - started >= max_seconds:
                return
            root = pending.pop()
            normalized_root = os.path.normcase(os.path.realpath(root))
            if normalized_root in visited_dirs:
                continue
            visited_dirs.add(normalized_root)
            try:
                with os.scandir(root) as entries:
                    for entry in entries:
                        if max_seconds is not None and time.monotonic() - started >= max_seconds:
                            return
                        try:
                            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                                continue
                            candidate = Path(entry.path)
                            if entry.is_dir(follow_symlinks=False):
                                if (entry.name.startswith((".", "$"))
                                        or entry.name.casefold() in _SEARCH_SKIP_DIRS):
                                    continue
                                pending.append(candidate)
                            elif not entry.is_file(follow_symlinks=False):
                                continue
                            yield candidate
                            visited_entries += 1
                            if max_entries is not None and visited_entries >= max_entries:
                                return
                        except OSError:
                            continue
            except (PermissionError, OSError):
                continue


def _dedupe_key(path):
    return os.path.normcase(os.path.abspath(str(path)))


# =========================================================
# WINDOWS SPECIAL FOLDERS
# =========================================================

KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _conventional_user_folder(folder_name):
    conventional = {
        "desktop": "Desktop", "downloads": "Downloads", "documents": "Documents",
        "pictures": "Pictures", "music": "Music", "videos": "Videos",
    }
    target = conventional.get(str(folder_name).lower())
    if not target:
        return None
    try:
        path = Path.home() / target
        return str(path) if path.is_dir() else None
    except OSError:
        return None


def get_windows_folder(folder_name):
    """Resolve a Windows known folder without starting PowerShell."""
    guid_text = KNOWN_FOLDERS.get(str(folder_name).lower())
    if not guid_text:
        return None

    if os.name != "nt":
        return _conventional_user_folder(folder_name)

    try:
        folder_uuid = uuid.UUID(guid_text)
        folder_id = _GUID(
            folder_uuid.fields[0],
            folder_uuid.fields[1],
            folder_uuid.fields[2],
            (ctypes.c_ubyte * 8).from_buffer_copy(folder_uuid.bytes[8:]),
        )
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = (
            ctypes.POINTER(_GUID), ctypes.c_uint32, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_wchar_p),
        )
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        allocated_path = ctypes.c_wchar_p()
        result = shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(allocated_path)
        )
        if result != 0 or not allocated_path.value:
            return _conventional_user_folder(folder_name)
        try:
            return allocated_path.value
        finally:
            co_task_mem_free = ctypes.WinDLL("ole32").CoTaskMemFree
            co_task_mem_free.argtypes = (ctypes.c_void_p,)
            co_task_mem_free.restype = None
            co_task_mem_free(ctypes.cast(allocated_path, ctypes.c_void_p))
    except (AttributeError, OSError, TypeError, ValueError):
        return _conventional_user_folder(folder_name)


FOLDERS = {
    name: get_windows_folder(name) for name in KNOWN_FOLDERS
}

# =========================================================
# OPEN FOLDER
# =========================================================

def open_folder(folder_name):

    folder_name = str(folder_name or "").lower().strip()

    if folder_name not in FOLDERS:
        return False, f"I don't know the {folder_name} folder."

    path = FOLDERS[folder_name]

    if not path or not os.path.isdir(path):
        return False, f"I couldn't locate your {folder_name} folder. Check that it is available in Windows."

    try:
        os.startfile(path)
        return True, f"Opening {folder_name}."

    except Exception as error:
        return False, f"I couldn't open {folder_name}: {error}"


# =========================================================
# AVAILABLE FOLDERS
# =========================================================

def available_folders():
    return list(FOLDERS.keys())

# =========================================================
# SEARCH FILES
# =========================================================

def search_files(query, max_results=20, extra_roots=(), all_drives=False):
    """Find files and folders by name, then rank the closest matches first.

    When all_drives is enabled, Windows Search supplies indexed name hits
    across indexed locations; a short walk adds unindexed names from local,
    removable, and explicitly configured folders.
    """
    query = str(query or "").strip()
    if not query:
        return False, "Tell me what file or folder you want me to find."

    results = {}

    def add_result(path, rank=0):
        try:
            candidate = Path(path)
            if candidate.is_symlink() or not candidate.exists():
                return
            key = _dedupe_key(candidate)
            score = _name_match_score(query, candidate.name)
            previous = results.get(key)
            if previous is None or (score, rank) > (previous[1], previous[2]):
                results[key] = (str(candidate), score, rank)
        except (OSError, TypeError, ValueError):
            return

    if all_drives:
        for path, rank in _windows_index_search(
            query, max_results=max_results * 6, filenames=True, contents=False
        ):
            add_result(path, rank)

    for path in _walk_entries(
        extra_roots, all_drives=all_drives,
        max_seconds=_MAX_DIRECT_SCAN_SECONDS,
        max_entries=_MAX_DIRECT_SCAN_ENTRIES,
    ):
        if _name_match_score(query, path.name):
            add_result(path)

    ordered = sorted(
        results.values(),
        key=lambda item: (item[1], item[2], item[0].casefold()),
        reverse=True,
    )[:max(1, int(max_results))]
    if not ordered:
        return False, f"I couldn't find a file or folder matching {query}."
    return True, [item[0] for item in ordered]


_CONTENT_EXTENSIONS = TEXT_EXTENSIONS | {".docx", ".pptx", ".xlsx", ".xlsm", ".rtf"}
_SECRET_NAME_PARTS = ("secret", "credential", "private_key", "password")


def _extract_office_text(path, max_file_bytes):
    """Extract readable text from modern Office files without opening Office."""
    if path.stat().st_size > max_file_bytes:
        return ""
    wanted = {
        ".docx": ("word/document.xml", "word/header", "word/footer", "word/footnotes.xml", "word/endnotes.xml"),
        ".pptx": ("ppt/slides/slide", "ppt/notesSlides/notesSlide"),
        ".xlsx": ("xl/sharedStrings.xml", "xl/worksheets/sheet"),
        ".xlsm": ("xl/sharedStrings.xml", "xl/worksheets/sheet"),
    }.get(path.suffix.casefold(), ())
    pieces = []
    remaining = min(max_file_bytes * 2, 4_000_000)
    try:
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if not any(item.filename.startswith(prefix) for prefix in wanted):
                    continue
                if item.file_size <= 0 or item.file_size > remaining:
                    continue
                try:
                    root = ET.fromstring(archive.read(item))
                except (ET.ParseError, OSError, RuntimeError, zipfile.BadZipFile):
                    continue
                text_nodes = [node.text for node in root.iter() if node.text]
                extracted = " ".join(text_nodes)
                if extracted:
                    pieces.append(extracted)
                    remaining -= len(extracted.encode("utf-8", errors="ignore"))
                    if remaining <= 0:
                        break
    except (OSError, zipfile.BadZipFile, PermissionError):
        return ""
    return "\n".join(pieces)


def _read_searchable_text(path, max_file_bytes):
    suffix = path.suffix.casefold()
    try:
        if path.is_symlink() or path.stat().st_size > max_file_bytes:
            return ""
        if suffix in TEXT_EXTENSIONS:
            if suffix == ".rtf":
                raw = path.read_text(encoding="utf-8-sig", errors="replace")
                raw = re.sub(r"\\'[0-9a-fA-F]{2}", " ", raw)
                return re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]", " ", raw)
            return path.read_text(encoding="utf-8-sig", errors="replace")
        if suffix in {".docx", ".pptx", ".xlsx", ".xlsm"}:
            return _extract_office_text(path, max_file_bytes)
    except (OSError, PermissionError, UnicodeError):
        return ""
    return ""


def _text_matches(path, query, max_file_bytes, max_lines=3):
    text = _read_searchable_text(path, max_file_bytes)
    needle = query.casefold()
    results = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if needle in line.casefold():
            snippet = re.sub(r"\s+", " ", line).strip()[:240]
            results.append((str(path), line_number, snippet))
            if len(results) >= max_lines:
                break
    return results


def search_file_contents(
    query, max_results=10, extra_roots=(), max_file_bytes=2_000_000,
    all_drives=False,
):
    """Search indexed document/OCR text and local text/Office file contents.

    Windows Search handles supported indexed formats (including image OCR when
    the Windows index has OCR text). A bounded on-device scan finds plain-text
    and modern Office content that is not in the index. No file text is uploaded.
    """
    query = str(query or "").strip()
    if len(query) < 2:
        return False, "Give me at least two characters to search for inside your files."
    needle = query.casefold()
    matches = []
    seen = set()

    if all_drives:
        for path, _rank in _windows_index_search(
            query, max_results=max_results * 4, filenames=False, contents=True
        ):
            try:
                candidate = Path(path)
                if not candidate.is_file() or candidate.is_symlink():
                    continue
                key = _dedupe_key(candidate)
                if key in seen or any(part in candidate.name.casefold() for part in _SECRET_NAME_PARTS):
                    continue
                seen.add(key)
                details = _text_matches(candidate, query, max_file_bytes, max_lines=1)
                if details:
                    matches.append(details[0])
                elif candidate.suffix.casefold() in _IMAGE_EXTENSIONS:
                    matches.append((str(candidate), 0, "Text match in Windows-indexed image OCR"))
                else:
                    matches.append((str(candidate), 0, "Text match in Windows Search's document index"))
                if len(matches) >= max_results:
                    break
            except (OSError, ValueError):
                continue

    scanned = 0
    for path in _walk_entries(
        extra_roots, all_drives=all_drives,
        max_seconds=_MAX_DIRECT_SCAN_SECONDS,
        max_entries=_MAX_DIRECT_SCAN_ENTRIES,
    ):
        if len(matches) >= max_results:
            break
        if not path.is_file() or path.suffix.casefold() not in _CONTENT_EXTENSIONS:
            continue
        if any(part in path.name.casefold() for part in _SECRET_NAME_PARTS):
            continue
        scanned += 1
        key = _dedupe_key(path)
        if key in seen:
            continue
        try:
            if path.stat().st_size > max_file_bytes:
                continue
        except OSError:
            continue
        file_matches = _text_matches(path, query, max_file_bytes, max_lines=1)
        if file_matches:
            seen.add(key)
            matches.append(file_matches[0])

    if not matches:
        suffix = " Windows Search may need to finish indexing that drive or file type." if all_drives else ""
        return False, f"I couldn't find that text in searchable files.{suffix}"
    return True, matches[:max_results]


# =========================================================
# OPEN FILE
# =========================================================

def open_file(path):

    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return False, "Give me the path to a file you want me to open."
    if not os.path.isfile(path):
        return False, "That file doesn't exist."

    try:
        os.startfile(path)
        return True, f"Opening {os.path.basename(path)}."

    except Exception as error:
        return False, f"I couldn't open the file: {error}"


def open_path(path):
    """Open a found file or folder with its normal Windows application."""
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return False, "Give me a file or folder to open."
    candidate = Path(path)
    if not candidate.exists():
        return False, "That file or folder no longer exists."
    try:
        os.startfile(str(candidate))
        kind = "folder" if candidate.is_dir() else "file"
        return True, f"Opening {kind}: {candidate.name}."
    except Exception as error:
        return False, f"I couldn't open that item: {error}"


def reveal_path(path):
    """Show a file selected in File Explorer, or open a folder directly."""
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return False, "Give me a file or folder to show."
    candidate = Path(path)
    if not candidate.exists():
        return False, "That file or folder no longer exists."
    if candidate.is_dir():
        return open_path(candidate)
    if os.name != "nt":
        return False, "Showing a selected file in Explorer is only available on Windows."
    try:
        import subprocess
        subprocess.Popen(
            ["explorer.exe", f"/select,{candidate}"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True, f"Showing {candidate.name} in File Explorer."
    except Exception as error:
        return False, f"I couldn't show that file in File Explorer: {error}"


def rename_path(path, new_name):
    """Rename a file or folder without overwriting another item."""
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return False, "Tell me which file or folder to rename."
    source = Path(path)
    if not source.exists():
        return False, "That file or folder no longer exists."
    name = str(new_name or "").strip().strip('"')
    invalid = '<>:"/\\|?*'
    if (not name or name in {".", ".."} or Path(name).name != name
            or any(character in name for character in invalid)
            or name.endswith((".", " "))):
        return False, "Use a valid new name without a folder path or reserved characters."
    if source.is_file() and not Path(name).suffix and source.suffix:
        name += source.suffix
    target = source.with_name(name)
    if _dedupe_key(target) == _dedupe_key(source):
        return True, f"The item is already named {source.name}."
    if target.exists():
        return False, f"I left the existing item unchanged because {target.name} already exists."
    try:
        source.rename(target)
        return True, f"Renamed it to {target.name}."
    except OSError as error:
        return False, f"I couldn't rename that item: {error}"


def move_path(path, destination):
    """Move a file or folder into an existing folder without overwriting."""
    if not isinstance(path, (str, os.PathLike)) or not str(path).strip():
        return False, "Tell me which file or folder to move."
    source = Path(path)
    if not source.exists():
        return False, "That file or folder no longer exists."
    raw_destination = str(destination or "").strip().strip('"')
    known_name = raw_destination.casefold().strip()
    if known_name.startswith("the "):
        known_name = known_name[4:].strip()
    if known_name.endswith(" folder"):
        known_name = known_name[:-7].strip()
    known_name = {
        "download": "downloads", "document": "documents",
        "picture": "pictures", "video": "videos",
    }.get(known_name, known_name)
    destination_folder = next(
        (Path(folder_path) for name, folder_path in FOLDERS.items()
         if folder_path and name.casefold() == known_name),
        None,
    )
    if destination_folder is None:
        try:
            destination_folder = Path(raw_destination).expanduser()
        except (TypeError, ValueError):
            destination_folder = None
    if destination_folder is None or not destination_folder.is_dir():
        return False, "I couldn't find that destination folder. Give me an existing folder path or a known folder such as Downloads."
    try:
        source_resolved = source.resolve()
        destination_resolved = destination_folder.resolve()
        if source.is_dir() and destination_resolved == source_resolved:
            return False, "The item is already in that folder."
        if source.is_dir() and destination_resolved.is_relative_to(source_resolved):
            return False, "I can't move a folder into one of its own subfolders."
        target = destination_folder / source.name
        if target.exists():
            return False, f"I left both items unchanged because {target.name} already exists there."
        shutil.move(str(source), str(target))
        return True, f"Moved {source.name} to {destination_folder}."
    except (OSError, ValueError) as error:
        return False, f"I couldn't move that item: {error}"


def create_file(filename, folder_name="documents"):
    """Create one empty file in a known user folder without overwriting data."""
    name = str(filename or "").strip()
    folder = str(folder_name or "documents").lower().strip()
    if folder not in FOLDERS or not FOLDERS[folder]:
        return False, f"I couldn't find your {folder} folder."
    if (not name or name in {".", ".."} or Path(name).name != name
            or any(char in name for char in '<>:"/\\|?*') or name.endswith((".", " "))):
        return False, "Use a simple file name without a folder path or reserved characters."
    path = Path(FOLDERS[folder]) / name
    try:
        with path.open("x", encoding="utf-8"):
            pass
        return True, f"Created an empty file: {path}"
    except FileExistsError:
        return False, f"I left the existing file unchanged: {path}"
    except OSError as error:
        return False, f"I couldn't create that file: {error}"
