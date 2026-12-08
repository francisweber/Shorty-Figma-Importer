"""Existing H property comparison, independent of captures and generators."""
import hashlib
import json
import re
from .composition import content_json as json_bytes

MISSING = object()
DECLARATION = re.compile(r"    (--[a-z][a-z0-9-]*): (#[0-9a-f]{6}|normal|-?[0-9]+(?:\.[0-9]+)?(?:px|em)?);")

def sha256(data):
    return hashlib.sha256(data).hexdigest()

def same(left, right):
    if left is MISSING or right is MISSING:
        return left is right
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)

def state(value):
    return {"present": False} if value is MISSING else {"present": True, "value": value}

def merge_values(base, incoming, local, path, changes):
    if all(isinstance(value, dict) for value in (base, incoming, local)):
        result = {}
        for key in dict.fromkeys((*local, *incoming, *base)):
            name = key.replace("~", "~0").replace("/", "~1")
            value = merge_values(base.get(key, MISSING), incoming.get(key, MISSING),
                                 local.get(key, MISSING), f"{path}/{name}", changes)
            if value is not MISSING:
                result[key] = value
        return result
    design_changed = not same(base, incoming)
    local_changed = not same(base, local)
    if not design_changed and not local_changed:
        return local
    if design_changed and local_changed:
        status = "converged" if same(incoming, local) else "conflict"
    else:
        status = "design-only" if design_changed else "local-only"
    changes.append({"property": path or "/", "status": status, "base": state(base),
                    "incoming": state(incoming), "local": state(local)})
    return incoming if status == "design-only" else local

def scss_bytes(values):
    return (":root {\n" + "".join(f"    {key}: {value};\n" for key, value in values.items())
            + "}\n").encode("utf-8")

def parse_scss(data):
    lines = data.decode("utf-8").splitlines()
    if len(lines) < 2 or lines[0] != ":root {" or lines[-1] != "}":
        raise ValueError("Expected the generated :root block")
    values = {}
    for line in lines[1:-1]:
        match = DECLARATION.fullmatch(line)
        if not match or match[1] in values:
            raise ValueError("Unsupported or duplicate SCSS declaration")
        values[match[1]] = match[2]
    if scss_bytes(values) != data:
        raise ValueError("SCSS differs from the supported generated format")
    return values

def parse_json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    value = json.loads(data, object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value

def file_compare(base, incoming, local, reason):
    if incoming == base or incoming == local:
        return ("unchanged" if incoming == local == base else "local-preserved"), [], None
    if local == base:
        return "candidate", [], incoming
    return "conflict", [{"property": "<file>", "status": "conflict", "reason": reason,
                         "baseSha256": sha256(base), "incomingSha256": sha256(incoming),
                         "localSha256": sha256(local)}], None

def compare(path, base, incoming, local):
    if local is MISSING:
        return "blocked", [{"property": "<file>", "reason": "Local file is missing"}], None
    if incoming == local == base:
        return file_compare(base, incoming, local, None)
    parse, serialize = (parse_json, json_bytes) if path.endswith(".json") else (parse_scss, scss_bytes)
    try:
        original, proposed, current = [parse(value) for value in (base, incoming, local)]
    except (ValueError, UnicodeError) as error:
        return file_compare(base, incoming, local, str(error))
    changes = []
    result = merge_values(original, proposed, current, "", changes)
    if any(change["status"] == "conflict" for change in changes):
        return "conflict", changes, None
    if same(result, current):
        return "local-preserved", changes, None
    if local != base:
        # Detect local formatting and key-order edits that a serializer might discard.
        before = serialize(current)
        if before != local or (same(original, current) and base != local):
            return file_compare(base, incoming, local, "Local formatting or ordering requires review")
        common = original.keys() & current.keys()
        if [key for key in original if key in common] != [key for key in current if key in common]:
            return file_compare(base, incoming, local, "Local ordering requires review")
    return "candidate", changes, incoming if local == base else serialize(result)
