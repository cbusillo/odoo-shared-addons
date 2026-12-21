import ast
import os
import re
import sys
from pathlib import Path


def certificate_off_names(tree: ast.Module) -> set[str]:
    names = {"CERT_NONE", "ssl.CERT_NONE", "ssl.VerifyMode.CERT_NONE"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "ssl" and alias.asname:
                    names.update({f"{alias.asname}.CERT_NONE", f"{alias.asname}.VerifyMode.CERT_NONE"})
        elif isinstance(node, ast.ImportFrom) and node.module == "ssl" and node.level == 0:
            for alias in node.names:
                if alias.name == "CERT_NONE" and alias.asname:
                    names.add(alias.asname)
                elif alias.name == "VerifyMode":
                    names.add(f"{alias.asname or alias.name}.CERT_NONE")
    return names


def disables_tls(target: ast.expr, value: ast.expr, certificate_off: set[str]) -> bool:
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)):
        return len(target.elts) == len(value.elts) and any(
            disables_tls(part, item, certificate_off) for part, item in zip(target.elts, value.elts, strict=True)
        )
    if not isinstance(target, ast.Attribute) or target.attr not in {"check_hostname", "verify_mode"}:
        return False
    if isinstance(value, ast.IfExp):
        return disables_tls(target, value.body, certificate_off) or disables_tls(target, value.orelse, certificate_off)
    if target.attr == "check_hostname":
        return isinstance(value, ast.Constant) and value.value is False
    if isinstance(value, ast.Constant):
        return value.value in ("CERT_NONE", "NONE")
    return isinstance(value, (ast.Name, ast.Attribute)) and ast.unparse(value) in certificate_off


def comment_reason(lines: list[str], row: int, column: int) -> bool:
    reasons = []
    for index in range(row - 2, -1, -1):
        line = lines[index]
        comment = line.lstrip()
        if len(line) - len(comment) != column or not comment.startswith("#"):
            break
        prefix, _, reason = comment.removeprefix("#").strip().partition(":")
        if prefix == "insecure-tls":
            reasons.append(reason.strip())
    return bool(reasons and reasons[-1] and not re.fullmatch(r"Q\d+|https?://\S+", reasons[-1]))


def findings(source: str) -> list[int]:
    tree = ast.parse(source)
    certificate_off = certificate_off_names(tree)
    lines = source.splitlines()
    violations = set()
    assignments = sorted(
        (node for node in ast.walk(tree) if isinstance(node, (ast.Assign, ast.AnnAssign))),
        key=lambda node: (node.lineno, node.col_offset),
    )
    justified_ends: dict[tuple[int | None, int], tuple[str, str]] = {}
    for node in assignments:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value is None or not any(disables_tls(target, node.value, certificate_off) for target in targets):
            continue
        target = targets[0] if len(targets) == 1 else None
        binding = (ast.dump(target.value), target.attr) if isinstance(target, ast.Attribute) else None
        if comment_reason(lines, node.lineno, node.col_offset):
            if binding is not None:
                justified_ends[node.end_lineno, node.col_offset] = binding
            continue
        previous = justified_ends.get((node.lineno - 1, node.col_offset))
        if binding is not None and previous is not None and binding[0] == previous[0] and binding[1] != previous[1]:
            continue
        violations.add(node.lineno)
    return sorted(violations)


def main() -> int:
    tracked = sys.stdin.buffer.read()
    if not tracked.endswith(b"\0"):
        sys.stderr.write("TLS scan requires a NUL-terminated list of tracked Python files\n")
        return 2
    failed = False
    for name in tracked[:-1].split(b"\0"):
        path = Path(os.fsdecode(name))
        try:
            if path.is_symlink():
                sys.stderr.write(f"{path}: TLS scan requires a regular Python file\n")
                return 2
            rows = findings(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeError) as error:
            sys.stderr.write(f"{path}: TLS scan could not read or parse Python: {error}\n")
            return 2
        for row in rows:
            sys.stdout.write(f"{path}:{row}: TLS001 disabled TLS verification requires an insecure-tls reason\n")
        failed |= bool(rows)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
