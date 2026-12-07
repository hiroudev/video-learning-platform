"""Command line: python -m app <command>

  init-db                       create / migrate the database
  ingest PATH                   import a publish bundle, or every bundle under PATH
  make-bundle --out DIR ...     build a bundle from loose files (legacy videos)
  serve [--port 8000]           development server (127.0.0.1 only, no nginx)
  backup DEST                   consistent copy of the database
  export FILE / import FILE     service-side data (series, translations edits, materials, order)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings
from .db import check_sqlite, connect, migrate


def _conn(settings: Settings):
    check_sqlite()
    conn = connect(settings.database_path)
    migrate(conn)
    return conn


def cmd_init_db(settings, args):
    check_sqlite()
    conn = connect(settings.database_path)
    applied = migrate(conn)
    print(f"database: {settings.database_path}")
    print("applied: " + (", ".join(applied) if applied else "nothing (up to date)"))


def cmd_ingest(settings, args):
    from .ingest import BundleError, ingest_path

    conn = _conn(settings)
    try:
        results = ingest_path(conn, settings, Path(args.path))
    except BundleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    failed = 0
    for r in results:
        mark = {"ok": "OK  ", "skipped": "SKIP", "error": "FAIL"}[r.status]
        print(f"{mark} {r.video_id or r.bundle.name} {r.build_id or ''} rev={r.bundle_rev or '-'}  {r.message}")
        failed += r.status == "error"
    return 1 if failed else 0


def cmd_make_bundle(settings, args):
    from .ingest import make_bundle

    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    out = make_bundle(
        Path(args.out), video=Path(args.video), poster=Path(args.poster), manifest_path=Path(args.manifest),
        meta=meta, zh_path=Path(args.zh) if args.zh else None,
    )
    print(f"bundle written: {out}")


def cmd_serve(settings, args):
    import threading

    from werkzeug.serving import run_simple

    from . import create_app, create_material_app

    problems = settings.problems()
    if problems and not args.insecure_dev:
        for p in problems:
            print("config:", p, file=sys.stderr)
        print("set them in .env, or pass --insecure-dev for a throwaway local run", file=sys.stderr)
        return 2
    app = create_app(settings, allow_insecure=args.insecure_dev)
    if settings.material_origin:
        from urllib.parse import urlsplit

        mport = urlsplit(settings.material_origin).port or 8081
        mapp = create_material_app(settings)
        threading.Thread(
            target=run_simple, args=(args.host, mport, mapp), kwargs={"threaded": True}, daemon=True
        ).start()
        print(f"materials on http://{args.host}:{mport}")
    run_simple(args.host, args.port, app, threaded=True, use_reloader=False)


def cmd_backup(settings, args):
    from .db import backup

    conn = _conn(settings)
    backup(conn, Path(args.dest))
    print(f"backup written: {args.dest}")


def cmd_export(settings, args):
    from .transfer import export_data

    conn = _conn(settings)
    data = export_data(conn, settings)
    Path(args.file).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"exported to {args.file}")


def cmd_import(settings, args):
    from .transfer import import_data

    conn = _conn(settings)
    summary = import_data(conn, settings, json.loads(Path(args.file).read_text(encoding="utf-8")))
    print(summary)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db").set_defaults(func=cmd_init_db)
    p = sub.add_parser("ingest")
    p.add_argument("path")
    p.set_defaults(func=cmd_ingest)
    p = sub.add_parser("make-bundle")
    for name in ("out", "video", "poster", "manifest", "meta"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--zh")
    p.set_defaults(func=cmd_make_bundle)
    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--insecure-dev", action="store_true", help="allow default secret/password (local only)")
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("backup")
    p.add_argument("dest")
    p.set_defaults(func=cmd_backup)
    p = sub.add_parser("export")
    p.add_argument("file")
    p.set_defaults(func=cmd_export)
    p = sub.add_parser("import")
    p.add_argument("file")
    p.set_defaults(func=cmd_import)
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if args.cmd == "serve" and args.host not in ("127.0.0.1", "::1", "localhost"):
        print("serve is for local development and listens on 127.0.0.1 only; use gunicorn + nginx", file=sys.stderr)
        return 2
    return args.func(settings, args) or 0


if __name__ == "__main__":
    sys.exit(main())
