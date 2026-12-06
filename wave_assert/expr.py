"""Safe X/Z-aware boolean & arithmetic expression evaluator for sampled VCD states."""

from __future__ import annotations

import ast
import operator
import re

from .vcd import VcdError, VcdTrace, resolve_signal

_IDENT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.]*)\b")
_V_LIT_RE = re.compile(r"\b\d+'([bBoOdDhH])([0-9a-fA-FxXzZ_]+)\b")

_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.LShift: operator.lshift,
    ast.RShift: operator.rshift,
}


def has_xz(bits: str) -> bool:
    return any(c in ("x", "z") for c in bits.lower())


def bits_to_int(bits: str) -> int | None:
    if has_xz(bits):
        return None
    return int(bits, 2)


def _normalize_expr(expr: str) -> str:
    txt = expr.strip()
    txt = txt.replace("&&", " and ").replace("||", " or ")
    txt = re.sub(r"!(?!=)", " not ", txt)

    def _lit_sub(m: re.Match[str]) -> str:
        base = {"b": 2, "o": 8, "d": 10, "h": 16}[m.group(1).lower()]
        digits = m.group(2).replace("_", "")
        return str(int(digits, base))

    return _V_LIT_RE.sub(_lit_sub, txt)


def extract_referenced_signals(expr: str, trace: VcdTrace) -> list[str]:
    """Return user signal names referenced in expr that exist in trace."""
    norm = _normalize_expr(expr)
    try:
        tree = ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        raise VcdError(f"Invalid assertion expression {expr!r}: {exc}") from exc

    found: list[str] = []
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id not in ("and", "or", "not", "True", "False"):
            resolve_signal(trace, node.id)  # validate existence
            if node.id not in seen:
                seen.add(node.id)
                found.append(node.id)
    return found


def eval_expr(
    expr: str,
    trace: VcdTrace,
    values: dict[str, str],
) -> int | bool | None:
    """Evaluate a boolean or integer expression over sampled signal values (None if X/Z)."""
    norm = _normalize_expr(expr)
    try:
        tree = ast.parse(norm, mode="eval")
    except SyntaxError as exc:
        raise VcdError(f"Invalid expression {expr!r}: {exc}") from exc

    def _eval(node: ast.AST) -> int | bool | None:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, bool)):
            return int(node.value)
        if isinstance(node, ast.Name):
            full = resolve_signal(trace, node.id)
            return bits_to_int(values.get(full, "x"))
        if isinstance(node, ast.Attribute):
            # Support hierarchical names like top.u_dut.valid
            parts: list[str] = []
            cur: ast.AST = node
            while isinstance(cur, ast.Attribute):
                parts.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                parts.append(cur.id)
                full = resolve_signal(trace, ".".join(reversed(parts)))
                return bits_to_int(values.get(full, "x"))
            raise VcdError(f"Unsupported attribute in {expr!r}")
        if isinstance(node, ast.UnaryOp):
            val = _eval(node.operand)
            if val is None:
                return None
            if isinstance(node.op, ast.Not):
                return not bool(val)
            if isinstance(node.op, ast.Invert):
                return ~int(val)
            if isinstance(node.op, ast.USub):
                return -int(val)
            raise VcdError(f"Unsupported unary op in {expr!r}")
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                for vnode in node.values:
                    v = _eval(vnode)
                    if v is None:
                        return None
                    if not bool(v):
                        return False
                return True
            if isinstance(node.op, ast.Or):
                saw_none = False
                for vnode in node.values:
                    v = _eval(vnode)
                    if v is None:
                        saw_none = True
                    elif bool(v):
                        return True
                return None if saw_none else False
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            lv = _eval(node.left)
            rv = _eval(node.right)
            if lv is None or rv is None:
                return None
            return _BIN_OPS[type(node.op)](int(lv), int(rv))
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            op_t = type(node.ops[0])
            if op_t not in _CMP_OPS:
                raise VcdError(f"Unsupported comparison in {expr!r}")
            lv = _eval(node.left)
            rv = _eval(node.comparators[0])
            if lv is None or rv is None:
                return None
            return _CMP_OPS[op_t](int(lv), int(rv))
        raise VcdError(f"Unsupported expression construct in {expr!r}")

    return _eval(tree)
