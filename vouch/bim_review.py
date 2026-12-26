"""Local IFC reviews. Keep the authored models, coordination copy and decisions distinct."""
import base64
from hashlib import sha256
import json
from math import cos, isfinite, radians, sin

from ._step_reader import parse_step
from .exchange import (compare_models, coordination_files, exchange_files, federate,
                       import_ifc, import_ifc2x3, read_bcf, review_bcf)
from .intake import Review
from .project import encode


def _read(encoded, label):
    if not isinstance(encoded, str) or len(encoded) > 13_333_336:
        raise Review(f'Select an IFC up to 10 MB for {label}')
    data = base64.b64decode(encoded, validate=True)
    if not 0 < len(data) <= 10_000_000:
        raise Review('Select a nonempty IFC up to 10 MB')
    schema = parse_step(data).schema
    model = (import_ifc2x3 if schema == 'IFC2X3' else import_ifc)(data)
    _bounded(model)
    return model, data, dict(schema=schema, sha256=sha256(data).hexdigest(),
                             project=model['project_id'], metres=model['source_length_to_m'])


def _bounded(model):
    if not 1 <= len(model['elements']) <= 4000:
        raise Review('Select a model with 1 to 4,000 supported products')
    if model.get('terrains') or model.get('alignments') or model.get('axis_members'):
        raise Review('Split out terrain, alignments and axis-only members before solid coordination')


def _transform(values, evidence):
    if (not isinstance(values, list) or len(values) != 4 or
            any(type(x) not in (int, float) or not isfinite(x) for x in values) or
            abs(values[3]) > 360 or any(abs(x) > 1e7 for x in values[:3])):
        raise Review('Specify X, Y, Z offsets in metres and rotation about Z in degrees (±360)')
    if not isinstance(evidence, str) or not evidence.strip() or not evidence.isprintable() or len(evidence) > 200:
        raise Review('Identify the source that confirms the alignment')
    angle = radians(values[3])
    c, s = cos(angle), sin(angle)
    return dict(origin=values[:3], axes=[[c,s,0],[-s,c,0],[0,0,1]], evidence=evidence)


def _elements(model):
    fields = ('id','type','ifc_guid','ifc_name','ifc_class','material','origin','size','body_volume_m3',
              'storey','property_sets','quantity_sets','ifc_properties','properties','quantities')
    return [{k: e[k] for k in fields if k in e} for e in model['elements']]


def run(state, inputs):
    mode = inputs.get('mode')
    if mode not in ('current', 'inspect', 'combine', 'compare'):
        raise Review('Choose an IFC review mode')
    gap = inputs.get('clearance')
    if type(gap) not in (float, int) or not 0 <= gap <= 10000:
        raise Review('Specify a clearance between 0 and 10,000 mm')
    config = dict(mode=mode, clearance=gap)
    files, extra = {}, {}
    model = state['model']
    if mode != 'current':
        model, files['source.ifc'], config['source'] = _read(inputs.get('file'), 'the incoming model')
    if mode == 'combine':
        local = _transform([0,0,0,0], f"Current model local axes at R{state['rev']}")
        incoming = _transform(inputs.get('placement'), inputs.get('evidence'))
        config['placement'], config['evidence'] = inputs['placement'], incoming['evidence']
        model = federate(dict(local=state['model'], incoming=model), dict(local=local, incoming=incoming))
        files['alignment.json'] = encode(model['federation']).encode()
    elif mode == 'compare':
        before, files['previous.ifc'], config['previous'] = _read(inputs.get('previous'), 'the earlier model')
        if before['ifc_project_guid'] != model['ifc_project_guid']:
            raise Review('The two IFC files have different project identifiers')
        delta = compare_models(before, model)
        files['changes.json'] = encode(delta).encode()
        files['previous.glb'] = exchange_files(before, ['glb'])['model.glb']
        extra.update(changes=delta, previousElements=_elements(before))
    _bounded(model)
    files.update(exchange_files(model, ['glb']))
    # Preserve the original IFC4 bytes and identifiers for stand-alone issue exchange.
    pinned = mode in ('inspect','compare') and config['source']['schema'] != 'IFC2X3'
    checks = dict(clearance_m=gap/1000, cross_source_only=mode=='combine', max_candidates=25000)
    files.update(coordination_files(files['source.ifc'] if pinned else model, **checks))
    report = json.loads(files['coordination.json'])
    if 'issues.bcf' in files:
        read_bcf(files['issues.bcf'])
    summary = dict(elements=_elements(model), report=report, warnings=model.get('warnings', []),
                   scope='Solid review only. Connections may intentionally overlap. Spaces are excluded. '
                         'Confirm geometry and local coordinates before acting on any candidate.', **extra)
    return summary, files, config


REVIEWS = """CREATE TABLE IF NOT EXISTS bcf_reviews(
    study TEXT NOT NULL, parent TEXT NOT NULL, checksum TEXT NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY(study, parent))"""


def topics(project, key, update=None, download=False):
    """Append a reviewed BCF copy only if no other reviewer has moved the head."""
    from .study_runs import retrieve
    original, _ = retrieve(project, key, 'issues.bcf')
    with project._db(write=update is not None) as db:
        if update is not None:
            db.execute(REVIEWS)
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bcf_reviews'").fetchone()
        last = exists and db.execute('SELECT checksum,data FROM bcf_reviews WHERE study=? '
                                     'ORDER BY rowid DESC LIMIT 1', (key,)).fetchone()
        checksum, data = last or (sha256(original).hexdigest(), original)
        if sha256(data).hexdigest() != checksum:
            raise Review('BCF review integrity check failed')
        if update is not None:
            if update.get('checksum') != checksum:
                raise Review('Stale revision. Reopen this review before saving a comment.')
            status, topic = update.get('status'), update.get('topic')
            if status not in ('Open','In progress','Resolved') or not isinstance(topic,str):
                raise Review('Choose an issue and review status')
            change = dict(status=status, comment=update.get('comment'))
            try:
                data = review_bcf(data, {topic:change}, author=update.get('author'), expected_sha256=checksum)
            except ValueError as exc:
                raise Review(str(exc)) from exc
            db.execute('INSERT INTO bcf_reviews VALUES (?,?,?,?)',
                       (key,checksum,sha256(data).hexdigest(),data))
    if download:
        return data
    report = read_bcf(data)
    return dict(checksum=report['source_sha256'], topics=report['topics'])
