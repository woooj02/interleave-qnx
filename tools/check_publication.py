#!/usr/bin/env python3
"""Check tracked/staged text for common secret and machine-identity leaks."""
import argparse
from pathlib import Path
import re
import subprocess

PATTERNS = {
    "personal home path": re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/"),
    "GitHub credential": re.compile(r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged", action="store_true")
    args = parser.parse_args()
    if args.staged:
        command = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM", "-z"]
    else:
        command = ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    names = subprocess.check_output(command).decode().split("\0")
    issues = []
    for name in filter(None, names):
        path = Path(name)
        if path.name.startswith(".env") and path.name != ".env.example":
            issues.append((name, "environment file"))
        if args.staged:
            data = subprocess.check_output(["git", "show", ":" + name])
        elif path.is_file():
            data = path.read_bytes()
        else:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            issues.append((name, "unexpected binary source"))
            continue
        for category, pattern in PATTERNS.items():
            if pattern.search(text):
                issues.append((name, category))
        if any(not email.endswith("@users.noreply.github.com") for email in EMAIL.findall(text)):
            issues.append((name, "contact email requires manual review"))
    for name, category in issues:
        print(f"{name}: {category}")  # Never print matched secret material.
    if issues:
        raise SystemExit(1)
    print("Publication checks passed for repository source")


if __name__ == "__main__":
    main()

