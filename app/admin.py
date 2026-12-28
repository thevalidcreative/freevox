"""Server owner commands. Run with: python -m app.admin reset-password EMAIL"""
import getpass
import sys

from . import auth, db


def main(args: list[str]) -> str | None:
    if len(args) != 2 or args[0] != "reset-password":
        return "Usage: python -m app.admin reset-password EMAIL"
    db.init_schema()
    user = db.one("SELECT id FROM users WHERE email=?", args[1].strip().lower())
    if not user:
        return "No account has that email."
    password = getpass.getpass("New password: ")
    if problem := auth.password_problem(password):
        return problem
    if getpass.getpass("Repeat it: ") != password:
        return "Those passwords don't match."
    auth.set_password(user["id"], password)
    print("Password changed. That account has been signed out everywhere.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
