"""GitHub self-updater backend for BuildSlateOS (LocalEClown/BuildSlateOS).

Provides:
- Pure-stdlib HTTPS queries against GitHub Releases (with fallback to default branch commits).
- Strict GitHub URL & redirect host allowlist validation.
- Streaming archive download with progress reporting and size limits.
- Hardened tar.gz / zip extraction blocking path traversal, symlinks, and archive bombs.
- Atomic install with full backup & automatic rollback on any filesystem failure.
- Staging a standalone updater runtime into ~/.cache/buildui/updater_runtime/ so the
  animated splashscreen process can stay alive while BuildSlateOS closes, updates, and restarts.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import stat
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..paths import safe_log_error

GITHUB_OWNER = "LocalEClown"
GITHUB_REPO = "BuildSlateOS"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_API_BASE = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_RELEASES_LATEST_URL = f"{GITHUB_API_BASE}/releases/latest"

ALLOWED_GITHUB_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "raw.githubusercontent.com",
    }
)

USER_AGENT = "BuildSlateOS-Updater/0.6"
MAX_ARCHIVE_BYTES = 250 * 1024 * 1024
MAX_EXTRACTED_BYTES = 350 * 1024 * 1024
MAX_EXTRACTED_FILES = 6000
CHUNK_SIZE = 64 * 1024

EXECUTABLE_REL_PATHS = (
    "Launch BuildSlateOS",
    "Launch BuildSlateOS (Windowed)",
    "Install BuildSlateOS Desktop Session",
    "bootstrap.py",
    "session_supervisor.py",
    "install_de.py",
    "buildui/app.py",
    "buildui/overlay_window.py",
    "buildui/updater_splash.py",
)

REQUIRED_PAYLOAD_FILES = (
    "bootstrap.py",
    "buildui/__init__.py",
    "buildui/app.py",
    "buildui/qml/Main.qml",
)

RUNTIME_STAGE_FILES = (
    "buildui/__init__.py",
    "buildui/paths.py",
    "buildui/layershell_helper.py",
    "buildui/backend/__init__.py",
    "buildui/backend/updater.py",
    "buildui/updater_splash.py",
    "buildui/qml/UpdaterSplash.qml",
)

_SKIP_COPY_NAMES = frozenset({"__pycache__", ".git", ".pytest_cache", ".mypy_cache"})


@dataclass
class UpdateCheckResult:
    ok: bool
    update_available: bool = False
    source_kind: str = "release"  # "release" | "branch" | "error"
    repo_url: str = GITHUB_REPO_URL
    current_version: str = ""
    current_sha: str = ""
    remote_version: str = ""
    remote_tag: str = ""
    remote_sha: str = ""
    release_name: str = ""
    release_notes: str = ""
    published_at: str = ""
    download_url: str = ""
    archive_format: str = "tar.gz"
    asset_name: str = ""
    download_size_bytes: int = 0
    html_url: str = GITHUB_REPO_URL
    status_message: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_github_url(url: str) -> str:
    """Validate that a URL is strictly HTTPS and points to an allowlisted GitHub host."""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("Empty update URL")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Rejected non-HTTPS update URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise ValueError("Rejected update URL containing embedded credentials")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_GITHUB_HOSTS:
        raise ValueError(f"Rejected update URL host outside GitHub allowlist: {host!r}")
    if parsed.port is not None and parsed.port != 443:
        raise ValueError(f"Rejected non-standard HTTPS port: {parsed.port}")
    return raw


class _StrictGitHubRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Ensure every HTTP redirect during GitHub API/archive fetch stays on allowlisted HTTPS hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        validate_github_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_StrictGitHubRedirectHandler())


def _http_get_bytes(
    url: str,
    *,
    accept: str = "application/vnd.github+json",
    timeout: float = 12.0,
    max_bytes: int = 4 * 1024 * 1024,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> bytes:
    clean_url = validate_github_url(url)
    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="GET",
    )
    op = opener or _build_opener()
    with op.open(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"GitHub response exceeded {max_bytes} bytes")
        return data


def _http_get_json(
    url: str,
    *,
    timeout: float = 12.0,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> Any:
    raw = _http_get_bytes(url, timeout=timeout, opener=opener)
    return json.loads(raw.decode("utf-8", errors="replace"))


def parse_version_key(raw: str) -> Tuple[Tuple[int, ...], int, Tuple[int, ...]]:
    """Parse version strings like 'v0.6.0-phase2.2', '0.6.1', 'v0.7.0-rc1' into comparable tuples."""
    s = str(raw or "").strip()
    if s.lower().startswith("v"):
        s = s[1:]
    if not s:
        return ((0, 0, 0), 0, ())

    main_part, _, pre_part = s.partition("-")
    main_nums = tuple(int(x) for x in re.findall(r"\d+", main_part)) or (0,)
    # Pad main tuple to at least 3 components for clean comparison
    while len(main_nums) < 3:
        main_nums = main_nums + (0,)

    if not pre_part:
        # Final release ranks higher than pre-release/phase of same base version
        return (main_nums, 1, ())

    pre_nums = tuple(int(x) for x in re.findall(r"\d+", pre_part))
    return (main_nums, 0, pre_nums)


def compare_versions(local_ver: str, remote_ver: str) -> int:
    """Return -1 if remote_ver > local_ver, 0 if equal, 1 if local_ver > remote_ver."""
    lv = parse_version_key(local_ver)
    rv = parse_version_key(remote_ver)
    if rv > lv:
        return -1
    if lv > rv:
        return 1
    return 0


def format_size_mb(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def get_update_state_path(config_dir: Path) -> Path:
    return Path(config_dir) / "update_state.json"


def load_update_state(config_dir: Path, logger: Optional[Any] = None) -> Dict[str, Any]:
    path = get_update_state_path(config_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        safe_log_error(logger, "UPDATE_WARN", f"Failed reading {path}", exc)
        return {}


def save_update_state(config_dir: Path, state: Dict[str, Any], logger: Optional[Any] = None) -> bool:
    path = get_update_state_path(config_dir)
    tmp = path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(state)
        payload["updatedAt"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception as exc:
        safe_log_error(logger, "UPDATE_ERROR", f"Failed saving {path}", exc, include_traceback=True)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def detect_local_git_sha(install_dir: Path) -> str:
    """Best-effort pure-Python read of .git/HEAD if running from a git checkout."""
    for base in (Path(install_dir), Path(install_dir).parent):
        git_dir = base / ".git"
        if not git_dir.is_dir():
            continue
        head_file = git_dir / "HEAD"
        try:
            head_txt = head_file.read_text(encoding="utf-8").strip()
            if head_txt.startswith("ref:"):
                ref_rel = head_txt.split(":", 1)[1].strip()
                ref_file = (git_dir / ref_rel).resolve()
                if str(ref_file).startswith(str(git_dir.resolve()) + os.sep) and ref_file.is_file():
                    sha = ref_file.read_text(encoding="utf-8").strip()
                    if re.fullmatch(r"[0-9a-fA-F]{7,40}", sha):
                        return sha.lower()
                packed = git_dir / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                        parts = line.strip().split()
                        if len(parts) == 2 and parts[1] == ref_rel and re.fullmatch(r"[0-9a-fA-F]{7,40}", parts[0]):
                            return parts[0].lower()
            elif re.fullmatch(r"[0-9a-fA-F]{7,40}", head_txt):
                return head_txt.lower()
        except OSError:
            continue
    return ""


def _pick_release_download(release: Dict[str, Any]) -> Tuple[str, str, str, int]:
    """Select the best Linux archive asset from a GitHub Release, or fall back to tarball_url."""
    assets = release.get("assets") or []
    scored: List[Tuple[int, Dict[str, Any], str]] = []
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            low = name.lower()
            dl = str(asset.get("browser_download_url") or "").strip()
            if not dl:
                continue
            fmt = ""
            if low.endswith(".tar.gz") or low.endswith(".tgz"):
                fmt = "tar.gz"
            elif low.endswith(".zip"):
                fmt = "zip"
            else:
                continue
            # Skip Windows-only packages when updating Linux BuildSlateOS
            if "windows" in low or "win64" in low or "win32" in low:
                continue
            score = 10
            if "linux" in low:
                score += 40
            if "buildslateos" in low or "buildui" in low:
                score += 20
            if fmt == "tar.gz":
                score += 5
            scored.append((score, asset, fmt))

    if scored:
        scored.sort(key=lambda t: t[0], reverse=True)
        _, best, fmt = scored[0]
        return (
            validate_github_url(str(best["browser_download_url"])),
            fmt,
            str(best.get("name") or ""),
            int(best.get("size") or 0),
        )

    tarball = str(release.get("tarball_url") or "").strip()
    if tarball:
        return (validate_github_url(tarball), "tar.gz", f"{release.get('tag_name', 'source')}.tar.gz", 0)
    zipball = str(release.get("zipball_url") or "").strip()
    if zipball:
        return (validate_github_url(zipball), "zip", f"{release.get('tag_name', 'source')}.zip", 0)
    raise ValueError("GitHub release has no downloadable archive URL")


def _probe_remote_version_from_raw(
    sha: str,
    *,
    timeout: float = 4.0,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> str:
    """Optionally read VERSION from buildui/__init__.py in the repo commit."""
    candidates = (
        f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{sha}/buildslateos/buildui/__init__.py",
        f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{sha}/buildui/__init__.py",
    )
    for url in candidates:
        try:
            raw = _http_get_bytes(url, accept="text/plain", timeout=timeout, max_bytes=32768, opener=opener)
            txt = raw.decode("utf-8", errors="replace")
            m = re.search(r"""VERSION\s*=\s*["']([^"']+)["']""", txt)
            if m:
                return m.group(1).strip()
        except Exception:
            continue
    return ""


def _friendly_http_error(exc: urllib.error.HTTPError) -> str:
    code = getattr(exc, "code", 0)
    if code == 404:
        return (
            f"GitHub repository {GITHUB_OWNER}/{GITHUB_REPO} returned HTTP 404 "
            "(repository may be private, empty, or have no commits/releases yet)."
        )
    if code == 403:
        return "GitHub API rate limit reached (HTTP 403). Please wait a few minutes and try again."
    if code >= 500:
        return f"GitHub is temporarily unavailable (HTTP {code}). Please try again shortly."
    return f"GitHub request failed (HTTP {code}: {exc.reason})."


def check_github_update(
    *,
    current_version: str,
    config_dir: Path,
    install_dir: Path,
    timeout: float = 12.0,
    logger: Optional[Any] = None,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> UpdateCheckResult:
    """Check https://github.com/LocalEClown/BuildSlateOS for a newer release or commit."""
    state = load_update_state(config_dir, logger=logger)
    local_sha = str(state.get("commitSha") or "") or detect_local_git_sha(install_dir)
    local_tag = str(state.get("tag") or "")

    if logger is not None:
        try:
            logger.log("UPDATE", f"Checking {GITHUB_REPO_URL} (current={current_version}, sha={local_sha[:8] or 'none'})")
        except Exception:
            pass

    # 1. Try GitHub Releases API first
    try:
        release = _http_get_json(GITHUB_RELEASES_LATEST_URL, timeout=timeout, opener=opener)
        if isinstance(release, dict) and release.get("tag_name"):
            tag = str(release.get("tag_name") or "").strip()
            name = str(release.get("name") or tag).strip()
            notes = str(release.get("body") or "").strip()
            pub = str(release.get("published_at") or "").strip()
            html_url = str(release.get("html_url") or GITHUB_REPO_URL).strip()
            dl_url, fmt, asset_name, dl_size = _pick_release_download(release)

            cmp = compare_versions(current_version, tag)
            update_avail = cmp < 0
            if not update_avail and local_tag and local_tag != tag and cmp == 0:
                update_avail = False

            msg = (
                f"Update available: {tag} (current: v{current_version})"
                if update_avail
                else f"You are up to date (v{current_version} · latest release: {tag})"
            )
            if logger is not None:
                try:
                    logger.log("UPDATE", f"Release check ok: tag={tag} avail={update_avail} asset={asset_name}")
                except Exception:
                    pass
            return UpdateCheckResult(
                ok=True,
                update_available=update_avail,
                source_kind="release",
                repo_url=GITHUB_REPO_URL,
                current_version=current_version,
                current_sha=local_sha,
                remote_version=tag.lstrip("vV"),
                remote_tag=tag,
                remote_sha="",
                release_name=name,
                release_notes=notes[:1800],
                published_at=pub,
                download_url=dl_url,
                archive_format=fmt,
                asset_name=asset_name,
                download_size_bytes=dl_size,
                html_url=html_url,
                status_message=msg,
            )
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            err_msg = _friendly_http_error(exc)
            safe_log_error(logger, "UPDATE_ERROR", f"GitHub releases check failed: {err_msg}", exc)
            return UpdateCheckResult(
                ok=False,
                source_kind="error",
                current_version=current_version,
                current_sha=local_sha,
                status_message=err_msg,
                error=err_msg,
            )
        # HTTP 404 on /releases/latest -> repo has no published Releases yet; fall through to default branch
        if logger is not None:
            try:
                logger.log("UPDATE", "No published GitHub Releases yet; falling back to default branch HEAD commit")
            except Exception:
                pass
    except urllib.error.URLError as exc:
        err_msg = f"Could not reach GitHub (check your internet connection): {exc.reason}"
        safe_log_error(logger, "UPDATE_ERROR", err_msg, exc)
        return UpdateCheckResult(
            ok=False,
            source_kind="error",
            current_version=current_version,
            current_sha=local_sha,
            status_message=err_msg,
            error=err_msg,
        )
    except Exception as exc:
        err_msg = safe_log_error(logger, "UPDATE_ERROR", "Unexpected error checking GitHub releases", exc, include_traceback=True)
        return UpdateCheckResult(
            ok=False,
            source_kind="error",
            current_version=current_version,
            current_sha=local_sha,
            status_message=err_msg,
            error=err_msg,
        )

    # 2. Fallback: Check default branch HEAD commit on GitHub
    try:
        repo_meta = _http_get_json(GITHUB_API_BASE, timeout=timeout, opener=opener)
        default_branch = str((repo_meta or {}).get("default_branch") or "main").strip() or "main"
        commit_url = f"{GITHUB_API_BASE}/commits/{urllib.parse.quote(default_branch, safe='')}"
        commit_data = _http_get_json(commit_url, timeout=timeout, opener=opener)
        sha = str((commit_data or {}).get("sha") or "").strip().lower()
        if not sha:
            raise ValueError("GitHub commit payload missing SHA")
        short_sha = sha[:8]
        commit_obj = (commit_data or {}).get("commit") or {}
        commit_msg = str(commit_obj.get("message") or "").strip()
        commit_date = str(((commit_obj.get("committer") or {}).get("date")) or ((commit_obj.get("author") or {}).get("date")) or "")
        html_url = str((commit_data or {}).get("html_url") or GITHUB_REPO_URL)
        dl_url = validate_github_url(f"https://codeload.github.com/{GITHUB_OWNER}/{GITHUB_REPO}/tar.gz/{sha}")

        remote_ver = _probe_remote_version_from_raw(sha, timeout=min(4.0, timeout), opener=opener)
        if local_sha:
            update_avail = local_sha[:8].lower() != short_sha
            if remote_ver and compare_versions(current_version, remote_ver) < 0:
                update_avail = True
        else:
            if remote_ver:
                update_avail = compare_versions(current_version, remote_ver) <= 0
                # If remote has the exact same version string AND no local sha recorded, still offer update if commit differs
                if compare_versions(current_version, remote_ver) > 0:
                    update_avail = False
            else:
                update_avail = True

        display_ver = f"v{remote_ver} ({short_sha})" if remote_ver else f"{default_branch}@{short_sha}"
        msg = (
            f"Update available on {default_branch}: {display_ver}"
            if update_avail
            else f"You are up to date ({display_ver})"
        )
        if logger is not None:
            try:
                logger.log(
                    "UPDATE",
                    f"Branch check ok: branch={default_branch} sha={short_sha} remote_ver={remote_ver or '?'} avail={update_avail}",
                )
            except Exception:
                pass
        return UpdateCheckResult(
            ok=True,
            update_available=update_avail,
            source_kind="branch",
            repo_url=GITHUB_REPO_URL,
            current_version=current_version,
            current_sha=local_sha,
            remote_version=remote_ver or short_sha,
            remote_tag=f"{default_branch}@{short_sha}",
            remote_sha=sha,
            release_name=f"{GITHUB_REPO} ({default_branch} · {short_sha})",
            release_notes=commit_msg[:1800] if commit_msg else f"Latest commit on {default_branch} branch.",
            published_at=commit_date,
            download_url=dl_url,
            archive_format="tar.gz",
            asset_name=f"{GITHUB_REPO}-{short_sha}.tar.gz",
            download_size_bytes=0,
            html_url=html_url,
            status_message=msg,
        )
    except urllib.error.HTTPError as exc:
        err_msg = _friendly_http_error(exc)
        safe_log_error(logger, "UPDATE_ERROR", f"GitHub branch check failed: {err_msg}", exc)
        return UpdateCheckResult(
            ok=False,
            source_kind="error",
            current_version=current_version,
            current_sha=local_sha,
            status_message=err_msg,
            error=err_msg,
        )
    except urllib.error.URLError as exc:
        err_msg = f"Could not reach GitHub (check your internet connection): {exc.reason}"
        safe_log_error(logger, "UPDATE_ERROR", err_msg, exc)
        return UpdateCheckResult(
            ok=False,
            source_kind="error",
            current_version=current_version,
            current_sha=local_sha,
            status_message=err_msg,
            error=err_msg,
        )
    except Exception as exc:
        err_msg = safe_log_error(logger, "UPDATE_ERROR", "Unexpected error checking GitHub repository", exc, include_traceback=True)
        return UpdateCheckResult(
            ok=False,
            source_kind="error",
            current_version=current_version,
            current_sha=local_sha,
            status_message=err_msg,
            error=err_msg,
        )


def detect_archive_format(archive_path: Path) -> str:
    """Detect archive format by magic bytes (gzip/tar vs zip)."""
    with archive_path.open("rb") as fh:
        head = fh.read(8)
    if head.startswith(b"\x1f\x8b"):
        return "tar.gz"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    low = archive_path.name.lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith(".tar.gz") or low.endswith(".tgz") or low.endswith(".tar"):
        return "tar.gz"
    raise ValueError(f"Unrecognized update archive format for {archive_path.name}")


def download_update_archive(
    download_url: str,
    dest_path: Path,
    *,
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = 60.0,
    logger: Optional[Any] = None,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> Tuple[Path, str]:
    """Stream-download an update archive from an allowlisted GitHub HTTPS URL."""
    clean_url = validate_github_url(download_url)
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")

    req = urllib.request.Request(
        clean_url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream, */*"},
        method="GET",
    )
    op = opener or _build_opener()
    downloaded = 0
    total = 0

    try:
        with op.open(req, timeout=timeout) as resp:
            cl = resp.headers.get("Content-Length") if resp.headers else None
            if cl and str(cl).isdigit():
                total = int(cl)
                if total > MAX_ARCHIVE_BYTES:
                    raise ValueError(f"Update archive too large ({format_size_mb(total)})")
            with part_path.open("wb") as out_fh:
                while True:
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > MAX_ARCHIVE_BYTES:
                        raise ValueError(f"Update download exceeded safety limit ({format_size_mb(MAX_ARCHIVE_BYTES)})")
                    out_fh.write(chunk)
                    if on_progress is not None:
                        try:
                            on_progress(downloaded, total)
                        except Exception:
                            pass
        if downloaded == 0:
            raise ValueError("Downloaded update archive was empty")
        os.replace(part_path, dest_path)
        fmt = detect_archive_format(dest_path)
        if logger is not None:
            try:
                logger.log("UPDATE", f"Downloaded {format_size_mb(downloaded)} ({fmt}) -> {dest_path}")
            except Exception:
                pass
        return dest_path, fmt
    except Exception as exc:
        safe_log_error(logger, "UPDATE_ERROR", f"Failed downloading update from {clean_url}", exc, include_traceback=True)
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _ensure_within(base_dir: Path, member_rel: str) -> Path:
    if not member_rel or member_rel.startswith(("/", "\\")):
        raise ValueError(f"Rejected absolute archive member path: {member_rel!r}")
    norm = member_rel.replace("\\", "/")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"Rejected unsafe archive member path: {member_rel!r}")
    base_resolved = base_dir.resolve()
    target = (base_resolved / Path(*parts)).resolve()
    if target != base_resolved and not str(target).startswith(str(base_resolved) + os.sep):
        raise ValueError(f"Archive member escapes extraction directory: {member_rel!r}")
    return target


def locate_payload_root(extract_dir: Path) -> Path:
    """Locate the BuildSlateOS root directory (containing buildui/app.py & bootstrap.py) inside an extracted archive."""
    root = Path(extract_dir).resolve()

    def _is_valid_root(p: Path) -> bool:
        return all((p / rel).is_file() for rel in REQUIRED_PAYLOAD_FILES)

    if _is_valid_root(root):
        return root

    # Common GitHub archive layouts:
    # 1) <repo>-<sha>/buildui/app.py
    # 2) <repo>-<sha>/buildslateos/buildui/app.py
    # 3) buildslateos/buildui/app.py
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        if _is_valid_root(child):
            return child
        nested = child / "buildslateos"
        if nested.is_dir() and _is_valid_root(nested):
            return nested
        for sub in sorted(child.iterdir()):
            if sub.is_dir() and _is_valid_root(sub):
                return sub

    raise ValueError(
        "Update archive does not contain a valid BuildSlateOS package "
        "(missing bootstrap.py, buildui/app.py, or buildui/qml/Main.qml)."
    )


def safe_extract_archive(
    archive_path: Path,
    extract_dir: Path,
    *,
    archive_format: str = "auto",
    on_progress: Optional[Callable[[int, int], None]] = None,
    logger: Optional[Any] = None,
) -> Path:
    """Safely extract a tar.gz or zip archive into extract_dir and return the verified payload root."""
    archive_path = Path(archive_path)
    extract_dir = Path(extract_dir)
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    fmt = detect_archive_format(archive_path) if archive_format == "auto" else archive_format
    extracted_files = 0
    extracted_bytes = 0

    try:
        if fmt == "tar.gz":
            with tarfile.open(archive_path, "r:*") as tf:
                members = tf.getmembers()
                total_members = max(1, len(members))
                for idx, member in enumerate(members, start=1):
                    if member.issym() or member.islnk():
                        raise ValueError(f"Rejected symlink/hardlink in update archive: {member.name!r}")
                    if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                        raise ValueError(f"Rejected special file in update archive: {member.name!r}")
                    name = member.name.strip()
                    if not name or name in (".", "./"):
                        continue
                    target = _ensure_within(extract_dir, name)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        extracted_files += 1
                        if extracted_files > MAX_EXTRACTED_FILES:
                            raise ValueError("Update archive contains too many files")
                        extracted_bytes += max(0, int(member.size))
                        if extracted_bytes > MAX_EXTRACTED_BYTES:
                            raise ValueError("Update archive uncompressed size exceeds safety limit")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        src_fh = tf.extractfile(member)
                        if src_fh is None:
                            continue
                        with src_fh, target.open("wb") as dst_fh:
                            written = 0
                            while True:
                                buf = src_fh.read(CHUNK_SIZE)
                                if not buf:
                                    break
                                written += len(buf)
                                if extracted_bytes - max(0, int(member.size)) + written > MAX_EXTRACTED_BYTES:
                                    raise ValueError("Update archive exceeded uncompressed safety limit while reading")
                                dst_fh.write(buf)
                    if on_progress is not None and (idx % 12 == 0 or idx == total_members):
                        try:
                            on_progress(idx, total_members)
                        except Exception:
                            pass
        elif fmt == "zip":
            with zipfile.ZipFile(archive_path, "r") as zf:
                infos = zf.infolist()
                total_members = max(1, len(infos))
                for idx, info in enumerate(infos, start=1):
                    # Reject Unix symlinks stored in zip external_attr
                    unix_mode = (info.external_attr >> 16) & 0o170000
                    if unix_mode == stat.S_IFLNK:
                        raise ValueError(f"Rejected symlink in zip archive: {info.filename!r}")
                    name = info.filename.strip()
                    if not name or name in (".", "./"):
                        continue
                    target = _ensure_within(extract_dir, name)
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        extracted_files += 1
                        if extracted_files > MAX_EXTRACTED_FILES:
                            raise ValueError("Update archive contains too many files")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                            while True:
                                buf = src_fh.read(CHUNK_SIZE)
                                if not buf:
                                    break
                                extracted_bytes += len(buf)
                                if extracted_bytes > MAX_EXTRACTED_BYTES:
                                    raise ValueError("Update archive uncompressed size exceeds safety limit")
                                dst_fh.write(buf)
                    if on_progress is not None and (idx % 12 == 0 or idx == total_members):
                        try:
                            on_progress(idx, total_members)
                        except Exception:
                            pass
        else:
            raise ValueError(f"Unsupported update archive format: {fmt!r}")

        payload_root = locate_payload_root(extract_dir)
        if logger is not None:
            try:
                logger.log(
                    "UPDATE",
                    f"Verified update payload at {payload_root} ({extracted_files} files, {format_size_mb(extracted_bytes)})",
                )
            except Exception:
                pass
        return payload_root
    except Exception as exc:
        safe_log_error(logger, "UPDATE_ERROR", f"Archive extraction/verification failed for {archive_path}", exc, include_traceback=True)
        raise


def _copy_tree_filtered(src_root: Path, dst_root: Path) -> int:
    """Copy all files from src_root to dst_root, skipping __pycache__ and .git directories."""
    copied = 0
    src_root = src_root.resolve()
    dst_root = dst_root.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)

    for cur_dir, dirnames, filenames in os.walk(src_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_COPY_NAMES]
        rel_dir = Path(cur_dir).relative_to(src_root)
        target_dir = dst_root / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            if fname.endswith(".pyc") or fname.endswith(".pyo"):
                continue
            sfile = Path(cur_dir) / fname
            dfile = target_dir / fname
            if sfile.is_symlink():
                continue
            tmp_file = dfile.with_name(dfile.name + ".upd_tmp")
            shutil.copy2(sfile, tmp_file)
            os.replace(tmp_file, dfile)
            copied += 1
    return copied


def _remove_stale_files_in_subdir(install_sub: Path, payload_sub: Path) -> int:
    """Remove obsolete files inside install_dir/buildui/ that were removed in the new release."""
    removed = 0
    if not install_sub.is_dir() or not payload_sub.is_dir():
        return 0
    for cur_dir, dirnames, filenames in os.walk(install_sub, topdown=False):
        cur_p = Path(cur_dir)
        if cur_p.name in _SKIP_COPY_NAMES:
            continue
        rel_dir = cur_p.relative_to(install_sub)
        for fname in filenames:
            if fname.endswith(".pyc") or fname.endswith(".pyo"):
                try:
                    (cur_p / fname).unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            if not (payload_sub / rel_dir / fname).exists():
                try:
                    (cur_p / fname).unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
    return removed


def apply_staged_update(
    payload_root: Path,
    install_dir: Path,
    backup_dir: Path,
    *,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """Back up current install_dir, swap in payload_root files, and automatically roll back on failure."""
    payload_root = Path(payload_root).resolve()
    install_dir = Path(install_dir).resolve()
    backup_dir = Path(backup_dir).resolve()

    if not all((payload_root / rel).is_file() for rel in REQUIRED_PAYLOAD_FILES):
        raise ValueError("Refusing to apply update: staged payload is incomplete")
    if not install_dir.is_dir():
        raise ValueError(f"Install directory does not exist: {install_dir}")

    # Step 1: Create complete backup snapshot of current installation
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backed_up = _copy_tree_filtered(install_dir, backup_dir)
    if logger is not None:
        try:
            logger.log("UPDATE", f"Created rollback backup ({backed_up} files) at {backup_dir}")
        except Exception:
            pass

    # Step 2: Copy updated payload files into install_dir with automatic rollback on error
    try:
        copied = _copy_tree_filtered(payload_root, install_dir)
        removed = _remove_stale_files_in_subdir(install_dir / "buildui", payload_root / "buildui")

        for rel in EXECUTABLE_REL_PATHS:
            exe = install_dir / rel
            if exe.is_file():
                try:
                    mode = exe.stat().st_mode
                    exe.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except OSError:
                    pass

        if logger is not None:
            try:
                logger.log("UPDATE", f"Applied update cleanly: copied={copied}, removed_stale={removed}")
            except Exception:
                pass
        return {"ok": True, "copied": copied, "removed": removed, "backupDir": str(backup_dir)}
    except Exception as exc:
        safe_log_error(logger, "UPDATE_ERROR", "Applying update failed — rolling back to backup", exc, include_traceback=True)
        try:
            _copy_tree_filtered(backup_dir, install_dir)
            if logger is not None:
                logger.log("UPDATE_ROLLBACK", f"Successfully restored previous version from {backup_dir}")
        except Exception as rb_exc:
            safe_log_error(logger, "UPDATE_ROLLBACK_ERROR", "Rollback restore encountered an error", rb_exc, include_traceback=True)
        raise


def stage_updater_runtime(install_dir: Path, cache_dir: Path, *, logger: Optional[Any] = None) -> Path:
    """Copy a self-contained updater splashscreen runtime into cache_dir/updater_runtime/.

    Running the updater splashscreen from cache guarantees that replacing files inside
    install_dir never breaks or races with the live animated splash process.
    """
    install_dir = Path(install_dir).resolve()
    runtime_dir = Path(cache_dir).resolve() / "updater_runtime"
    try:
        if runtime_dir.exists():
            shutil.rmtree(runtime_dir)
        runtime_dir.mkdir(parents=True, exist_ok=True)
        for rel in RUNTIME_STAGE_FILES:
            src = install_dir / rel
            if not src.is_file():
                raise FileNotFoundError(f"Missing updater runtime file: {src}")
            dst = runtime_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        splash_script = runtime_dir / "buildui" / "updater_splash.py"
        if logger is not None:
            try:
                logger.log("UPDATE", f"Staged standalone updater runtime at {runtime_dir}")
            except Exception:
                pass
        return splash_script
    except Exception as exc:
        safe_log_error(logger, "UPDATE_ERROR", f"Failed staging updater runtime into {runtime_dir}", exc, include_traceback=True)
        raise


def wait_for_pid_exit(pid: int, timeout_seconds: float = 12.0, poll_interval: float = 0.08) -> bool:
    """Wait until process `pid` exits cleanly. Returns True if gone, False if still alive after timeout."""
    if pid <= 0 or pid == os.getpid():
        return True
    deadline = time.monotonic() + max(0.5, float(timeout_seconds))
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            # Process exists but belongs to another user (unlikely for own parent)
            return False
        except OSError:
            return True
        time.sleep(poll_interval)
    return False
