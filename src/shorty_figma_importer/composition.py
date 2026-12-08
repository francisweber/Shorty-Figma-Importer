"""Render explicit composition models. No design-file or component-specific rules."""
from copy import deepcopy
from html import escape
import json
from math import isfinite
from pathlib import Path
import re

from .output_contract import (
    digest, file_kind, parse_json, read_file, verify_payload,
)

SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
CLASS = re.compile(r"[a-z][a-z0-9_-]*")
PROPERTY = re.compile(r"(?:--[a-z][a-z0-9-]*|[a-z][a-z-]*)")
STACK_AXES = {'HORIZONTAL', 'VERTICAL'}
STACK_ALIGNMENTS = {'MIN', 'CENTER'}


def metadata_support(snapshot, node_id, property_name):
    """Describe current explicit-model capabilities; do not project source data."""
    fact = snapshot.metadata(node_id, property_name)
    state, reason = 'not-evaluated', 'No captured value to evaluate'
    if fact['availability'] == 'captured':
        value = fact['value']
        numeric = {'x', 'y', 'width', 'height', 'itemSpacing',
                   'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft'}
        if property_name in numeric and type(value) in (int, float) and isfinite(value):
            state, reason = 'mapping-required', 'Accepted as explicit geometry/stack input; full context still required'
        elif isinstance(value, str) and (property_name == 'layoutMode' and value in STACK_AXES or
              property_name == 'counterAxisAlignItems' and value in STACK_ALIGNMENTS or
              property_name == 'primaryAxisAlignItems' and value == 'MIN' or
              property_name == 'layoutWrap' and value == 'NO_WRAP'):
            state, reason = 'mapping-required', 'Supported stack value, subject to complete stack geometry checks'
        else:
            state, reason = 'unsupported', 'No generic source-property projection in this composition renderer'
    return {**fact, 'processing': {'processor': 'composition-v2', 'status': state, 'reason': reason}}


def content_json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def pixels(value):
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Expected a finite captured length")
    return f"{value:g}px"


def expand(node, sections, active=()):
    if node["kind"] == "reference":
        name = node["section"]
        if name in active or name not in sections:
            raise ValueError(f"Missing or cyclic composition: {name}")
        result = expand(sections[name], sections, (*active, name))
        result["geometry"] = node["geometry"]
        return result
    result = deepcopy(node)
    result["children"] = [expand(child, sections, active) for child in node.get("children", [])]
    return result


def check_stack(node):
    box = node["layout"]
    if box["axis"] not in STACK_AXES or box["align"] not in STACK_ALIGNMENTS:
        raise ValueError(f"Unsupported stack alignment: {node['key']}")
    if box.get("wrap", "NO_WRAP") != "NO_WRAP" or box.get("justify", "MIN") != "MIN":
        raise ValueError(f"Unsupported wrap or distribution: {node['key']}")
    horizontal = box["axis"] == "HORIZONTAL"
    parallel, across, pos, cross = ("width", "height", "x", "y") if horizontal else ("height", "width", "y", "x")
    top, right, bottom, left = box["padding"]
    start, end, cross_start, cross_end = (left, right, top, bottom) if horizontal else (top, bottom, left, right)
    available = node["geometry"][across] - cross_start - cross_end
    offset = start
    children = node.get("children", [])
    for index, child in enumerate(children):
        shape = child["geometry"]
        expected = cross_start + ((available - shape[across]) / 2 if box["align"] == "CENTER" else 0)
        if (abs(shape[pos] - offset) > 1/64 or abs(shape[cross] - expected) > 1/64
                or shape[across] > available + 1/64):
            raise ValueError(f"Captured child geometry differs from stack: {child['key']}")
        offset += shape[parallel] + (box["gap"] if index < len(children) - 1 else 0)
    if abs(offset + end - node["geometry"][parallel]) > 1/64:
        raise ValueError(f"Captured stack does not fill its main axis: {node['key']}")


def attributes(values, semantic=False):
    result = []
    for name, value in values.items():
        if name != "class" and not re.fullmatch(r"data-[a-z][a-z0-9-]*", name) and not (semantic and name in {"title", "id", "aria-label", "aria-labelledby", "aria-describedby", "aria-hidden"}):
            raise ValueError(f"Unsupported markup attribute: {name}")
        if name == "class" and any(not CLASS.fullmatch(part) for part in value.split()):
            raise ValueError("Invalid class name")
        result.append(f' {name}="{escape(value, quote=True)}"')
    return "".join(result)


def reference_layout(node, modern=True):
    """Existing source/model declarations, before any optional projection."""
    values, rules = {}, []
    selector = node["selector"]
    if node.get("attrs", {}).get("data-frontend-container"):
        selector += "[data-frontend-container]"
    declarations = dict(node.get("style", {}))
    if "layout" in node:
        check_stack(node)
        box = node["layout"]
        prefix = box["prefix"]
        if not re.fullmatch(r"--[a-z][a-z0-9-]*", prefix):
            raise ValueError("Invalid layout value namespace")
        size = node["geometry"]
        measures = {"width": size["width"], "gap": box["gap"],
                    **dict(zip(("padding-top", "padding-right", "padding-bottom", "padding-left"), box["padding"]))}
        if box.get("reserveHeight"):
            measures["height"] = size["height"] - sum(child["geometry"]["height"] for child in node["children"]
                                                      if child["kind"] == "excluded")
        for name, number in measures.items():
            name = prefix + "-" + name
            value = pixels(number)
            if name in values and values[name] != value:
                raise ValueError(f"Conflicting shared layout value: {name}")
            values[name] = value
        declarations.update({
            "box-sizing": "border-box", "display": "flex", "flex": "none",
            "flex-direction": "row" if box["axis"] == "HORIZONTAL" else "column",
            "align-items": "center" if box["align"] == "CENTER" else "flex-start",
            "width": f"var({prefix}-width)",
            "padding": " ".join(f"var({prefix}-padding-{side})" for side in ("top", "right", "bottom", "left")),
        })
        if box["gap"] < 0:
            axis = "inline" if box["axis"] == "HORIZONTAL" else "block"
            rules.append((selector + (" > * + *" if modern else " > div + div"), {f"margin-{axis}-start": f"var({prefix}-gap)"}))
        else:
            declarations["gap"] = f"var({prefix}-gap)"
        if box.get("reserveHeight"):
            declarations["min-height"] = f"var({prefix}-height)"
        if box.get("centered"):
            declarations["margin-inline"] = "auto"
        if box.get("clip"):
            declarations["overflow"] = "hidden"
    return declarations, values, rules


def render(model, project):
    if model["format"] != "shorty-composition" or model["version"] not in (1, 2):
        raise ValueError("Unsupported composition model version")
    modern = model["version"] == 2
    if modern != ("frontend" in model):
        raise ValueError("Composition v2 requires an explicit frontend contract")
    if modern:
        from .frontend_contract import contract_check
        contract_check(model["frontend"])
        from .frontend_contract import confirmed_target
        for item in model["frontend"]["interactions"]:
            if item["status"] == "confirmed": confirmed_target(project, item)
    fluid=modern and 'fluidLayout' in model['frontend']
    if modern and (fluid or any(k in model['frontend'].get('containerProjection', {}) for k in ('layoutResolution','layoutScopes'))):
        from .layout_resolution import verify_resolution
        verify_resolution(model)
    page = model["page"]
    if not SLUG.fullmatch(page["id"]) or not re.fullmatch(r"layouts/[a-z0-9-]+\.tpl", page["layout"]):
        raise ValueError("Invalid page or layout identity")
    if model["responsive"] != {"status": "unavailable"}:
        raise ValueError("Only explicitly scoped fixed-view compositions are supported")
    root = expand(model["root"], model.get("sections", {}))
    evidence = model["evidence"]
    snapshot_ids = {}
    for entry in evidence:
        if entry["kind"] != "snapshot":
            continue
        raw = parse_json(read_file(project, entry["path"]))
        identifiers = {node["id"] for node in raw.get("nodes", raw.get("text", []))}
        identifiers.update(fact["nodeId"] for fact in raw.get("layout", []))
        root_id = raw.get("source", {}).get("nodeId", raw.get("heroId", raw.get("id")))
        if root_id:
            identifiers.add(root_id)
        snapshot_ids[entry["id"]] = identifiers
    files, records, instances, nodes, values, rules, unsupported = {}, {}, set(), set(), {}, [], []

    def add(path, content, state, origins, requires=()):
        record = {
            "path": path, "sha256": digest(content), "kind": file_kind(path), "state": state,
            "origins": origins, "mappings": model["mappings"], "evidence": [],
            "requires": sorted(set(requires)),
        }
        if path in records and records[path] != record:
            raise ValueError(f"Output collision: {path}")
        records[path] = record
        if state == "generated":
            files[path] = content
        return path

    for resource in model["resources"]:
        content = read_file(project, resource["source"])
        if digest(content) != resource["sha256"]:
            raise ValueError(f"Resource checksum mismatch: {resource['source']}")
        if fluid:
            from .fluid_layout import export_styles
            content=export_styles(model,resource,content)
        dependencies = list(resource.get("requires", []))
        if resource["path"].startswith("components/") and resource["path"].endswith(".scss"):
            dependencies.append(model["styles"]["values"])
        add(resource["path"], content, resource["state"], resource["origins"], dependencies)

    from .section_components import contracts, compile_section
    section_contracts = contracts(model)
    if section_contracts and not fluid:
        raise ValueError("Section components require resolved Fluid layout")
    compiling_sections, compiled_sections = set(), []

    def scalar(property_name, value):
        if not PROPERTY.fullmatch(property_name) or any(char in str(value) for char in ";{}\n\r"):
            raise ValueError("Unsafe CSS property or value")
        return f"{property_name}: {value}"

    def visit(node, depth):
        key, kind = node["key"], node["kind"]
        if key in section_contracts and key not in compiling_sections:
            contract = section_contracts[key]
            if contract['instance'] in model['instances']:
                raise ValueError('Section instance collides with an existing instance')
            compiling_sections.add(key)
            rule_start = len(rules)
            visit(node, 0)  # Preserve all original provenance/content/layout checks.
            del rules[rule_start:]
            exported = compile_section(model, node, contract, files)
            for old in exported['consumed']:
                path = f"data/pages/{page['id']}/components/{old}.json"
                del records[path]; del files[path]
            base = 'components/' + contract['component'] + '/' + contract['component']
            metadata_path = add(base + '.json', content_json(exported['metadata']), 'generated', node['origins'], exported['metadataDependencies'])
            css_path = add(base + '.scss', exported['stylesheet'], 'generated', node['origins'], exported['styleDependencies'])
            template_path = add(base + '.tpl', exported['template'], 'generated', node['origins'],
                                [metadata_path, css_path, *exported['assets'], *exported['templateDependencies']])
            add(f"data/pages/{page['id']}/components/{contract['instance']}.json",
                content_json(exported['data']), 'generated', node['origins'], [template_path, *exported['assets']])
            compiled_sections.append({'component':contract['component'], 'instance':contract['instance'],
                                      'root':key, 'consumedInstances':sorted(exported['consumed'])})
            return ["    " * depth + "{{ component('" + contract['component'] + "', '" + contract['instance'] + "') }}"]
        if not CLASS.fullmatch(key) or key in nodes:
            raise ValueError(f"Invalid or duplicate model node: {key}")
        nodes.add(key)
        unsupported.extend({"node": key, "status": "unsupported", "reason": reason}
                           for reason in node.get("unsupported", []))
        if not node["origins"] or any(
            origin["snapshot"] not in snapshot_ids or not origin["nodes"]
            or set(origin["nodes"]) - snapshot_ids[origin["snapshot"]]
            for origin in node["origins"]
        ):
            raise ValueError("Missing or unverified node provenance")
        for field in ("x", "y", "width", "height"):
            pixels(node["geometry"][field])
        if kind == "excluded":
            unsupported.append({"node": key, "status": node.get("coverageStatus", "excluded"), "reason": node["reason"]})
            return []
        indent = "    " * depth
        if kind == "component":
            component, instance = node["component"], node["instance"]
            if not SLUG.fullmatch(component) or not SLUG.fullmatch(instance) or instance in instances:
                raise ValueError("Invalid or duplicate component instance")
            instances.add(instance)
            mapping = model["instances"][instance]
            if mapping["component"] != component:
                raise ValueError("Component mapping differs from model")
            template = f"components/{component}/{component}.tpl"
            if template not in records:
                raise ValueError(f"Mapped component is absent: {component}")
            path = f"data/pages/{page['id']}/components/{instance}.json"
            references = set()
            def assets(value):
                if isinstance(value, dict):
                    for item in value.values(): assets(item)
                elif isinstance(value, list):
                    for item in value: assets(item)
                elif isinstance(value, str) and value.startswith("assets/"):
                    references.add(value)
            assets(mapping["data"])
            if references != set(mapping["assets"]):
                raise ValueError(f"Unmapped asset reference: {instance}")
            add(path, content_json(mapping["data"]), "generated", node["origins"], [template, *references])
            return [f"{indent}{{{{ component('{component}', '{instance}') }}}}"]
        if kind == "message":
            unsupported.append({"node": key, "status": "unsupported", "reason": node["reason"]})
            markup = escape(node["message"], quote=False)
            if node.get('diagnostic') not in (None,'compact'):raise ValueError('Unsupported diagnostic presentation')
            tag='small' if node.get('diagnostic')=='compact' else 'p'
            return [f'{indent}<{tag}{attributes(node["attrs"], semantic=True)}>{markup}</{tag}>']
        if kind not in ("container", "stack", "section"):
            raise ValueError(f"Unsupported composition primitive: {kind}")
        attrs = node["attrs"]
        selector = node["selector"]
        if any(char in selector for char in "{};\n") or not selector:
            raise ValueError("Unsafe layout selector")
        if node.get("attrs", {}).get("data-frontend-container"):
            selector += "[data-frontend-container]"
        if fluid:
            declarations = dict(node['resolvedLayout']['effective'])
        else:
            declarations, layout_values, extra_rules = reference_layout(node, modern)
            for name, value in layout_values.items():
                if name in values and values[name] != value:
                    raise ValueError(f"Conflicting shared layout value: {name}")
                values[name] = value
            rules.extend(extra_rules)
            if 'resolvedLayout' in node:
                if not modern or not any(k in model['frontend'].get('containerProjection', {}) for k in ('layoutResolution','layoutScopes')):
                    raise ValueError('Resolved layout requires explicit opt-in')
                declarations = dict(node['resolvedLayout']['effective'])
                boundary = node['resolvedLayout']['componentBoundary']
                if boundary: rules.append((selector + ' > *', boundary))
            elif any(key in node for key in ("containerProjection", "containerConstraint", "containerShrink", "containerAspect", "sourceSizing", "sizingTree")):
                if not modern or "containerProjection" not in model["frontend"]:
                    raise ValueError("Container projection requires an explicit frontend contract")
                from .container_projection import declarations as project_container
                declarations.update(project_container(node))
                if node.get("containerConstraint") and any(c["kind"] == "component" for c in node["children"]):
                    rules.append((selector + " > *", {"max-width":"100%", "min-width":"0"}))
        if declarations:
            rules.append((selector, declarations))
        tag = node.get("tag", "div") if modern else "div"
        if modern:
            from .frontend_contract import TAGS
            if tag not in TAGS: raise ValueError("Unsupported semantic tag")
        result = [f"{indent}<{tag}{attributes(attrs, modern)}>"]
        label=model.get('layoutLabels',{}).get(key)
        if label:result.insert(0,indent+'{# '+str(label).replace('#}', '# }').replace('\n',' ')+' #}')
        for child in node["children"]:
            result.extend(visit(child, depth + 1))
        result.append(f"{indent}</{tag}>")
        return result

    lines = visit(root, page.get("indent", 1))
    if instances != model["instances"].keys():
        raise ValueError("Unused or missing instance mapping")
    visual_losses=[]
    if model.get('visualLosses'):
        from .visual_properties import verify_losses
        visual_losses=verify_losses(model,project)
        unsupported.extend({'node':item['nodeId'],'status':'visual-loss','reason':item['property']+': '+item['reason']} for item in visual_losses)
    if any(item["status"] != "project-excluded" for item in unsupported) and page["coverage"] != "partial-preview":
        raise ValueError("Unsupported structures require explicit partial-preview coverage")
    extra_values = model.get("values", {})
    for key, value in extra_values.items():
        if key in values and values[key] != value:
            raise ValueError(f"Layout and component values disagree: {key}")
        values[key] = value
    origins = root["origins"]
    values_bytes = (":root {\n" + "".join(f"    {scalar(key, value)};\n" for key, value in values.items()) + "}\n").encode()
    css = []
    responsive_states=None
    if 'responsiveViews'in model.get('frontend',{}):
        from .multi_view import resolve_views
        responsive_states=resolve_views(model)
        rules=list(responsive_states[0]['rules'].items())
    if fluid:
        # Exact layout-key selectors do not overlap. Share identical primitive
        # declarations instead of emitting one box rule per component instance.
        grouped = {}
        for selector,declarations in rules:
            grouped.setdefault(tuple(declarations.items()), []).append(selector)
        rules = [(", ".join(selectors),dict(declarations)) for declarations,selectors in grouped.items()]
    for selector, declarations in [*model.get("rules", []), *rules]:
        labels=list(dict.fromkeys(model.get('layoutLabels',{}).get(k) for k in re.findall(r'data-layout-key="([^"]+)"',selector)))
        labels=[str(label).replace('*/','* /').replace('\n',' ') for label in labels if label]
        if labels:css.append('/* '+' / '.join(labels)+' */')
        css.extend([selector + " {", *(f"    {scalar(key, value)};" for key, value in declarations.items()), "}", ""])
    if responsive_states:
        for state in responsive_states[1:]:
            css.append('@media (min-width: '+str(state['minWidth'])+'px) {')
            for selector,declarations in state['rules'].items():
                css.extend(['    '+selector+' {',*('        '+scalar(k,v)+';' for k,v in declarations.items()),'    }'])
            css.append('}')
    reflow = model.get('frontend',{}).get('containerProjection',{}).get('reflow',[])
    resolution = model.get('frontend',{}).get('containerProjection',{}).get('layoutResolutionEvidence')
    if resolution is not None: reflow = resolution['conditionalRules']
    if reflow:
        from .layout_decisions import media_css
        css.extend(media_css(reflow))
    styles = model["styles"]
    if styles["values"] == styles["layout"]:
        style_paths = [add(styles["values"], values_bytes + b"\n" + "\n".join(css).encode(), "generated", origins)]
    else:
        style_paths = [add(styles["values"], values_bytes, "generated", origins),
                       add(styles["layout"], "\n".join(css).encode(), "generated", origins)]
    target_data = add(f"data/pages/{page['id']}/page.json", content_json(model["pageData"]), "generated", origins)
    template = [f"{{% extends '{page['layout']}' %}}", "", "{% block content %}", *lines, "{% endblock %}"]
    dependencies = [page["layout"], target_data, *style_paths, *model.get("pageRequires", [])]
    frontend_output = deepcopy(model.get('frontend', {}))
    for section in compiled_sections:
        for semantic in frontend_output.get('semantics', []):
            if semantic['key'] == section['root']:
                semantic['component'] = section['component']
    if modern:
        policy = f"figma/comparison/frontend/{page['id']}.json"
        add(policy, content_json(frontend_output), "generated", origins)
        dependencies.append(policy)
    dependencies += [path for path in files if path.startswith(f"data/pages/{page['id']}/components/")]
    add(f"pages/{page['id']}/{page['id']}.tpl", ("\n".join(template) + "\n").encode(), "generated", origins, dependencies)
    manifest = {
        "format": "figma-to-shorty-output", "version": 1, "producer": {
            "generator": "composition-renderer-v2" if modern else "composition-renderer-v1", "adapter": model["adapter"]},
        "composition": {"modelVersion": model["version"], "modelSha256": digest(content_json(model)), "unsupported": unsupported},
        "legacyManifest": None, "evidence": evidence, "files": [records[key] for key in sorted(records)],
    }
    if visual_losses:manifest['composition']['visualLosses']=visual_losses
    if modern:
        manifest["composition"]["frontend"] = frontend_output
    if 'preflight' in model:
        manifest['composition']['preflight'] = deepcopy(model['preflight'])
    if compiled_sections:
        manifest['composition']['sectionComponents'] = compiled_sections
    verify_payload(manifest, files)
    report = {"unsupported": unsupported, "instanceOrder": list(component_order(root))}
    if visual_losses:report["visualLosses"]=visual_losses
    if responsive_states:report["responsiveViews"]={"states":[{"id":v["id"],"minWidth":v["minWidth"]}for v in responsive_states],"unresolved":model["frontend"]["responsiveViews"]["unresolved"],"designApproval":False}
    if compiled_sections:
        report['sectionComponents'] = compiled_sections
        report['instanceOrder'] = re.findall(r"component\('[^']+', '([^']+)'\)", "\n".join(lines))
    return manifest, files, report


def component_order(node):
    if node["kind"] == "component":
        yield node["instance"]
    for child in node.get("children", []):
        yield from component_order(child)
