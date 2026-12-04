"""Fail (exit 1) if a folder contains personal files, secrets or forbidden terms.

Usage: python tools/privacy_scan.py <folder>

Used on the repo and on the Windows build output before a release.
"""
import hashlib
import os
import re
import sys
from pathlib import Path

# SHA-256 hashes of lower-cased forbidden words (and two-word sequences joined by a single
# space). Stored as hashes so the terms themselves never appear in this public repo.
FORBIDDEN_TERM_HASHES: set[str] = {
    "64a1e1972b663b35a8c06b453ce018251efef00925fb414217f6087f179031b8",
    "a2e60986d78016c900118a5a6e21e6afc86a2376ebabdac52eae1644ef065329",
    "07eb034ef7119f3142143792b6a91429ea645e3dd21cd48251d5332abf7486a2",
    "7f75e92fb30887e75f4206cb20b9bf336a34aefc8743a20d31deb9de0fdbd11d",
    "fb7da4f6b43b15ba9b43dfd5e0be76125d9a51098234669adc60dd70e53670b1",
    "2923445ab6a8557d91fd84d9ceffc424801d027f1d6af64ff05e454c9a65b7e1",
    "4bc139d0da1116b8c2520320c1942c1a5b51956112d724d490ae563badd87e3c",
    "994f725225739441e53a86aaaff99b6636f8cbccfa8cf3eb40f8a7cae0fa5114",
    "6272fc12eda44e1fa309342d15b570907c3fa4a57529fb33319a2d54181fc71f",
    "d6b26c0e79a22506415ec581d7271d3301efa100b79667471380449c75d3da11",
    "1b8bba9328f52847a87ce5c2e59ba4b680c14fc5d16534e6536d20fa58da745f",
    "88957cc03794d9df4c9d905e12f74c1d48e2b16f75e26bf5406a89b82d29756b",
    "d677b29305bc7a08c01e5b41d9e376642ae8a51001e78334cd38a1b5c37b22a9",
    "9c345418db160dbfdae9c73c00e4facaa0930ccfc019bb661190b0d62b4d5cb8",
    "ff2033313d77ea914cef432b1bfebcc335c176e888ebc94d96eae431027014d3",
}

SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache"}
BIG_FILE = 5 * 1024 * 1024
KEY_PATTERNS = [
    ("Google API key", re.compile(rb"AIza[0-9A-Za-z_-]{35}")),
    ("Anthropic key", re.compile(rb"sk-ant-[0-9A-Za-z_-]{10,}")),
    # needs a base64 body, so library code that merely mentions the header is not flagged
    ("private key block", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{40,}")),
]
FORBIDDEN_FILE_PATTERNS = [".env", "jobs*.db", "master_cv.md", "profiles.seed.json"]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def forbidden_terms_in(text: str) -> list[str]:
    """Return the hashes of forbidden words or word pairs found in text."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    candidates = set(words) | {f"{a} {b}" for a, b in zip(words, words[1:])}
    return sorted(h for h in map(_sha, candidates) if h in FORBIDDEN_TERM_HASHES)


def _read(path: Path) -> bytes:
    """Read a file; on Windows use the long-path prefix so deep site-packages paths work."""
    if os.name == "nt":
        with open("\\\\?\\" + str(path.resolve()), "rb") as f:
            return f.read()
    return path.read_bytes()


def scan(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if SKIP_DIRS & set(rel.parts):
            continue
        name = path.name
        if path.is_dir():
            if name == ".edge_scraper_profile":
                problems.append(f"{rel}: browser profile folder")
            elif name == "cv_outputs":
                extra = [p for p in path.rglob("*") if p.is_file() and p.name != ".gitkeep"]
                if extra:
                    problems.append(f"{rel}: contains generated CVs ({len(extra)} file(s))")
            continue
        if any(Path(name).match(pat) for pat in FORBIDDEN_FILE_PATTERNS):
            problems.append(f"{rel}: forbidden file")
        if ".edge_scraper_profile" in rel.parts:
            continue
        try:
            data = _read(path)
        except OSError as exc:
            problems.append(f"{rel}: unreadable ({exc})")
            continue
        for label, pat in KEY_PATTERNS:
            if pat.search(data):
                problems.append(f"{rel}: {label}")
        if len(data) > BIG_FILE or b"\0" in data[:8192] or "site-packages" in rel.parts:
            continue  # large, binary or third-party library code: keys only
        for h in forbidden_terms_in(data.decode("utf-8", errors="ignore")):
            problems.append(f"{rel}: forbidden term (hash {h[:12]}...)")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not Path(argv[1]).is_dir():
        print(__doc__)
        return 2
    problems = scan(Path(argv[1]))
    for p in problems:
        print("FAIL", p)
    print(f"privacy scan: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
