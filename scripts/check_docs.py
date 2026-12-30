from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
TOP_LEVEL = {
    "up",
    "stop",
    "autostart",
    "bench",
    "benchmark",
    "do",
    "run",
    "point",
    "mcp",
    "setup",
    "bridge",
    "diagnostics",
    "doctor",
    "logs",
    "history",
    "report",
    "models",
    "config",
    "version",
}
SUBCOMMANDS = {
    "autostart": {"enable", "disable", "status"},
    "bench": {"verify", "summarize", "reaction"},
    "benchmark": {"duplex", "grounding"},
    "models": {"list", "pull"},
    "config": {"path", "show", "edit"},
    "history": {"clear"},
}
INLINE_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
HTML_LINK = re.compile(r"(?:href|src)=[\"']([^\"']+)[\"']")
Command = tuple[tuple[str, ...], tuple[str, ...], str]


def markdown_files() -> list[Path]:
    roots = [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "ROADMAP.md"]
    roots.extend(sorted((ROOT / "docs").glob("*.md")))
    roots.extend(sorted((ROOT / "docs" / "i18n").rglob("*.md")))
    roots.extend(sorted((ROOT / "docs" / "integrations").glob("*.md")))
    roots.extend(sorted((ROOT / "integrations" / "mcp-clients").glob("*.md")))
    roots.extend(sorted((ROOT / "integrations" / "presets").glob("*.md")))
    return roots


def candidates(text: str) -> list[str]:
    found = [match.group(1).strip() for match in INLINE_CODE.finditer(text)]
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence and (stripped == "ydev-pilot" or stripped.startswith("ydev-pilot ")):
            found.append(stripped)
    return found


def parse_command(candidate: str, source: str) -> Command | None:
    if candidate.startswith("uvx ") and " ydev-pilot mcp" in candidate:
        candidate = candidate[candidate.index(" ydev-pilot mcp") + 1 :]
    if candidate != "ydev-pilot" and not candidate.startswith("ydev-pilot "):
        return None
    if candidate.startswith("ydev-pilot @ "):  # a package requirement with a URL
        return None
    try:
        tokens = shlex.split(candidate)
    except ValueError as exc:
        raise ValueError(f"{source}: cannot parse {candidate!r}: {exc}") from exc
    if not tokens or tokens[0] != "ydev-pilot":
        return None
    arguments = tokens[1:]
    path: tuple[str, ...] = ()
    if arguments and not arguments[0].startswith("-"):
        first = arguments[0]
        if first not in TOP_LEVEL:
            raise ValueError(f"{source}: unknown Ydev Pilot command {first!r}")
        path = (first,)
        if first in SUBCOMMANDS and len(arguments) > 1 and not arguments[1].startswith("-"):
            second = arguments[1]
            if second not in SUBCOMMANDS[first]:
                raise ValueError(f"{source}: unknown Ydev Pilot {first} command {second!r}")
            path = (first, second)
    flags = tuple(token for token in arguments if token.startswith("--"))
    return path, flags, source


def check_commands(files: list[Path]) -> list[str]:
    commands: dict[tuple[tuple[str, ...], tuple[str, ...]], str] = {}
    errors: list[str] = []
    for file in files:
        source = file.relative_to(ROOT).as_posix()
        for candidate in candidates(file.read_text(encoding="utf-8")):
            try:
                parsed = parse_command(candidate, source)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if parsed is not None:
                path, flags, origin = parsed
                commands.setdefault((path, flags), origin)
    helps: dict[tuple[str, ...], str] = {}
    for (path, flags), source in sorted(commands.items()):
        if path not in helps:
            result = subprocess.run(
                ["uv", "run", "ydev-pilot", *path, "--help"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            output = result.stdout + result.stderr
            if result.returncode != 0:
                errors.append(f"{source}: Ydev Pilot {' '.join(path)} --help failed: {output}")
                helps[path] = ""
            else:
                helps[path] = output
                print(f"OK Ydev Pilot {' '.join(path)} --help".replace("  ", " "))
        for flag in flags:
            if flag not in helps[path]:
                command = f"ydev-pilot {' '.join(path)}"
                errors.append(f"{source}: {flag} is missing from {command} --help")
    print(f"Checked {len(commands)} documented Ydev Pilot command forms")
    return errors


def link_target(raw: str) -> str | None:
    target = raw.strip()
    if target.startswith("<") and ">" in target:
        target = target[1 : target.index(">")]
    else:
        target = target.split(maxsplit=1)[0]
    if not target or target.startswith("#") or target.startswith("//"):
        return None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
        return None
    target = target.split("#", maxsplit=1)[0].split("?", maxsplit=1)[0]
    return unquote(target) or None


def check_links(files: list[Path]) -> list[str]:
    errors: list[str] = []
    count = 0
    for file in files:
        source = file.relative_to(ROOT).as_posix()
        text = file.read_text(encoding="utf-8")
        targets = [match.group(1) for match in MARKDOWN_LINK.finditer(text)]
        targets.extend(match.group(1) for match in HTML_LINK.finditer(text))
        for raw in targets:
            target = link_target(raw)
            if target is None:
                continue
            count += 1
            resolved = (file.parent / target).resolve()
            if not resolved.exists():
                errors.append(f"{source}: broken relative link {target!r}")
    print(f"Checked {count} relative Markdown and HTML links")
    return errors


def main() -> int:
    files = markdown_files()
    errors = [*check_commands(files), *check_links(files)]
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    if errors:
        print(f"FAILED with {len(errors)} documentation errors", file=sys.stderr)
        return 1
    print("Documentation checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
