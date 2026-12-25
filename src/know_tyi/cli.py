"""KnowTyi CLI: serve web hub, run Antigravity bridge, stdio MCP server, and setup sessions."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
from pathlib import Path

import uvicorn

from know_tyi.config import get_settings
from know_tyi.integrations.antigravity.bridge import AntigravityBridge
from know_tyi.integrations.antigravity.client import AntigravityClient
from know_tyi.integrations.antigravity.mcp_server import main as mcp_main
from know_tyi.web.app import create_app


def _cmd_serve(args: argparse.Namespace) -> None:
    os.environ["KNOW_TYI_HOST"] = args.host
    os.environ["KNOW_TYI_PORT"] = str(args.port)
    if args.local_workers is not None:
        os.environ["KNOW_TYI_LOCAL_WORKERS"] = str(args.local_workers)
    if args.bulk_workers is not None:
        os.environ["KNOW_TYI_BULK_WORKERS"] = str(args.bulk_workers)
    if args.data_dir:
        os.environ["KNOW_TYI_DATA_DIR"] = args.data_dir
    settings = get_settings()
    app = create_app(settings, start_local_pool=not args.no_local_pool)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


def _cmd_bridge(args: argparse.Namespace) -> None:
    if args.data_dir:
        os.environ["KNOW_TYI_DATA_DIR"] = args.data_dir
    settings = get_settings()
    client = AntigravityClient(registry_path=settings.sessions_registry_path)
    bridge = AntigravityBridge(
        api_url=args.api_url or settings.public_base_url,
        client=client,
        api_token=settings.api_token,
        max_concurrent_sessions=args.max_sessions or settings.max_agent_sessions,
        model=args.model or settings.agy_model,
        poll_interval=args.poll_interval,
        registry_path=settings.sessions_registry_path,
    )
    asyncio.run(bridge.run())


def _cmd_mcp(_args: argparse.Namespace) -> None:
    mcp_main()


def _cmd_setup_sessions(args: argparse.Namespace) -> None:
    if args.data_dir:
        os.environ["KNOW_TYI_DATA_DIR"] = args.data_dir
    settings = get_settings()
    client = AntigravityClient(
        project_id=args.project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID", ""),
        registry_path=settings.sessions_registry_path,
    )
    if not client.is_configured:
        raise SystemExit("Antigravity environment not detected (ANTIGRAVITY_LS_ADDRESS / agentapi missing).")
    dev_id = args.dev_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    if dev_id:
        client.register_dev_session(dev_id, project_id=client.project_id or None)
    coord = client.ensure_work_coordinator(project_id=client.project_id or None)
    print(
        json.dumps(
            {
                "coordinator_conversation_id": coord.get("id", ""),
                "coordinator_title": (coord.get("annotations") or {}).get("title", "know-tyi-work"),
                "dev_conversation_id": dev_id,
                "registry_path": str(settings.sessions_registry_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def _cmd_install_sidecar(args: argparse.Namespace) -> None:
    repo_root = Path.cwd().resolve()
    template_path = repo_root / "src" / "know_tyi" / "integrations" / "antigravity" / "sidecar" / "sidecar.json.template"
    if not template_path.exists():
        raise SystemExit(f"Template not found: {template_path}")
    target_dir = Path.home() / ".gemini" / "config" / "sidecars" / "know-tyi-bridge"
    target_dir.mkdir(parents=True, exist_ok=True)
    raw = template_path.read_text(encoding="utf-8")
    raw = raw.replace("${KNOW_TYI_REPO}", str(repo_root).replace("\\", "/"))
    dest = target_dir / "sidecar.json"
    if args.dry_run:
        print(raw)
        return
    if dest.exists() and not args.force:
        shutil.copy2(dest, target_dir / "sidecar.json.bak")
    dest.write_text(raw, encoding="utf-8")
    print(f"Installed sidecar config to {dest}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="know-tyi", description="KnowTyi multimodal agent-native knowledge base")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start FastAPI web UI and embedded multi-process local worker pool")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--local-workers", type=int, default=None)
    p_serve.add_argument("--bulk-workers", type=int, default=None)
    p_serve.add_argument("--data-dir", default="")
    p_serve.add_argument("--no-local-pool", action="store_true")
    p_serve.set_defaults(func=_cmd_serve)

    p_bridge = sub.add_parser("bridge", help="Run Antigravity multi-subsession bridge")
    p_bridge.add_argument("--api-url", default="")
    p_bridge.add_argument("--max-sessions", type=int, default=None)
    p_bridge.add_argument("--model", default="")
    p_bridge.add_argument("--poll-interval", type=float, default=3.0)
    p_bridge.add_argument("--data-dir", default="")
    p_bridge.set_defaults(func=_cmd_bridge)

    p_mcp = sub.add_parser("mcp", help="Run stdio JSON-RPC MCP server")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_agy = sub.add_parser("antigravity", help="Antigravity session & sidecar management")
    agy_sub = p_agy.add_subparsers(dest="agy_command", required=True)

    p_setup = agy_sub.add_parser("setup-sessions", help="Ensure know-tyi-work coordinator and isolate know-dev")
    p_setup.add_argument("--project-id", default="")
    p_setup.add_argument("--dev-id", default="")
    p_setup.add_argument("--data-dir", default="")
    p_setup.set_defaults(func=_cmd_setup_sessions)

    p_sidecar = agy_sub.add_parser("install-sidecar", help="Install know-tyi-bridge sidecar.json for Antigravity App")
    p_sidecar.add_argument("--force", action="store_true")
    p_sidecar.add_argument("--dry-run", action="store_true")
    p_sidecar.set_defaults(func=_cmd_install_sidecar)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
