"""Set the visible placeholder in a fresh source copy. Python standard library only."""
from pathlib import Path
import argparse
import re

root = Path(__file__).resolve().parent
files = [
    "saas/app.py", "saas/README.md", "saas/static/app.js", "saas/static/index.html",
    "saas/static/manifest.webmanifest", "saas/static/checkout.html", "saas/static/checkout.js",
    "mockups/Workspace-Web.html", "mockups/Workspace-Mobile.html",
    "mockups/Call-Desk.html", "mockups/Billing-Lab.html"
]
marker = "Your Brand"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="2 to 22 letters, numbers, spaces or hyphens")
    parser.add_argument("--check", action="store_true", help="List changes without writing files")
    args = parser.parse_args()
    label = args.name.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 -]{0,20}[A-Za-z0-9]", label) or marker in label:
        parser.error("Use a short display name such as Cloud Desk.")
    changes = {}
    for path in files:
        file = root/path
        if file.resolve() != file or not file.is_file():
            parser.error("Missing or linked file " + path)
        old = file.read_text(encoding="utf-8")
        if marker not in old:
            parser.error("This tool expects a fresh copy. Placeholder missing from " + path)
        changes[file] = old.replace(marker, label)
    for file, text in changes.items():
        print(file.relative_to(root))
        if not args.check:
            file.write_text(text, encoding="utf-8")
    print("Checked" if args.check else "Updated", len(changes), "files.")


if __name__ == "__main__":
    main()
