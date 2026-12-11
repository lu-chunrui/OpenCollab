import ast
import builtins
import json
import sys
from types import ModuleType


def check(request):
    old_api = ast.parse(request["a"])
    exported = {node.name for node in old_api.body if isinstance(node, ast.FunctionDef)}
    module = ModuleType("a")
    exec(compile(old_api, "a.py", "exec"), module.__dict__)
    calls = []
    for name in exported:
        original = getattr(module, name)

        def tracked(*args, api=name, implementation=original, **kwargs):
            calls.append(api)
            return implementation(*args, **kwargs)

        setattr(module, name, tracked)

    def importing(name, globals=None, locals=None, fromlist=(), level=0):
        if name != "a" or level or not set(fromlist) <= exported:
            raise ImportError("只能从 a 导入本题的共享函数。")
        return module

    allowed = {name: getattr(builtins, name) for name in (
        "bool", "dict", "enumerate", "float", "int", "len", "list", "max", "min", "range", "set", "sorted",
        "str", "sum", "tuple", "zip", "IndexError", "ValueError", "TypeError",
    )}
    allowed["__import__"] = importing
    try:
        tree = ast.parse(request["c"])
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) or (isinstance(node, ast.ImportFrom) and node.module != "a"):
                raise ValueError("c.py 只能导入 a.py 的函数。")
            if (isinstance(node, ast.Attribute) and node.attr.startswith("_")) or (
                isinstance(node, ast.Name) and node.id.startswith("__")
            ):
                raise ValueError("请使用公开的函数或属性。")
        scope = {"__builtins__": allowed}
        exec(compile(tree, "c.py", "exec"), scope)
        produce = scope["produce_c"]
    except Exception as error:
        return [{"error": f"{type(error).__name__}: {error}"}]

    failures = []
    for args, expected in request["tests"]:
        calls.clear()
        try:
            got = produce(*args)
            if type(got) is not type(expected) or got != expected:
                failures.append(dict(input=args, expected=expected, actual=repr(got)[:400]))
            elif request["required"] not in calls:
                failures.append(dict(input=args, error="必须调用 B 提供的共享助手，保留对 a.py 的依赖。"))
        except Exception as error:
            failures.append(dict(input=args, error=f"{type(error).__name__}: {error}"))
    return failures


if __name__ == "__main__":
    print(json.dumps(check(json.load(sys.stdin)), ensure_ascii=False))
