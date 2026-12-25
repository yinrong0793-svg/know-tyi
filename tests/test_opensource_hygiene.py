"""Open-source hygiene, deps/ portability contract, and UI/API parity gates."""

from __future__ import annotations

import json
import re
from pathlib import Path

from know_tyi.web.app import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATTERNS = [
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+"),
    re.compile(r"(?:/Users/|/home/)[A-Za-z0-9._-]+/"),
    re.compile(r"[DE]:\\devs\\", re.IGNORECASE),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    re.compile(
        r"[A-Za-z0-9._%+-]+@(?!example\.com\b|users\.noreply\.github\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        re.IGNORECASE,
    ),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"-----BEGIN (?:RSA|OPENSSH|EC) PRIVATE KEY-----"),
]

SKIP_EXTENSIONS = {".pyc", ".webp", ".png", ".jpg", ".jpeg", ".ico"}


def test_deps_contract_files_exist_and_valid():
    for name in ("README.md", "manifest.json", "bootstrap.sh", "bootstrap.ps1", ".env.example"):
        p = REPO_ROOT / "deps" / name
        assert p.exists(), f"Missing deps/{name}"
    manifest = json.loads((REPO_ROOT / "deps" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["project"] == "know-tyi"
    assert isinstance(manifest["dependencies"], list) and manifest["dependencies"]


def test_no_pii_or_hardcoded_local_paths_in_repo():
    self_path = Path(__file__).resolve()
    roots = [
        REPO_ROOT / "src",
        REPO_ROOT / "docs",
        REPO_ROOT / "deps",
        REPO_ROOT / ".agents",
        REPO_ROOT / ".github",
        REPO_ROOT / ".superdev",
        REPO_ROOT / "tests",
    ]
    singles = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "README.zh-CN.md",
        REPO_ROOT / "TODO.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / "Dockerfile",
        REPO_ROOT / "docker-compose.yml",
    ]
    scan_paths: list[Path] = []
    for root in roots:
        if root.exists():
            scan_paths.extend(root.rglob("*"))
    scan_paths.extend(p for p in singles if p.exists())

    for path in scan_paths:
        if not path.is_file() or path.resolve() == self_path or path.suffix.lower() in SKIP_EXTENSIONS:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pat in FORBIDDEN_PATTERNS:
            match = pat.search(text)
            assert not match, f"Forbidden pattern {pat.pattern} matched '{match.group(0)}' in {path}"


def test_ui_dom_ids_and_api_routes_parity():
    html = (REPO_ROOT / "src" / "know_tyi" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "src" / "know_tyi" / "web" / "static" / "app.js").read_text(encoding="utf-8")

    # 1. Every $('id') referenced in app.js must exist in index.html or be created dynamically in app.js
    html_ids = set(re.findall(r'id="([^"]+)"', html))
    dyn_ids = set(re.findall(r'id="([^"]+)"', js))
    all_ids = html_ids | dyn_ids
    referenced_ids = set(re.findall(r'\$\("([^"]+)"\)', js))
    missing_ids = sorted(referenced_ids - all_ids)
    assert not missing_ids, f"DOM IDs referenced in app.js missing from index.html: {missing_ids}"

    # 2. Every static /api/v1/... path prefix in app.js must map to a registered FastAPI OpenAPI path
    app = create_app(start_local_pool=False)
    route_paths = set(app.openapi()["paths"].keys())
    api_refs = set(re.findall(r'"(/api/v1/[a-zA-Z0-9_/-]+)"', js))
    missing_routes = sorted(r for r in api_refs if r not in route_paths)
    assert not missing_routes, f"API paths {missing_routes} not in routes: {sorted(route_paths)}"
