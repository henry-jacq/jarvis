"""
Restricted expression evaluator for workflow edge conditions.

Replaces Python `eval()` (which cannot be sandboxed by emptying __builtins__)
with an AST interpreter that only understands a small, side-effect-free subset:

    literals, names from the provided scope, subscripts (x["k"], x[0]),
    and/or/not, comparisons (== != < <= > >= in, not in, is, is not),
    arithmetic (+ - * / // %), conditional expressions (a if c else b),
    list/tuple/dict literals, a few pure builtins (len, str, int, float, bool,
    abs, min, max, any, all), and a few str/dict methods (lower, upper, strip,
    startswith, endswith, get, keys, values, items, count).

Attribute access other than those whitelisted methods is rejected, so dunder
escapes such as ().__class__.__base__.__subclasses__() are impossible.
"""
import ast
import operator
from typing import Any, Dict

MAX_EXPRESSION_LENGTH = 500
_MAX_SEQUENCE_RESULT = 10_000  # guards "x" * 10**9 style blowups


class UnsafeExpressionError(ValueError):
    """The expression uses syntax outside the permitted subset."""


_BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
}
_UNARY_OPS = {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}
_CMP_OPS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}
_FUNCTIONS = {
    "len": len, "str": str, "int": int, "float": float, "bool": bool,
    "abs": abs, "min": min, "max": max, "any": any, "all": all,
}
_METHODS = {
    str: {"lower", "upper", "strip", "startswith", "endswith", "count"},
    dict: {"get", "keys", "values", "items"},
    list: {"count"},
}
_CONSTANTS = {"True": True, "False": False, "None": None, "true": True, "false": False, "null": None}


def _parse(expression: str) -> ast.Expression:
    if not isinstance(expression, str) or not expression.strip():
        raise UnsafeExpressionError("Condition expression must be a non-empty string.")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise UnsafeExpressionError(f"Condition expression exceeds {MAX_EXPRESSION_LENGTH} characters.")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as e:
        raise UnsafeExpressionError(f"Invalid condition syntax: {e.msg}") from e
    _check(tree.body)
    return tree


def _check(node: ast.AST) -> None:
    """Static whitelist check so bad expressions are rejected at publish time."""
    if isinstance(node, ast.Constant):
        return
    if isinstance(node, ast.Name):
        if node.id.startswith("_"):
            raise UnsafeExpressionError(f"Name '{node.id}' is not allowed.")
        return
    if isinstance(node, ast.BoolOp):
        for v in node.values:
            _check(v)
        return
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _BIN_OPS:
            raise UnsafeExpressionError(f"Operator {type(node.op).__name__} is not allowed.")
        _check(node.left); _check(node.right)
        return
    if isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY_OPS:
            raise UnsafeExpressionError(f"Operator {type(node.op).__name__} is not allowed.")
        _check(node.operand)
        return
    if isinstance(node, ast.Compare):
        if any(type(op) not in _CMP_OPS for op in node.ops):
            raise UnsafeExpressionError("Comparison operator is not allowed.")
        _check(node.left)
        for c in node.comparators:
            _check(c)
        return
    if isinstance(node, ast.IfExp):
        _check(node.test); _check(node.body); _check(node.orelse)
        return
    if isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Slice):
            raise UnsafeExpressionError("Slices are not allowed.")
        _check(node.value); _check(node.slice)
        return
    if isinstance(node, (ast.List, ast.Tuple)):
        for e in node.elts:
            _check(e)
        return
    if isinstance(node, ast.Dict):
        for k in node.keys:
            if k is None:
                raise UnsafeExpressionError("Dict unpacking is not allowed.")
            _check(k)
        for v in node.values:
            _check(v)
        return
    if isinstance(node, ast.Call):
        if node.keywords:
            raise UnsafeExpressionError("Keyword arguments are not allowed.")
        func = node.func
        if isinstance(func, ast.Name):
            if func.id not in _FUNCTIONS:
                raise UnsafeExpressionError(f"Function '{func.id}' is not allowed.")
        elif isinstance(func, ast.Attribute):
            allowed = set().union(*_METHODS.values())
            if func.attr not in allowed:
                raise UnsafeExpressionError(f"Method '{func.attr}' is not allowed.")
            _check(func.value)
        else:
            raise UnsafeExpressionError("Only simple function and method calls are allowed.")
        for a in node.args:
            if isinstance(a, ast.Starred):
                raise UnsafeExpressionError("Argument unpacking is not allowed.")
            _check(a)
        return
    raise UnsafeExpressionError(f"Syntax '{type(node).__name__}' is not allowed in conditions.")


def _eval(node: ast.AST, scope: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in scope:
            return scope[node.id]
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise NameError(f"Unknown name '{node.id}' in condition.")
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            result = True
            for v in node.values:
                result = _eval(v, scope)
                if not result:
                    return result
            return result
        result = False
        for v in node.values:
            result = _eval(v, scope)
            if result:
                return result
        return result
    if isinstance(node, ast.BinOp):
        result = _BIN_OPS[type(node.op)](_eval(node.left, scope), _eval(node.right, scope))
        if isinstance(result, (str, list, tuple)) and len(result) > _MAX_SEQUENCE_RESULT:
            raise ValueError("Condition produced an oversized value.")
        return result
    if isinstance(node, ast.UnaryOp):
        return _UNARY_OPS[type(node.op)](_eval(node.operand, scope))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, scope)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, scope)
            if not _CMP_OPS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _eval(node.body, scope) if _eval(node.test, scope) else _eval(node.orelse, scope)
    if isinstance(node, ast.Subscript):
        return _eval(node.value, scope)[_eval(node.slice, scope)]
    if isinstance(node, ast.List):
        return [_eval(e, scope) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval(e, scope) for e in node.elts)
    if isinstance(node, ast.Dict):
        return {_eval(k, scope): _eval(v, scope) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.Call):
        args = [_eval(a, scope) for a in node.args]
        if isinstance(node.func, ast.Name):
            return _FUNCTIONS[node.func.id](*args)
        target = _eval(node.func.value, scope)
        allowed = next((m for t, m in _METHODS.items() if isinstance(target, t)), set())
        if node.func.attr not in allowed:
            raise UnsafeExpressionError(
                f"Method '{node.func.attr}' is not allowed on {type(target).__name__}."
            )
        return getattr(target, node.func.attr)(*args)
    raise UnsafeExpressionError(f"Syntax '{type(node).__name__}' is not allowed in conditions.")


def validate_expression(expression: str) -> None:
    """Raise UnsafeExpressionError if the expression is not in the permitted subset."""
    _parse(expression)


def safe_eval(expression: str, scope: Dict[str, Any]) -> Any:
    """Evaluate a whitelisted expression against `scope` without using Python eval()."""
    return _eval(_parse(expression).body, scope)
