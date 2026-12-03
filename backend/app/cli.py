"""Admin commands.

    python -m app.cli create-admin EMAIL

Creates an admin, or turns an existing user into an active admin with a new
password (account recovery). The password is read from the terminal, never
from arguments or the environment.
"""

import argparse
import getpass
import sys

from pydantic import ValidationError

from . import auth, database, models, schemas
from .roles import Role


def create_admin(email: str, password: str) -> models.User:
    """Create or promote ``email`` to an active admin with ``password``; ValueError on invalid input."""
    try:
        valid = schemas.UserCreate(email=email, password=password, role=Role.ADMIN)
    except ValidationError as exc:
        raise ValueError("; ".join(error["msg"] for error in exc.errors())) from exc

    with database.SessionLocal() as db:
        user = db.query(models.User).filter(models.User.email == valid.email).first()
        if user is None:
            user = models.User(email=valid.email)
            db.add(user)
        user.password_hash = auth.hash_password(valid.password)
        user.role = Role.ADMIN.value
        user.is_active = True
        db.commit()
        db.refresh(user)
    auth.revoke_sessions(user.id)
    return user


def _read_new_password() -> str:
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-admin", help="create an admin or reset one").add_argument("email")
    args = parser.parse_args(argv)

    try:
        user = create_admin(args.email, _read_new_password())
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Admin ready: {user.email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
