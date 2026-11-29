"""Small, safe tools shared by the examples."""
import ast
import operator
from pathlib import Path

DOCS = Path(__file__).parent / "docs"


def list_docs() -> list:
    """List the available company documents."""
    return sorted(p.name for p in DOCS.glob("*.md"))


def read_doc(name: str) -> str:
    """Read one company document by file name, e.g. 'sales_2026.md'."""
    path = (DOCS / name).resolve()
    if path.parent != DOCS.resolve() or not path.exists():
        raise FileNotFoundError(name)
    return path.read_text()


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculator(expression: str) -> str:
    """Evaluate an arithmetic expression, e.g. '(190-131)/131*100'. Supports + - * / ** and parentheses."""
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("only arithmetic is allowed")
    return str(round(ev(ast.parse(expression, mode="eval").body), 4))


