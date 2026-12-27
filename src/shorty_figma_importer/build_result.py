"""Consume Shorty's build evidence. Routing belongs exclusively to Core."""
from pathlib import Path
import re
from urllib.parse import urlsplit

from .output_contract import SLUG, parse_json, parts, read_file

# Explicit historical runtimes, not package-version detection or retry on failure.
LEGACY = {
    "a3749d58821ec74871874a7ce1436e56e9e65e0e",  # public 2.1.0 pin
    "e231b729c52ad523459ca186918f3b8c887b7cd4",  # public tag
}


def settings(root):
    try:
        config = parse_json(read_file(root, "shorty.config.json"))
    except FileNotFoundError:
        return {}  # isolated source-only inventories
    if (not isinstance(config, dict) or not isinstance(config.get("paths", {}), dict)
            or not isinstance(config.get("site", {}), dict)):
        raise ValueError("Invalid Shorty project paths")
    return config


def output_dir(root):
    paths = settings(root).get("paths", {})
    name = paths.get("output", "dist")
    protected = {"pages", "components", "layouts", "schemas", "assets", "data",
                 "figma", "node_modules", "package.json", "package-lock.json",
                 "shorty.config.json", "shorty.figma.json"}
    protected.update(parts(value)[0].casefold() for key, value in paths.items() if key != "output")
    if (len(parts(name)) != 1 or name.casefold() in protected or
            (root/name).is_symlink() or ((root/name).exists() and not (root/name).is_dir())):
        raise ValueError(f"Unsafe or unsupported Shorty output directory: {name}")
    return name


def project_ignore(root, excluded=None):
    output = output_dir(root)

    def ignore(directory, entries):
        relative = Path(directory).relative_to(root)
        return [entry for entry in entries if entry == "__pycache__" or
                (relative == Path('.') and entry in (".git", output)) or relative / entry == excluded]
    return ignore


def page_ids(project):
    pages = project
    for segment in parts(settings(project).get("paths", {}).get("pages", "pages")):
        pages = pages / segment
        if pages.is_symlink():
            raise ValueError("Unsafe pages directory")
    ids = {entry.name for entry in pages.iterdir() if not entry.is_symlink() and entry.is_dir()}
    if not ids:
        raise ValueError("Missing project pages")
    return ids


def legacy_data(project):
    config = settings(project)
    if any(key in config.get("site", {}) for key in ("homePage", "notFoundPage")):
        raise ValueError("Legacy Core cannot verify assigned routes without JSON build output")
    output = output_dir(project)
    data = config.get("paths", {}).get("data", "data")
    parts(data)
    pages = []
    for page in sorted(page_ids(project)):
        if not re.fullmatch(SLUG, page):
            raise ValueError("Invalid legacy page ID")
        if "publicPath" in parse_json(read_file(project, f"{data}/pages/{page}/page.json")):
            raise ValueError(f"Legacy Core cannot verify publicPath for {page} without JSON build output")
        filename = page + ".html"
        read_file(project, f"{output}/{filename}")
        pages.append({"pageId": page, "filename": filename})
    return {"output": output, "pages": pages}


def page_file(data, page_id):
    for page in data["pages"]:
        if page["pageId"] == page_id:
            return data["output"] + "/" + page["filename"]
    raise ValueError(f"No verified production file for page {page_id}")


def parse_build(project, raw, status, metadata):
    result = parse_json(raw)
    if (not isinstance(result, dict) or type(result.get("schemaVersion")) is not int
            or result["schemaVersion"] != 1 or result.get("command") != "build"
            or result.get("ok") is not (status == 0) or "data" not in result
            or not isinstance(result.get("diagnostics"), list)):
        raise ValueError("Invalid Shorty build envelope, version or exit status")
    diagnostics = result["diagnostics"]
    for item in diagnostics:
        if (not isinstance(item, dict) or item.get("severity") not in ("error", "warning", "info")
                or not all(isinstance(item.get(k), str) and item[k] for k in ("code", "message"))):
            raise ValueError("Invalid Shorty build diagnostic")
    if status != 0:
        if result["data"] is not None or not any(d["severity"] == "error" for d in diagnostics):
            raise ValueError("Inconsistent Shorty build failure")
        metadata["build"] = result
        raise ValueError("; ".join(d["code"] + ": " + d["message"] for d in diagnostics))
    data = result["data"]
    if (diagnostics or not isinstance(data, dict) or data.get("output") != output_dir(project)
            or not isinstance(data.get("pages"), list) or not data["pages"]):
        raise ValueError("Invalid Shorty build data, output or diagnostics")
    base = data.get("deploymentPath")
    site = settings(project).get("site", {})
    if (not isinstance(base, str) or not base.startswith("/") or not base.endswith("/")
            or base.startswith("//") or any(c in base for c in "?#\\")
            or ".." in base.split("/")):
        raise ValueError("Invalid deploymentPath")
    ids, files, routes = set(), set(), set()
    for page in data["pages"]:
        if not isinstance(page, dict) or not {"pageId", "filename", "urlPath", "assetBase", "components"} <= page.keys():
            raise ValueError("Incomplete production page")
        pid, filename, url = page["pageId"], page["filename"], page["urlPath"]
        components = page["components"]
        if (not isinstance(pid, str) or not re.fullmatch(SLUG, pid) or pid in ids
                or not isinstance(filename, str) or not filename.endswith(".html")
                or filename.casefold() in files or not isinstance(components, list)
                or not all(isinstance(c, str) and re.fullmatch(SLUG, c) for c in components)
                or len(set(components)) != len(components)):
            raise ValueError("Invalid or duplicate production page, file or component")
        if pid == site.get("notFoundPage"):
            if url is not None or page["assetBase"] != base:
                raise ValueError(f"Invalid error page URL or asset base for {pid}")
        elif (not isinstance(url, str) or not url or url.startswith("/") or urlsplit(url).scheme
              or ".." in url.split("/") or url in routes or any(ord(c) < 33 for c in url)
              or any(c in url for c in "?#\\%") or not isinstance(page["assetBase"], str)
              or not re.fullmatch(r"(?:\.\./)*", page["assetBase"])
              or (url == "./") != (pid == site.get("homePage"))):
            raise ValueError(f"Invalid URL or asset base for {pid}")
        read_file(project, data["output"] + "/" + filename)
        ids.add(pid)
        files.add(filename.casefold())
        routes.add(url)
    if ids != page_ids(project):
        raise ValueError("Build page inventory differs from project pages")
    metadata["build"] = result
    return data
