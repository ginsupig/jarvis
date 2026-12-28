"""Operator-selected artifact checks snapshotted before an unattended run.
Checks inspect bounded files; they never execute generated code or shell text.
"""
import ast
import hashlib
import json
from pathlib import Path
import repo_read

MAX_BYTES=1024*1024
MAX_ARTIFACTS=20


def json_equal(actual, expected):
    """JSON booleans are distinct from numbers, unlike Python's True == 1."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            json_equal(actual[key], expected[key]) for key in actual)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            json_equal(a, b) for a, b in zip(actual, expected))
    return actual == expected


def reject_constant(value):
    raise ValueError("non-finite JSON constant")


def validate(value):
    if not isinstance(value,dict) or set(value)-{"artifacts","require_tests"}:
        raise ValueError("acceptance must contain artifacts and optional require_tests")
    artifacts=value.get("artifacts")
    if not isinstance(artifacts,list) or not 1<=len(artifacts)<=MAX_ARTIFACTS:
        raise ValueError("acceptance requires one to twenty artifact checks")
    if type(value.get("require_tests",False)) is not bool:
        raise ValueError("require_tests must be boolean")
    for item in artifacts:
        if not isinstance(item,dict) or set(item)-{"path","format","equals","contains","functions","required_keys"}:
            raise ValueError("unsupported artifact check")
        raw=item.get("path")
        if not isinstance(raw,str) or not raw or len(raw)>240 or Path(raw).is_absolute() or ".." in Path(raw).parts:
            raise ValueError("relative artifact path required")
        if item.get("format","text") not in {"text","json","python","exists"}:
            raise ValueError("unsupported artifact format")
        for key in ("contains","functions","required_keys"):
            if key in item and (not isinstance(item[key],list) or len(item[key])>30 or
                                not all(isinstance(x,str) and len(x)<=500 for x in item[key])):
                raise ValueError("bounded string checks required")
        if "equals" in item and item.get("format")!="json":
            raise ValueError("equals requires JSON format")
        if "functions" in item and item.get("format")!="python":
            raise ValueError("functions requires Python format")
        if "required_keys" in item and item.get("format")!="json":
            raise ValueError("required_keys requires JSON format")
    encoded=json.dumps(value,allow_nan=False)
    if len(encoded)>32000: raise ValueError("acceptance contract too large")
    return json.loads(encoded)


def verify(root,contract):
    contract=validate(contract);checks=[]
    for item in contract["artifacts"]:
        check={"path":item["path"],"passed":False}
        try:
            path=repo_read.resolve_within(Path(root),item["path"])
            with path.open("rb") as stream: data=stream.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES: raise ValueError("artifact exceeds size bound")
            kind=item.get("format","text")
            text=data.decode("utf-8") if kind!="exists" else ""
            if any(fragment not in text for fragment in item.get("contains",[])):
                raise ValueError("required text missing")
            if kind=="json":
                value=json.loads(text, parse_constant=reject_constant)
                if "equals" in item and not json_equal(value,item["equals"]): raise ValueError("JSON differs from expected value")
                if item.get("required_keys") and (not isinstance(value,dict) or
                    any(k not in value for k in item["required_keys"])):
                    raise ValueError("required JSON keys missing")
            if kind=="python":
                tree=ast.parse(text)
                functions={n.name for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
                if any(name not in functions for name in item.get("functions",[])):
                    raise ValueError("required Python function missing")
            check.update(passed=True,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data))
        except (OSError,UnicodeError,ValueError,SyntaxError,repo_read.Refused):
            # No file body or potentially secret exception text enters reporting.
            check["reason"]="artifact did not satisfy the snapshotted check"
        checks.append(check)
    return {"source":"artifact_contract","passed":all(c["passed"] for c in checks),
            "require_tests":contract.get("require_tests",False),"checks":checks}
