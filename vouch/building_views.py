"""Named camera paths in the saved GLB coordinate system (metres, Y up)."""
from contextlib import closing
from math import dist, hypot

from ._stock_common import _keys
from .building_files import _check, _connect, _read, download
from .civil_geometry import label, number, require, sequence
from .project import encode, digest


def _view(data):
    _keys(data,'eye','target')
    def vector(k):
        return [number(x,'Coordinate',-1e7,1e7) for x in sequence(data[k],k,3,3)]
    eye,target = vector('eye'),vector('target')
    require(.001<=dist(eye,target)<=1e7 and hypot(eye[0]-target[0],eye[2]-target[2])>=1e-9,
            'Keep a visible distance and angle from the target')
    return dict(eye=eye,target=target)


def paths(folder,pack,rev,data=None):
    model = download(folder,pack,rev,'state')['model_hash']
    with closing(_connect(folder,pack)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS camera_paths(
            rev INTEGER, name TEXT, body TEXT, checksum TEXT, PRIMARY KEY(rev,name))''')
        db.execute('BEGIN IMMEDIATE' if data is not None else 'BEGIN')
        saved = []
        for name,body,checksum in db.execute(
                'SELECT name,body,checksum FROM camera_paths WHERE rev=? ORDER BY rowid',(rev,)):
            path = _read((body,checksum))
            require(path['model']==model and path['rev']==rev and path['name'].casefold()==name,
                    'Camera path belongs to another model')
            saved.append(path)
        if data is not None:
            _check(db,rev)
            _keys(data,'name','model','seconds','views')
            require(model==data['model'],'Check the camera path model')
            name = label(data['name'],'Path name',80)
            require(len(saved)<50,'Keep up to 50 paths per revision')
            require(all(p['name'].casefold()!=name.casefold() for p in saved),'Use a unique path name')
            path = dict(name=name,model=model,rev=rev,seconds=number(data['seconds'],'Seconds per move',.5,30),
                        views=[_view(v) for v in sequence(data['views'],'Views',1,32)])
            db.execute('INSERT INTO camera_paths VALUES (?,?,?,?)',(rev,name.casefold(),encode(path),digest(path)))
            saved.append(path)
    return dict(model=model,rev=rev,paths=saved)


def surface_mark(folder,pack,rev,part,data):
    """Reconstruct a point on one actual archived mesh triangle, in Z-up model metres."""
    from ._gltf_import import gltf_objects
    from .civil_geometry import count
    _keys(data,'camera','face','weights','point')
    camera = _view(data['camera'])
    face = count(data['face'],'Triangle index',0,2_000_000)
    weights = [number(x,'Triangle weight',-1e-7,1.0000001) for x in sequence(data['weights'],'Weights',3,3)]
    require(abs(sum(weights)-1)<1e-7,'Invalid triangle weights')
    point = [number(x,'Point',-1e7,1e7) for x in sequence(data['point'],'Point',3,3)]
    mesh = download(folder,pack,rev,'model.glb')
    for key,triangles in gltf_objects(mesh,True,2_000_000):
        if key!=part:
            continue
        for i,triangle in enumerate(triangles):
            if i!=face:
                continue
            world = [sum(w*p[j] for w,p in zip(weights,triangle)) for j in range(3)]
            require(dist(world,point)<.00001,'Point does not match the selected surface')
            return dict(camera=camera,face=face,weights=weights,point=world)
        break
    raise ValueError('Select a triangle on the saved product')
