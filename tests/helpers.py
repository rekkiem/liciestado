"""Utilidades compartidas por los tests."""
from __future__ import annotations


def mk_user(email, plan="pro", admin=False):
    from app.auth import hashear_password
    from app.database import SessionLocal
    from app.models import User
    with SessionLocal() as db:
        u = User(email=email, password_hash=hashear_password("pass12345"),
                 plan=plan, activo=True, is_admin=admin)
        db.add(u)
        db.commit()
        return u.id
