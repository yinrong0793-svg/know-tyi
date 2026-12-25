"""Public URL fetcher with login-wall detection for authenticated link escalation."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from know_tyi.ingest.chunker import Section, make_summary, split_sections_into_chunks

_LOGIN_PATH_RE = re.compile(
    r"(?:/login|/signin|/sign-in|/sso|/oauth|/passport|/auth/login|/cas/login|/account/login)",
    re.IGNORECASE,
)
_LOGIN_HOST_RE = re.compile(r"(?:^|\.)(?:accounts|login|sso|auth|passport)\.", re.IGNORECASE)
_LOGIN_TEXT_RE = re.compile(
    r"(?:请先登录|扫码登录|账号登录|密码登录|sign in to continue|log in to continue|please log in|enter your password)",
    re.IGNORECASE,
)


def validate_http_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("仅支持有效的 http:// 或 https:// 链接")
    return cleaned


def detect_login_wall(status_code: int, final_url: str, html_text: str) -> tuple[bool, str]:
    """Detect HTTP auth failures, SSO redirects, or login-form gates."""
    if status_code in {401, 403, 407}:
        return True, f"目标页面返回 HTTP {status_code}，需要登录凭据或授权访问。"

    parsed = urlparse(final_url)
    if _LOGIN_PATH_RE.search(parsed.path) or _LOGIN_HOST_RE.search(parsed.netloc):
        return True, f"链接被重定向至登录/认证页面：{final_url}"

    if html_text:
        lower_html = html_text.lower()
        has_password_input = 'type="password"' in lower_html or "type='password'" in lower_html
        soup = BeautifulSoup(html_text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        visible = " ".join(soup.get_text(" ", strip=True).split())
        if has_password_input and len(visible) < 2500:
            return True, "页面包含登录密码表单且正文过短，判定为需要权限登录。"
        if len(visible) < 600 and _LOGIN_TEXT_RE.search(visible):
            return True, "页面提示需要登录后才能查看正文。"

    return False, ""


def fetch_url_payload(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Top-level picklable HTTP URL fetcher with login-wall detection."""
    clean_url = validate_http_url(url)
    req_headers = {
        "User-Agent": "KnowTyi-Bot/0.1 (+https://github.com/yinrong0793-svg/know-tyi)",
        "Accept": "text/html,application/xhtml+xml,text/plain,application/json;q=0.9,*/*;q=0.8",
    }
    if headers:
        req_headers.update({str(k): str(v) for k, v in headers.items() if str(k).strip()})

    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        resp = client.get(clean_url, headers=req_headers)

    final_url = str(resp.url)
    content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    raw_text_body = resp.text

    auth_required, auth_reason = detect_login_wall(resp.status_code, final_url, raw_text_body if "html" in content_type or "<html" in raw_text_body.lower() else "")
    if auth_required:
        return {
            "auth_required": True,
            "reason": auth_reason,
            "status_code": resp.status_code,
            "final_url": final_url,
        }

    resp.raise_for_status()

    title = urlparse(final_url).netloc
    meta_desc = ""
    if "html" in content_type or "<html" in raw_text_body.lower():
        soup = BeautifulSoup(raw_text_body, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "footer", "svg"]):
            tag.decompose()
        if soup.title and soup.title.get_text(strip=True):
            title = soup.title.get_text(" ", strip=True)
        meta_tag = soup.find("meta", attrs={"name": "description"})
        if meta_tag and meta_tag.get("content"):
            meta_desc = str(meta_tag["content"]).strip()
        main = soup.find("article") or soup.find("main") or soup.body or soup
        extracted = "\n".join(line.strip() for line in main.get_text("\n", strip=True).splitlines() if line.strip())
    else:
        extracted = raw_text_body.strip()

    if meta_desc and meta_desc not in extracted:
        extracted = f"{meta_desc}\n\n{extracted}" if extracted else meta_desc

    sections = [Section(heading=title, locator=f"url:{urlparse(final_url).netloc}", text=extracted)]
    chunks = split_sections_into_chunks(sections)
    return {
        "auth_required": False,
        "title": title,
        "final_url": final_url,
        "status_code": resp.status_code,
        "content_type": content_type or "text/html",
        "raw_text": extracted,
        "summary": make_summary(extracted),
        "chunks": chunks,
        "metadata": {
            "final_url": final_url,
            "http_status": resp.status_code,
            "meta_description": meta_desc,
        },
    }
