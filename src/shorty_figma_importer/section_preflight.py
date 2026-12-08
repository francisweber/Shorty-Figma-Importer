"""Read-only area orchestration of existing validators, never a permissive import path."""
from pathlib import Path
import re

from . import __version__
from .config import load_project, validate_composition_model
from .materialize import materialize
from .normalize import load_snapshot
from .output_contract import (checked, digest, json_bytes, parse_json, read_file,
                              validate_evidence, validate_manifest)
from .project_import import render_composition, write_new
from .responsive_preflight import outcome

ERRORS = (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, OSError, StopIteration)
CATEGORIES = {'configuration', 'importer-limit', 'source', 'assets', 'interaction', 'validation'}


class Review:
    def __init__(self, root):
        self.root = root
        self.inputs, self.findings, self.areas, self.rendered = {}, {}, [], {}

    def read(self, path):
        content = read_file(self.root, path)
        sha = digest(content)
        if path in self.inputs and self.inputs[path] != sha:
            raise ValueError('Input changed during preflight: ' + path)
        self.inputs[path] = sha
        return content

    def add(self, code, area, layer, category, severity, cause, action, *, subjects=(), figma=(), decision=None):
        if category not in CATEGORIES:
            raise ValueError('Unknown diagnostic category')
        identity = digest(json_bytes([code, area, layer, cause]))[:20]
        item = self.findings.setdefault(identity, {
            'id':identity, 'code':code, 'area':area, 'layer':layer, 'category':category,
            'severity':severity, 'cause':cause, 'nextStep':action, 'requiredDecision':decision,
            'subjects':[], 'figma':[]})
        rank = {'error':0, 'warning':1, 'info':2}
        if rank[severity] < rank[item['severity']]:
            item['severity'] = severity
        if decision is not None:
            item['requiredDecision'] = decision
        for key, values in [('subjects', subjects), ('figma', figma)]:
            for value in values:
                if value not in item[key]:
                    item[key].append(value)
        return identity

    def refs(self, entry):
        return [{'fileKey':self.config.data['figma']['fileKey'], 'nodeId':entry['nodeId']}]

    def issue(self, area, layer, exc, code=None, category='validation', subjects=()):
        message = str(exc)
        if message.startswith('Unsupported') or message == 'Repeated section structures or resolved styles differ':
            category, code = 'importer-limit', layer + '.unsupported'
        elif message in {'Invalid repeat contract', 'Missing or ambiguous repeated section items', 'Repeated section items must be contiguous in source order', 'Missing repeat role', 'Duplicate section data binding'}:
            code = 'repeat.invalid'
        return self.add(code or layer + '.rejected', area['id'], layer, category, 'warning' if area.get('probe') else 'error',
                        str(exc) or type(exc).__name__, 'Die genannte Quelle oder Vertragsverletzung prüfen; nicht automatisch reparieren.',
                        subjects=subjects, figma=area['figma'])

    def plan(self):
        self.global_layer = 'configuration'
        project = parse_json(self.read('shorty.figma.json'))
        shorty = parse_json(self.read('shorty.config.json'))
        if not isinstance(project, dict) or not isinstance(shorty, dict):
            raise ValueError('Project configurations must be JSON objects')
        for key in ('importer','contracts','mapping','figma','compositions'):
            if not isinstance(project.get(key), dict):
                raise ValueError('Invalid project configuration object: ' + key)
        # The inspection loader retains global/version/path checks; model reads are deferred.
        self.config = load_project(self.root, inspection=True)
        path = self.config.data['sectionPreflight']
        spec = parse_json(self.read(path))
        if (set(spec) != {'format', 'version', 'sources', 'page', 'areas'} or
                spec['format'] != 'shorty-section-preflight' or type(spec['version']) is not int or spec['version'] != 1):
            raise ValueError('Unsupported section preflight plan')
        if spec['page'] not in self.config.data['compositions'] or not isinstance(spec['areas'], list) or not spec['areas']:
            raise ValueError('Preflight needs an explicitly configured page and areas')
        seen = set()
        for area in spec['areas']:
            if (not isinstance(area, dict) or not {'id','composition','requiredBindings'} <= set(area)
                    or set(area) - {'id','composition','requiredBindings','sourceNodes','probes','expectedComponents','compilerProbes'}
                    or not isinstance(area['id'], str) or not re.fullmatch(r'[a-z][a-z0-9-]*', area['id']) or area['id'] in seen):
                raise ValueError('Invalid or duplicate explicit preflight area')
            seen.add(area['id'])
            for key in ('requiredBindings','probes','expectedComponents','sourceNodes'):
                if key in area and (not isinstance(area[key], list) or any(not isinstance(v,str) or not v for v in area[key])
                                    or len(set(area[key])) != len(area[key])):
                    raise ValueError('Invalid explicit area list: ' + key)
            if not isinstance(area.get('compilerProbes', []), list) or any(
                    not isinstance(probe, dict) or set(probe) != {'composition','contract'}
                    or any(not isinstance(v, str) or not v for v in probe.values()) for probe in area.get('compilerProbes', [])):
                raise ValueError('Invalid explicit compiler probe')
            if not isinstance(area['composition'], str):
                raise ValueError('Invalid area composition reference')
        self.global_layer = 'capture'
        proofs = validate_evidence(spec['sources'])
        if not proofs or any(e['kind'] != 'snapshot' for e in proofs.values()):
            raise ValueError('Preflight requires shared pinned snapshot evidence')
        self.sources = {}
        for key, proof in proofs.items():
            raw = self.read(proof['path']); checked(raw, proof)
            captured = parse_json(raw)
            if not isinstance(captured, dict) or not isinstance(captured.get('source'), dict):
                raise ValueError('Captured source must have an object identity: ' + proof['path'])
            source = load_snapshot(self.root/proof['path'], payload=raw)
            if (source.source.get('fileKey') != proof['figma']['fileKey'] or
                    source.source.get('pageId') != proof['figma']['pageId'] or
                    proof['figma']['fileKey'] != self.config.data['figma']['fileKey']):
                raise ValueError('Shared capture identity differs from configured Figma file')
            self.sources[key] = source
            if proof['figma']['revision']['status'] != 'verified':
                self.add('source.revision-unverified', '$global', 'capture', 'source', 'warning',
                         'Keine verifizierte Figma-Revision für den lokalen Snapshot.',
                         'Lokale Hashidentität beibehalten; keine serverseitige Revisionsgarantie behaupten.',
                         subjects=[proof['path']], figma=[proof['figma']])
        self.spec = spec
        return spec

    def inspect(self, spec, *, probe=False):
        area = {'id':spec['id'], 'composition':spec['composition'], 'figma':[], 'checks':{}, 'probe':probe}
        checks = area['checks']
        try:
            entry = self.config.data['compositions'][spec['composition']]
            area['figma'] = self.refs(entry)
            for node_id in spec.get('sourceNodes', [entry['nodeId']]):
                if not any(node_id in s.nodes for s in self.sources.values()):
                    raise ValueError('Declared area node is missing from shared captures: ' + node_id)
            model = parse_json(self.read(entry['model']))
            if not isinstance(model, dict) or not isinstance(model.get('root'), dict) or not isinstance(model.get('instances'), dict):
                raise ValueError('Invalid Composition object structure: ' + entry['model'])
            validate_composition_model(self.root, self.config.data, entry)
            checks['composition'] = outcome('passed')
        except ERRORS as exc:
            self.issue(area, 'composition', exc, category='configuration')
            checks['composition'] = outcome('failed')
            checks['renderer'] = outcome('not-checked', 'Composition prerequisite failed')
            return self.finish(area)
        # Check all independent evidence and assets; do not stop at the first resource.
        bad_inputs = []
        try:
            proofs = validate_evidence(model['evidence'])
            for proof in proofs.values():
                try:
                    checked(self.read(proof['path']), proof)
                    if proof['kind'] == 'snapshot':
                        if proof['id'] in self.sources and self.sources[proof['id']].sha256 != proof['sha256']:
                            raise ValueError('Area snapshot differs from shared pinned capture')
                        if proof['id'] not in self.sources:
                            self.add('source.supplementary-not-normalized', area['id'], 'evidence', 'source', 'warning',
                                     'Ergänzender Snapshot ist hashgeprüft, aber nicht als gemeinsamer normalisierter Hauptcapture deklariert.',
                                     'Bestehende Renderer-/W-Prüfung beibehalten; keine vollständige Metadatenprüfung dieses Belegs behaupten.',
                                     subjects=[proof['path']], figma=[proof['figma']])
                except ERRORS as exc:
                    bad_inputs.append(self.issue(area, 'evidence', exc, category='source', subjects=[proof['path']]))
        except ERRORS as exc:
            bad_inputs.append(self.issue(area, 'evidence', exc))
        checks['evidence'] = outcome('failed' if bad_inputs else 'passed')
        asset_errors = []
        for resource in model.get('resources', []):
            try:
                checked(self.read(resource['source']), resource)
            except ERRORS as exc:
                asset_errors.append(self.issue(area, 'assets', exc, 'asset.invalid', 'assets', [resource.get('path','?')]))
        resource_paths = {r['path'] for r in model.get('resources', [])}
        for key, instance in model.get('instances', {}).items():
            for reference in instance.get('assets', []):
                if reference not in resource_paths:
                    asset_errors.append(self.add('asset.reference-missing', area['id'], 'assets', 'assets', 'error',
                        'Deklarierte Instanz-Assetreferenz besitzt keine Modellressource.',
                        'Bestätigte Assetzuordnung und Ressourcenabhängigkeit wiederherstellen.',
                        subjects=[{'instance':key,'asset':reference}], figma=area['figma']))
        checks['assets'] = outcome('failed' if asset_errors else 'passed')
        # Read declared interactions even when a later compiler stage is blocked.
        frontend = None
        if 'frontend' in entry:
            try:
                frontend = parse_json(self.read(entry['frontend']))
                from .frontend_contract import contract_check
                contract_check(frontend)
                for item in frontend.get('interactions', []):
                    if item['status'] != 'confirmed':
                        self.add('interaction.unconfirmed', area['id'], 'frontend', 'interaction', 'warning',
                                 'Nicht bestätigtes Verhalten; nur statische Vorschau belegt.',
                                 'Für funktionale Ausgabe bestätigte Ziele und Verhalten ergänzen; keine Ziele erfinden.',
                                 subjects=[{'id':item['id'], 'status':item['status'], 'reason':item['reason']}], figma=area['figma'],
                                 decision='Verhalten oder bewusste statische Darstellung bestätigen.' if item['status']=='unknown' else None)
                checks['interactions'] = outcome('passed')
            except ERRORS as exc:
                self.issue(area, 'frontend', exc); checks['interactions'] = outcome('failed')
        else:
            checks['interactions'] = outcome('not-checked', 'No explicit interaction contract; absence of interactions is not established')
        binding_errors = []
        if 'materialization' in entry:
            try:
                binding_path = entry['materialization']; contract = parse_json(self.read(binding_path))
                bindings = contract['bindings']
                available = [b['id'] for b in bindings]
                missing = set(spec['requiredBindings']) - set(available)
                for bid in sorted(missing):
                    binding_errors.append(self.add('binding.missing', area['id'], 'materialization', 'configuration', 'error',
                        'Erforderliche bestätigte Bindungen fehlen im deklarierten Mapping.',
                        'Vorhandene bestätigte Zuordnung wiederherstellen oder die Anforderung ausdrücklich prüfen.', subjects=[bid], figma=area['figma']))
                for binding in bindings:
                    if binding.get('confirmed') is False:
                        required = binding['id'] in spec['requiredBindings']
                        finding = self.add('binding.unconfirmed', area['id'], 'materialization', 'configuration', 'error' if required else 'warning',
                            'Eine deklarierte Bindung ist nicht bestätigt.', 'Die Zuordnung prüfen und ausdrücklich bestätigen oder offen lassen.',
                            subjects=[binding['id']], figma=area['figma'], decision='Zuordnung bestätigen oder den Bereich ausdrücklich ausschließen.')
                        if required: binding_errors.append(finding)
                combined = None
                if not binding_errors:
                    try:
                        model, materialized = materialize(model, self.root, binding_path)
                        area['materialization'] = {'applied':len(materialized['applied']), 'preserved':materialized['preserved'],
                                                   'unconfirmed':materialized['unconfirmed']}
                    except ERRORS as exc:
                        combined = exc
                if binding_errors or combined is not None:
                    # Missing/unconfirmed bindings must not hide other independent binding errors.
                    isolated_errors = []
                    for binding in bindings:
                        if binding.get('confirmed') is not True: continue
                        try:
                            materialize(model, self.root, binding_path, binding_ids=[binding['id']])
                        except ERRORS as exc:
                            category = 'assets' if binding.get('kind')=='media' else 'validation'
                            isolated_errors.append(self.issue(area, 'materialization', exc, 'binding.invalid', category, [binding['id']]))
                    binding_errors.extend(isolated_errors)
                    if combined is not None and not isolated_errors:
                        binding_errors.append(self.issue(area, 'materialization', combined))
            except ERRORS as exc:
                binding_errors.append(self.issue(area, 'materialization', exc))
            checks['bindings'] = outcome('failed' if binding_errors else 'passed')
        else:
            if spec['requiredBindings']:
                binding_errors.append(self.add('binding.mapping-missing', area['id'], 'materialization', 'configuration', 'error',
                    'Erforderliche Bindungen haben keinen ausführbaren Materialisierungspfad.',
                    'Das bestätigte Mapping als optionale Materialisierung konfigurieren.', subjects=spec['requiredBindings'], figma=area['figma']))
            checks['bindings'] = outcome('failed' if binding_errors else 'not-checked', 'No executable binding contract' if not binding_errors else None)
            if not binding_errors:
                self.add('binding.not-checked', area['id'], 'materialization', 'configuration', 'warning',
                         'Kein ausführbares Bindungsmapping: vorhandene Werte sind nicht als frisch aus Quellen materialisiert geprüft.',
                         'Bestätigte Bindungen explizit hinterlegen, sofern ein frischer Import nachgewiesen werden soll.', figma=area['figma'])
        # Layout resolution is independent of data-field materialization, but not source evidence.
        if not bad_inputs:
            try:
                if frontend is not None:
                    from .frontend_contract import apply_contract
                    model = apply_contract(model, self.root, entry['frontend'])
                from .section_components import contracts
                declared = contracts(model)
                found = {c['component'] for c in declared.values()}
                for name in spec.get('expectedComponents', []):
                    if name not in found and not any(i['component']==name for i in model['instances'].values()):
                        self.add('component.contract-missing', area['id'], 'section-contract', 'configuration', 'warning',
                                 'Ein ausdrücklich erwarteter wiederverwendbarer Komponentenvertrag ist nicht vorhanden.',
                                 'Gemeinsamen Vertrag anhand der tatsächlichen Varianten prüfen; atomare Ausgabe bleibt eine Teilvorschau.',
                                 subjects=[name], figma=area['figma'], decision=None)
                checks['layoutAndContracts'] = outcome('passed')
            except ERRORS as exc:
                self.issue(area, 'layout', exc); checks['layoutAndContracts'] = outcome('failed')
        else:
            checks['layoutAndContracts'] = outcome('not-checked', 'Unverified evidence', blockedBy=bad_inputs)
        blockers = [k for k,v in checks.items() if v['status']=='failed']
        if blockers:
            checks['renderer'] = outcome('not-checked', 'Prerequisite failures; no derivative renderer errors emitted', blockedBy=blockers)
        else:
            try:
                # This is the regular import path, including preflight rule checks and W validation.
                resolved, (manifest, payload, report) = render_composition(self.config, spec['composition'], self.root)
                validate_manifest(manifest)
                for proof in resolved['evidence']:
                    checked(self.read(proof['path']), proof)
                self.rendered[spec['composition']] = (resolved, payload)
                area['generatedFileCount'] = len(payload)
                checks['renderer'] = outcome('passed')
                unresolved = report.get('responsiveViews', {}).get('unresolved', [])
                if unresolved:
                    self.add('responsive.correspondence-unresolved', area['id'], 'composition', 'source', 'warning',
                             str(len(unresolved)) + ' responsive reference facts remain unresolved; base content/layout may be retained.',
                             'Review the pinned multi-view mapping and reference differences; no design approval is implied.',
                             subjects=unresolved, figma=area['figma'])
                for loss in report.get('visualLosses',[]):
                    self.add('visual.property-unsupported',area['id'],'composition','importer-limit','warning',
                             loss['property']+': '+loss['reason'],'Visual loss remains unapproved; source content was retained.',
                             subjects=[loss],figma=[{'fileKey':self.config.data['figma']['fileKey'],'nodeId':loss['nodeId']}])
                for item in report['unsupported']:
                    if item['status']=='visual-loss':continue
                    self.add('coverage.unsupported', area['id'], 'composition', 'importer-limit', 'warning',
                             item['reason'], 'Den ausdrücklich ausgeschlossenen Umfang separat prüfen; technischen Erfolg nicht als Designabnahme ausgeben.',
                             subjects=[{'node':item['node'], 'status':item['status']}], figma=area['figma'])
            except ERRORS as exc:
                self.issue(area, 'compiler', exc, 'compiler.rejected'); checks['renderer'] = outcome('failed')
        return self.finish(area)

    def compiler_probe(self, owner, spec):
        """Evaluate an existing explicit alternative contract, not invent or apply one."""
        area = {'id':owner['id'] + '/compiler-probe/' + spec['composition'], 'figma':owner['figma'], 'probe':True}
        if spec['composition'] not in self.rendered:
            return {'contract':spec['contract'], **outcome('not-checked', 'Successful source composition required')}
        try:
            contract = parse_json(self.read(spec['contract']))
            model, payload = self.rendered[spec['composition']]
            from .section_components import compile_section, index
            compile_section(model, index(model['root'])[contract['root']], contract, payload)
            return {'contract':spec['contract'], **outcome('passed', 'Compiler probe only; no component or layout approval')}
        except ERRORS as exc:
            finding = self.issue(area, 'compiler', exc)
            return {'contract':spec['contract'], 'diagnostic':finding, **outcome('failed')}

    def finish(self, area):
        relevant = [f for f in self.findings.values() if f['area']==area['id']]
        area['status'] = 'failed' if any(c['status']=='failed' for c in area['checks'].values()) or any(f['severity']=='error' for f in relevant) else 'decision-required' if any(f['requiredDecision'] for f in relevant) else 'passed'
        area['warnings'] = sum(f['severity']=='warning' for f in relevant)
        area['build'] = outcome('not-checked', 'Static preflight does not execute Shorty build')
        area['visual'] = outcome('not-checked', 'No browser/visual approval in this diagnostic run')
        return area

    def report(self):
        global_failed = False
        try:
            spec = self.plan()
        except ERRORS as exc:
            self.add('global.invalid-input', '$global', getattr(self,'global_layer','configuration'), 'source' if getattr(self,'global_layer',None)=='capture' else 'configuration',
                     'error', str(exc) or type(exc).__name__, 'Gemeinsame Konfiguration oder Quelldaten korrigieren; keine Bereiche als erfolgreich behandeln.')
            global_failed = True
        if not global_failed:
            for area in spec['areas']:
                result = self.inspect(area)
                self.areas.append(result)
                for composition in area.get('probes', []):
                    result.setdefault('probes', []).append(self.inspect({'id':area['id'] + '/probe/' + composition,
                                                                         'composition':composition,'requiredBindings':[]}, probe=True))
                for probe in area.get('compilerProbes', []):
                    probe_result = self.compiler_probe(result, probe)
                    result.setdefault('compilerProbes', []).append(probe_result)
                    if probe_result['status']=='failed': result['warnings'] += 1
            blocked = [a['id'] for a in self.areas if a['status']=='failed']
            if not blocked:
                page = self.inspect({'id':'$page', 'composition':spec['page'], 'requiredBindings':[]})
            else:
                page = {'id':'$page', 'status':'not-checked', 'reason':'Blocked area prerequisites', 'blockedBy':blocked}
            self.page = page
            # Report only explicit page children outside declared scopes; never invent sections.
            page_entry = self.config.data['compositions'][spec['page']]
            scoped = {n for a in spec['areas'] for n in a.get('sourceNodes', [self.config.data['compositions'].get(a['composition'],{}).get('nodeId')])}
            extra = sorted({n['id'] for source in self.sources.values() for n in source.nodes.values()
                            if n['parent']==page_entry['nodeId'] and n['id'] not in scoped})
            if extra:
                self.add('coverage.unassigned-source-children', '$global', 'capture/mapping', 'configuration', 'warning',
                         'Direkte Capture-Kinder liegen außerhalb der ausdrücklich benannten Bereichswurzeln.',
                         'Knoten prüfen: Dekoration, bewusste Auslassung oder fehlendes Mapping sind noch nicht unterschieden.', subjects=extra)
        for path, sha in list(self.inputs.items()):
            try:
                if digest(read_file(self.root,path)) != sha: raise ValueError('Input changed during preflight: ' + path)
            except ERRORS as exc:
                self.add('global.input-changed', '$global', 'evidence', 'source', 'error', str(exc), 'Mit unveränderten Eingaben erneut prüfen.')
                global_failed=True
        diagnostics = sorted(self.findings.values(), key=lambda f:({'error':0,'warning':1,'info':2}[f['severity']], f['area'], f['code'], f['id']))
        for item in diagnostics:
            for key in ('subjects','figma'): item[key].sort(key=lambda x:json_bytes(x))
        area_errors = [a for a in self.areas if a['status']=='failed']
        page_failed = getattr(self,'page',{}).get('status')=='failed'
        status = 'failed' if global_failed or area_errors or page_failed else 'decision-required' if any(d['requiredDecision'] for d in diagnostics) else 'passed'
        groups = {}
        for f in diagnostics:
            key = digest(json_bytes([f['code'], f['cause']]))[:20]
            group = groups.setdefault(key, {'code':f['code'], 'cause':f['cause'], 'areas':[], 'diagnostics':[]})
            group['areas'].append(f['area']);group['diagnostics'].append(f['id'])
        return {'format':'shorty-section-preflight-report', 'version':1, 'importerVersion':__version__, 'status':status,
                'approval':False, 'technicalImport':outcome(status, 'Static capability check only'),
                'build':outcome('not-checked'), 'visual':outcome('not-checked'),
                'summary':{'examined':len(self.areas),'passed':sum(a['status']=='passed' for a in self.areas),
                           'warnings':sum(bool(a['warnings']) for a in self.areas), 'blocked':len(area_errors), 'globalBlocked':global_failed},
                'areas':self.areas, 'page':getattr(self,'page',outcome('not-checked','Global prerequisites failed')),
                'diagnostics':diagnostics, 'causeGroups':sorted(groups.values(),key=lambda x:(x['code'],x['cause'])),
                'decisions':[{'diagnostic':d['id'],'area':d['area'],'question':d['requiredDecision']} for d in diagnostics if d['requiredDecision']],
                'inputs':[{'path':p,'sha256':sha} for p,sha in sorted(self.inputs.items())]}


def summary(report):
    s = report['summary']
    lines = [f"Bereichs-Preflight: {report['status']}",
             f"Untersucht: {s['examined']}; bestanden: {s['passed']}; mit Warnungen: {s['warnings']}; blockiert: {s['blocked']}; global blockiert: {s['globalBlocked']}.",
             'Technische Analyse; Build und visuelle Qualität wurden hier nicht geprüft. Keine Freigabe.', '']
    lines += [f"- {a['id']}: {a['status']} ({a['warnings']} Warnungen)" for a in report['areas']]
    lines += ['', 'Ursachen:'] + [f"- [{d['severity']}] {d['area']} / {d['code']}: {d['cause']} Nächster Schritt: {d['nextStep']}" for d in report['diagnostics']]
    lines += ['', 'Übergreifende Ursachen:'] + [f"- {g['code']} ({', '.join(sorted(set(g['areas'])))}): {g['cause']}" for g in report['causeGroups'] if len(set(g['areas']))>1]
    lines += ['', 'Offene Entscheidungen:'] + [f"- {d['area']}: {d['question']}" for d in report['decisions']]
    return '\n'.join(lines) + '\n'


def run_section_preflight(root, output):
    root = Path(root).resolve(strict=True)
    output = Path(output)
    parent = output.parent.resolve(strict=True)
    destination = parent/output.name
    if destination.is_relative_to(root) or root.is_relative_to(destination):
        raise ValueError('Diagnostic output must be outside the inspected project tree')
    if output.is_symlink():
        raise ValueError('Diagnostic output cannot be a symlink')
    destination.mkdir(mode=0o700)  # exclusive; never overwrite an earlier report
    review = Review(root)
    report = review.report()
    write_new(destination,'preflight-report.json',json_bytes(report))
    write_new(destination,'preflight-summary.txt',summary(report).encode())
    return destination, report
