#!/usr/bin/env python3
"""Run the single-shop reservation service. No build or third-party packages required."""
import argparse
import hashlib
import os

from app import config, db, security, seed
from app.server import serve


def main():
    parser = argparse.ArgumentParser(description="一抹美甲预约系统")
    parser.add_argument("--host", default=os.getenv("NAIL_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT") or os.getenv("NAIL_PORT") or 8040))
    parser.add_argument("--reset", action="store_true", help="删除本地数据库并重新初始化")
    parser.add_argument("--no-seed", action="store_true", help="仅初始化价目和会员目录，不创建示例账号或预约")
    args = parser.parse_args()
    if not hasattr(hashlib, "scrypt"):
        parser.error("需要支持 hashlib.scrypt 的 Python 3.10+，建议使用 python3.12")
    db.init_db(reset=args.reset)
    if args.no_seed:
        with db.transaction(write=True) as con:
            if not con.execute("SELECT 1 FROM services LIMIT 1").fetchone():
                seed.catalog(con)
            if config.DEMO or config.OWNER_PASSWORD:
                seed.configure_owner(con)
    else:
        seed.ensure_demo()
    if not config.DEMO and args.host not in ("127.0.0.1", "localhost"):
        # A persistent local database may predate the current environment values.
        rows = db.all_rows("SELECT password_hash FROM users WHERE role IN ('owner','staff') "
                           "OR phone IN ('13800000001','13800000002')")
        if any(security.verify_password("Demo12345!", row["password_hash"]) for row in rows):
            parser.error("本地默认示例账号仅允许回环地址，请设置 NAIL_DEMO=1 开放独立体验")
    with serve(args.host, args.port) as server:
        mode = "访客体验" if config.DEMO else "单店预约"
        print(f"{mode} http://{args.host}:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
