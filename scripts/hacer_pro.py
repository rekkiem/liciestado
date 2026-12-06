#!/usr/bin/env python3
"""scripts/hacer_pro.py — Pasa un usuario existente a plan Pro (y opcionalmente admin).

Uso:
  python scripts/hacer_pro.py correo@dominio.cl            # plan pro
  python scripts/hacer_pro.py correo@dominio.cl --admin    # pro + administrador
  python scripts/hacer_pro.py correo@dominio.cl --free     # volver a free
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dotenv import load_dotenv

load_dotenv()

from app.database import get_db, init_db
from app.models import User


def main():
    p = argparse.ArgumentParser()
    p.add_argument("email")
    p.add_argument("--admin", action="store_true", help="además, hacerlo administrador")
    p.add_argument("--free", action="store_true", help="volver a plan free")
    a = p.parse_args()

    init_db()
    with get_db() as db:
        u = db.query(User).filter_by(email=a.email.strip().lower()).first()
        if not u:
            sys.exit(f"Usuario no encontrado: {a.email} (regístralo primero en /register)")
        u.plan = "free" if a.free else "pro"
        if a.admin:
            u.is_admin = True
        u.activo = True
        print(f"OK: {u.email} -> plan={u.plan} admin={u.is_admin}")


if __name__ == "__main__":
    main()
