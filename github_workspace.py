"""Restricted GitHub repository workspace for FFEDOGE agents.

All writes go to per-agent branches, never the default branch. The integration
is disabled until a GitHub token with repository contents permissions is
configured in the server environment.
"""
from __future__ import annotations

import base64
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

DEFAULT_REPOSITORY = "FFedoge/FFedoge-"
DEFAULT_BASE_BRANCH = "feature/autonomous-diagnostics-self-repair"
MAX_FILE_BYTES = 200_000
ALLOWED_SUFFIXES = {
    ".py", ".js", ".html", ".css", ".md", ".json", ".sql",
    ".txt", ".yml", ".yaml", ".toml",
}
BLOCKED_PARTS = {
    ".git", ".github", ".venv", "node_modules", "dist", "build",
    "secrets", "credentials", "private", "keys",
}
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bsk_(?:live|test)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(r"postgres(?:ql)?://[^:\s]+:[^@\s]+@"),
)


class GitHubWorkspaceError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def validate_repository_path(path: str) -> str:
    if not isinstance(path, str):
        raise GitHubWorkspaceError("Repository path must be text.")
    normalized = path.strip()
    if (not normalized or len(normalized) > 240 or normalized.startswith("/")
            or "\\" in normalized or "\x00" in normalized):
        raise GitHubWorkspaceError("Invalid repository path.")
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} or part.lower() in BLOCKED_PARTS for part in parts):
        raise GitHubWorkspaceError("Repository path is outside the agent workspace allowlist.")
    sensitive_name = re.compile(
        r"(^|[-_.])(secret|secrets|credential|credentials|password|passwd|token|tokens|private|key|keys)([-_.]|$)",
        re.IGNORECASE,
    )
    if any(sensitive_name.search(part) for part in parts):
        raise GitHubWorkspaceError("Files or folders that may contain credentials are not accessible to agents.")
    filename = parts[-1].lower()
    if filename.startswith(".env") or filename in {"id_rsa", "id_ed25519"}:
        raise GitHubWorkspaceError("Sensitive files are not accessible to agents.")
    if filename.endswith((".pem", ".key", ".p12", ".pfx")):
        raise GitHubWorkspaceError("Private key files are not accessible to agents.")
    suffix = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
    if suffix not in ALLOWED_SUFFIXES and filename not in {"procfile"}:
        raise GitHubWorkspaceError("File type is not enabled for the agent workspace.")
    return normalized


def reject_embedded_secrets(content: str) -> None:
    if not isinstance(content, str):
        raise GitHubWorkspaceError("Repository file content must be text.")
    if any(pattern.search(content) for pattern in SECRET_PATTERNS):
        raise GitHubWorkspaceError(
            "File content appears to contain a credential; it was not written."
        )


def _repository():
    repo = os.environ.get("FFEDOGE_GITHUB_REPOSITORY", DEFAULT_REPOSITORY).strip()
    if repo != DEFAULT_REPOSITORY:
        raise GitHubWorkspaceError("The configured repository is not on the FFEDOGE allowlist.")
    return repo


def _token():
    token = os.environ.get("FFEDOGE_GITHUB_TOKEN", "").strip()
    if not token:
        raise GitHubWorkspaceError("GitHub agent integration is not configured.")
    return token


def _api(method: str, path: str, payload: dict | None = None):
    url = "https://api.github.com/repos/" + _repository() + path
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + _token(),
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FFEDOGE-Agent-Workspace",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise GitHubWorkspaceError("GitHub response exceeded the size limit.")
            return json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        # Do not echo GitHub response bodies or authorization details to clients.
        raise GitHubWorkspaceError(
            "GitHub repository request failed (HTTP " + str(exc.code) + ").",
            status=exc.code,
        ) from None
    except (URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
        raise GitHubWorkspaceError("GitHub repository service is temporarily unavailable.") from None


def agent_branch(agent_id: str) -> str:
    if not isinstance(agent_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,80}", agent_id):
        raise GitHubWorkspaceError("Invalid agent identity.")
    return "ffedoge-agent/" + agent_id.lower()


def _ensure_agent_branch(agent_id: str) -> str:
    branch = agent_branch(agent_id)
    ref = "git/ref/heads/" + quote(branch, safe="")
    try:
        _api("GET", ref)
        return branch
    except GitHubWorkspaceError as exc:
        if exc.status != 404:
            raise
    base = _api("GET", "git/ref/heads/" + quote(DEFAULT_BASE_BRANCH, safe=""))
    sha = base.get("object", {}).get("sha")
    if not isinstance(sha, str) or not sha:
        raise GitHubWorkspaceError("GitHub base branch did not return a valid commit.")
    try:
        _api("POST", "git/refs", {"ref": "refs/heads/" + branch, "sha": sha})
    except GitHubWorkspaceError as exc:
        if exc.status != 422:
            raise
        # A concurrent creator may have won the race. Verify the branch exists.
        _api("GET", ref)
    return branch


def read_agent_file(agent_id: str, path: str):
    safe_path = validate_repository_path(path)
    branch = agent_branch(agent_id)
    try:
        _api("GET", "git/ref/heads/" + quote(branch, safe=""))
    except GitHubWorkspaceError as exc:
        if exc.status != 404:
            raise
        branch = DEFAULT_BASE_BRANCH
    result = _api(
        "GET",
        "contents/" + quote(safe_path, safe="/") + "?ref=" + quote(branch, safe=""),
    )
    if result.get("type") != "file" or not isinstance(result.get("content"), str):
        raise GitHubWorkspaceError("The requested repository path is not a readable file.")
    try:
        content = base64.b64decode(result["content"], validate=False).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise GitHubWorkspaceError("The selected repository file is not valid UTF-8 text.") from None
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise GitHubWorkspaceError("Repository file exceeds the 200 KB agent limit.")
    reject_embedded_secrets(content)
    return {"path": safe_path, "branch": branch, "content": content, "sha": result.get("sha")}


def write_agent_file(agent_id: str, path: str, content: str, message: str):
    safe_path = validate_repository_path(path)
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise GitHubWorkspaceError("File content must be text under 200 KB.")
    reject_embedded_secrets(content)
    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 120:
        raise GitHubWorkspaceError("Commit message must be between 1 and 120 characters.")
    branch = _ensure_agent_branch(agent_id)
    endpoint = "contents/" + quote(safe_path, safe="/")
    current_sha = None
    try:
        existing = _api("GET", endpoint + "?ref=" + quote(branch, safe=""))
        current_sha = existing.get("sha")
    except GitHubWorkspaceError as exc:
        if exc.status != 404:
            raise
    payload = {
        "message": message.strip(),
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": branch,
    }
    if current_sha:
        payload["sha"] = current_sha
    result = _api("PUT", endpoint, payload)
    commit = result.get("commit", {})
    return {
        "path": safe_path,
        "branch": branch,
        "commit_sha": commit.get("sha"),
        "content_sha": result.get("content", {}).get("sha"),
    }


def create_agent_pull_request(agent_id: str, title: str, body: str = ""):
    """Open a review request from an agent branch into the development branch only."""
    branch = agent_branch(agent_id)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        raise GitHubWorkspaceError("Pull request title must be between 1 and 120 characters.")
    if not isinstance(body, str) or len(body) > 5000:
        raise GitHubWorkspaceError("Pull request description must be 5,000 characters or less.")
    reject_embedded_secrets(title.strip() + "\\n" + body)
    result = _api(
        "POST",
        "pulls",
        {
            "title": title.strip(),
            "body": body,
            "head": branch,
            "base": DEFAULT_BASE_BRANCH,
            "draft": True,
        },
    )
    base = result.get("base", {}).get("ref", "")
    head = result.get("head", {}).get("ref", "")
    if base != DEFAULT_BASE_BRANCH or head != branch:
        raise GitHubWorkspaceError("GitHub returned a pull request outside the approved branch boundary.")
    return {
        "number": result.get("number"),
        "html_url": result.get("html_url"),
        "title": result.get("title"),
        "base": base,
        "head": head,
    }
