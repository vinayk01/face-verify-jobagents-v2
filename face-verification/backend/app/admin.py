"""Server-side recovery commands. Run inside the backend container:

    docker compose exec backend python -m app.admin list-users
    docker compose exec backend python -m app.admin reset-face you@example.com
    docker compose exec backend python -m app.admin set-password you@example.com
"""
import getpass
import sys

from sqlalchemy import select

from .db import SessionLocal
from .models import User
from .security import hash_password


def _user(db, email):
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if not user:
        sys.exit(f"No account with email {email}")
    return user


def main(argv):
    if not argv or argv[0] not in {"list-users", "reset-face", "set-password"}:
        sys.exit(__doc__)
    db = SessionLocal()
    try:
        if argv[0] == "list-users":
            for u in db.scalars(select(User).order_by(User.id)):
                print(u.id, u.email, "face enrolled" if u.face_template else "no face")
            return
        if len(argv) < 2:
            sys.exit(__doc__)
        user = _user(db, argv[1])
        if argv[0] == "reset-face":
            user.face_template = None
            user.consent_at = None
            user.consent_version = None
            db.commit()
            print(f"Face data removed for {user.email}. Log in with the password and enroll again.")
        else:
            password = getpass.getpass("New password (min 8 chars): ")
            if len(password) < 8:
                sys.exit("Password too short.")
            user.password_hash = hash_password(password)
            db.commit()
            print("Password updated.")
    finally:
        db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
