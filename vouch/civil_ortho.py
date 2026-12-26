"""Offline registration of an existing orthophoto and a projected terrain.

Raster pixels use zero-based column and row at cell centres. The supplied
six-line world file is an affine map. No fitting or rectification takes place.
"""
from __future__ import annotations

from base64 import b64decode,b64encode
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from math import dist, fsum, hypot, sqrt
from pathlib import Path
from struct import pack,unpack

from .civil_geometry import (CivilError, bounds, cross, label, mapping, named,
                             number, positive, require, sequence, xy)

MAX_IMAGE=16*1024*1024


def read_orthophoto(data):
    """Sanitise one fully opaque raster. Preserve the original byte hash."""
    require(isinstance(data,bytes) and 0<len(data)<=MAX_IMAGE,"Use an orthophoto up to 16 MiB")
    try:
        from PIL import Image
    except ImportError as exc:
        raise CivilError("Install the Python requirements for orthophoto decoding") from exc
    try:
        with Image.open(BytesIO(data),formats=["PNG","JPEG"]) as source:
            w,h=source.size
            require(min(w,h)>=2 and w*h<=4000000 and getattr(source,"n_frames",1)==1,
                    "Use a single orthophoto crop up to four megapixels")
            require(source.getexif().get(274,1)==1,"Resolve image orientation before registration")
            rgba=source.convert("RGBA")
            require(rgba.getchannel("A").getextrema()==(255,255),
                    "Resolve masked or transparent orthophoto pixels")
            rgb=rgba.convert("RGB")
            rgb.info.clear()
            body=BytesIO()
            rgb.save(body,format="PNG")
            normal=body.getvalue()
            return dict(source_sha256=sha256(data).hexdigest(),source_format=source.format,
                        png_sha256=sha256(normal).hexdigest(),png_base64=b64encode(normal).decode(),
                        pixels=[w,h])
    except CivilError:
        raise
    except Exception as exc:
        raise CivilError("Supply a readable upright PNG or JPEG orthophoto") from exc


def read_world(data):
    require(isinstance(data,bytes) and 0<len(data)<=4096,"Invalid world file length")
    try:
        lines=data.decode("utf-8-sig").strip().splitlines()
        return [number(float(v),"world coefficient") for v in sequence(lines,"world rows",6,6)]
    except ValueError as exc:
        raise CivilError("A world file requires six finite numeric lines") from exc


def _local(directory,name,limit):
    name=Path(label(name,"orthophoto filename"))
    require(not name.is_absolute() and len(name.parts)==1 and name.name not in (".",".."),
            "Keep orthophoto files beside the request")
    path=directory/name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size<=limit,
            "Missing or oversized orthophoto input")
    return path.read_bytes()


def load_orthophoto(request,directory,*,partial=False):
    spec=request.get("orthophoto")
    if not isinstance(spec,dict) or "file" not in spec:
        return request
    try:
        spec=dict(spec)
        require("image" not in spec,"Choose one orthophoto source")
        data=_local(directory,spec.pop("file"),MAX_IMAGE)
        spec["image"]=read_orthophoto(data)
        if "world_file" in spec:
            require("world" not in spec and "world_file_sha256" not in spec,"Choose one world file")
            body=_local(directory,spec.pop("world_file"),4096)
            spec["world"],spec["world_file_sha256"]=read_world(body),sha256(body).hexdigest()
    except (OSError,CivilError) as exc:
        if not partial:
            raise
        message=str(exc) if isinstance(exc,CivilError) else "Cannot open the orthophoto files"
        spec=dict(unavailable=" ".join(message.split())[:512])
    return request|{"orthophoto":spec}


def _hash(raw):
    digest=label(raw,"image SHA-256",64)
    require(len(digest)==64 and all(c in "0123456789abcdef" for c in digest),"Invalid SHA-256")
    return digest


def _png(image):
    mapping(image,"image","source_sha256 source_format png_sha256 png_base64 pixels")
    _hash(image.get("source_sha256"))
    require(image.get("source_format") in ("PNG","JPEG"),"Unsupported orthophoto image")
    encoded=image.get("png_base64")
    require(isinstance(encoded,str) and len(encoded)<2*MAX_IMAGE,"Expected a bounded PNG payload")
    try:
        png=b64decode(encoded,validate=True)
    except ValueError as exc:
        raise CivilError("Invalid PNG encoding") from exc
    require(sha256(png).hexdigest()==image.get("png_sha256"),"Orthophoto SHA-256 mismatch")
    require(png.startswith(b"\x89PNG\r\n\x1a\n") and len(png)>32,"Invalid orthophoto payload")
    size=list(unpack(">II",png[16:24]))
    require(image.get("pixels")==size and all(type(p) is int for p in image["pixels"]),
            "Orthophoto image size mismatch")
    # A standalone expanded request can contain untrusted image bytes.
    checked=read_orthophoto(png)
    require(checked["pixels"]==size and checked["png_sha256"]==image["png_sha256"],
            "Use a normalised RGB orthophoto payload with no metadata")
    return png


@dataclass(frozen=True)
class RasterMap:
    world: tuple
    width: int
    height: int

    @classmethod
    def read(cls,world,size):
        values=tuple(number(v,"world coefficient") for v in sequence(world,"world",6,6))
        a,d,b,e,_,_=values
        lengths=hypot(a,d),hypot(b,e)
        require(min(lengths)>1e-8 and max(lengths)<100000 and a*e-b*d<-.001*lengths[0]*lengths[1],
                "Singular or mirrored image orientation. Check the world file coefficients")
        return cls(values,*size)

    def grid(self,col,row):
        a,d,b,e,c,f=self.world
        return c+a*col+b*row,f+d*col+e*row

    def uv(self,p):
        a,d,b,e,c,f=self.world
        x,y=p[0]-c,p[1]-f
        det=a*e-b*d
        u=((x*e-y*b)/det+.5)/self.width
        v=((a*y-d*x)/det+.5)/self.height
        require(-1e-8<=u<=1+1e-8 and -1e-8<=v<=1+1e-8,
                "Orthophoto does not cover all ground vertices")
        return min(1.,max(0.,u)),min(1.,max(0.,v))

    def corners(self):
        return [list(self.grid(i-.5,j-.5)) for i,j in
                ((0,0),(self.width,0),(self.width,self.height),(0,self.height))]


def _controls(spec,location,frame):
    tolerance=positive(spec.get("tolerance_m"),"orthophoto control tolerance",100)
    rows=[]
    positions=set()
    expected_points=set()
    for key,item in named(spec.get("controls"),"image controls",500):
        mapping(item,"image control","id source pixel expected_xy")
        source=label(item.get("source"),"image control source")
        pixel=xy(item.get("pixel"),"pixel")
        require(0<=pixel[0]<=location.width-1 and 0<=pixel[1]<=location.height-1,
                "Check zero-based control column and row")
        require(pixel not in positions,"Duplicate image control pixel")
        positions.add(pixel)
        expected=xy(item.get("expected_xy"),"control XY")
        frame.check([expected])
        require(expected not in expected_points,"Duplicate orthophoto control XY")
        expected_points.add(expected)
        actual=location.grid(*pixel)
        error=dist(actual,expected)
        rows.append(dict(id=key,source=source,pixel=list(pixel),expected_xy=list(expected),
                         projected_xy=list(actual),error_m=error,within_tolerance=error<=tolerance))
    require(len(rows)>=3,"Provide three non-collinear image controls")
    a,b=rows[0]["pixel"],rows[1]["pixel"]
    require(any(abs(cross(a,b,p))>1e-6 for p in positions),"Image controls are collinear")
    a,b=rows[0]["expected_xy"],rows[1]["expected_xy"]
    require(any(abs(cross(a,b,p))>1e-10 for p in expected_points),"Projected controls are collinear")
    errors=[row["error_m"] for row in rows]
    return dict(points=rows,tolerance_m=tolerance,maximum_m=max(errors),
                rms_m=sqrt(fsum(s*s for s in errors)/len(errors)),
                all_within_tolerance=max(errors)<=tolerance)


def register(spec,frame,terrain):
    mapping(spec,"orthophoto","source crs units controls tolerance_m image world world_file_sha256 unavailable")
    if "unavailable" in spec:
        raise CivilError(label(spec["unavailable"],"image error",512))
    require(terrain is not None,"An orthophoto drape needs a valid ground survey")
    frame.check_terrain(terrain)
    source=label(spec.get("source"),"orthophoto source")
    require(frame.crs==spec.get("crs") and spec.get("units")=="m",
            "Use the survey CRS and metre units for the orthophoto")
    image=spec.get("image")
    _png(image)
    grid=RasterMap.read(spec.get("world"),image["pixels"])
    corners=grid.corners()
    frame.check(corners)
    controls=_controls(spec,grid,frame)
    texture=[grid.uv(p) for p in terrain.points]
    grid_bounds=bounds(terrain.points)
    origin=[(grid_bounds[0]+grid_bounds[2])/2,(grid_bounds[1]+grid_bounds[3])/2,
            min(p[2] for p in terrain.points)]
    return dict(source=source,crs=frame.crs,vertical_datum=frame.vertical_datum,
                image={k:v for k,v in image.items() if k!="png_base64"},world=list(grid.world),
                world_file_sha256=_hash(spec["world_file_sha256"]) if "world_file_sha256" in spec else None,
                image_corners_xy_m=corners,controls=controls,origin_m=origin,
                texture_bounds_uv=list(bounds(texture)),vertices=len(texture),faces=len(terrain.faces),
                review_required=True,issue_allowed=False,
                assumptions=["Pre-rectified image. No camera calibration or photogrammetry.",
                             "Pixel coordinates start at the centre of the upper left pixel.",
                             "Ground heights come only from the TIN. Check acquisition dates and independent controls.",
                             "GLB local axes are east, up and south. Add projected origin after axis conversion."])


def _glb(terrain,record,png):
    """Shift before float32 encoding. Keep the complete grid origin in JSON."""
    grid=RasterMap.read(record["world"],record["image"]["pixels"])
    ox,oy,oz=record["origin_m"]
    uv=[grid.uv(p) for p in terrain.points]
    positions=[(x-ox,z-oz,oy-y) for x,y,z in terrain.points]
    data=bytearray()
    views=[]
    def add(body,target=None):
        view=dict(buffer=0,byteOffset=len(data),byteLength=len(body))
        if target:
            view["target"]=target
        views.append(view)
        data.extend(body)
        data.extend(b"\x00"*(-len(data)%4))
        return len(views)-1
    packed=b"".join(pack("<fff",*p) for p in positions)
    rounded=[unpack("<fff",packed[i:i+12]) for i in range(0,len(packed),12)]
    max_error=max(dist(p,q) for p,q in zip(positions,rounded))
    require(max_error<=.001,"Crop the terrain to limit local GLB rounding to one millimetre")
    # A local grid can still contain edges much shorter than the float32 spacing.
    require(all(cross(*[(rounded[i][0],-rounded[i][2]) for i in face])>0 for face in terrain.faces),
            "GLB rounding collapsed or reversed a ground face")
    pos=add(packed,34962)
    tex=add(b"".join(pack("<ff",*p) for p in uv),34962)
    faces=add(b"".join(pack("<III",*face) for face in terrain.faces),34963)
    pixels=add(png)
    accessors=[
        dict(bufferView=pos,componentType=5126,count=len(positions),type="VEC3",
             min=[min(v) for v in zip(*rounded)],max=[max(v) for v in zip(*rounded)]),
        dict(bufferView=tex,componentType=5126,count=len(uv),type="VEC2"),
        dict(bufferView=faces,componentType=5125,count=len(terrain.faces)*3,type="SCALAR")]
    geo={k:record[k] for k in ("crs","vertical_datum","origin_m","world")}
    geo.update(axes=["east","up","south"],png_sha256=record["image"]["png_sha256"])
    doc=dict(asset=dict(version="2.0",generator="Vouch"),scene=0,scenes=[dict(nodes=[0])],
             nodes=[dict(name="Existing ground",mesh=0,extras=geo)],
             meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,TEXCOORD_0=1),indices=2,material=0)])],
             buffers=[dict(byteLength=len(data))],bufferViews=views,accessors=accessors,
             images=[dict(bufferView=pixels,mimeType="image/png")],
             samplers=[dict(magFilter=9729,minFilter=9729,wrapS=33071,wrapT=33071)],
             textures=[dict(sampler=0,source=0)],extensionsUsed=["KHR_materials_unlit"],
             materials=[dict(name="Orthophoto",pbrMetallicRoughness=dict(
                 baseColorTexture=dict(index=0),metallicFactor=0,roughnessFactor=1),
                 extensions=dict(KHR_materials_unlit={}))])
    meta=json.dumps(doc,allow_nan=False,separators=(",",":")).encode()
    meta+=b" "*(-len(meta)%4)
    size=28+len(meta)+len(data)
    return (pack("<4sIIII",b"glTF",2,size,len(meta),0x4e4f534a)+meta+
            pack("<I4s",len(data),b"BIN\0")+data),max_error


def ortho_files(spec,terrain,record):
    require(record["controls"]["all_within_tolerance"],"Resolve orthophoto control residuals")
    png=_png(spec["image"])
    glb,delta=_glb(terrain,record,png)
    world="".join(f"{v:.17g}\n" for v in record["world"]).encode()
    files={"terrain.glb":glb,"orthophoto.png":png,"orthophoto.pgw":world}
    basis=dict(glb_max_position_error_m=delta,material="Embedded orthophoto on existing terrain only",
               origin_m=record["origin_m"],axes=["east","up","south"])
    try:
        files["terrain.png"]=terrain_preview(terrain,record,png)
    except (CivilError,ImportError) as exc:
        basis["preview_unavailable"]=str(exc)
    return files,basis


def terrain_preview(terrain,record,png):
    """Bilinear sampling on individual ground facets with hidden-surface removal."""
    from types import SimpleNamespace

    import numpy as np
    from PIL import Image
    from .playback import Camera

    require(len(terrain.faces)<=30000,"Crop to 30,000 faces for the terrain preview")
    grid=RasterMap.read(record["world"],record["image"]["pixels"])
    uv=np.asarray([grid.uv(p) for p in terrain.points])
    with Image.open(BytesIO(png)) as image:
        texture=np.asarray(image)
    camera=Camera([SimpleNamespace(vertices=lambda:terrain.points)],width=1160,height=760)
    xyz=np.asarray(terrain.points)@camera.rotation-camera.center
    xyz[:,:2]*=camera.scale
    xyz[:,:2]+=np.array([camera.width/2,camera.height/2])
    cost=0
    for face in terrain.faces:
        a,b,c=xyz[list(face)]
        u,v=b-a,c-a
        area=u[0]*v[1]-v[0]*u[1]
        if area<1e-8:
            continue
        start=np.ceil(np.minimum(np.minimum(a,b),c)[:2]).astype(int)
        end=np.floor(np.maximum(np.maximum(a,b),c)[:2]).astype(int)
        x0,y0=start
        x1,y1=end
        if x0>x1 or y0>y1:
            continue
        cost+=int((x1-x0+1)*(y1-y0+1))
        require(cost<=24000000,"Crop a dense terrain region for the image preview")
        region=np.s_[y0:y1+1,x0:x1+1]
        y,x=np.ogrid[y0:y1+1,x0:x1+1]
        s=((x-a[0])*v[1]-(y-a[1])*v[0])/area
        t=(u[0]*(y-a[1])-u[1]*(x-a[0]))/area
        depth=a[2]+s*u[2]+t*v[2]
        visible=(s>=-1e-9)&(t>=-1e-9)&(s+t<=1+1e-9)&(depth>camera.depth[region])
        if not visible.any():
            continue
        p,q,r=uv[list(face)]
        at=p+s[visible,None]*(q-p)+t[visible,None]*(r-p)
        cell=np.clip(at*[grid.width,grid.height]-.5,0,[grid.width-1,grid.height-1])
        lo=cell.astype(int)
        hi=np.minimum(lo+1,[grid.width-1,grid.height-1])
        i,j=lo.T
        m,n=hi.T
        aweight,bweight=(cell-lo).T
        def blend(l,r,weight):
            return l*(1-weight[:,None])+r*weight[:,None]
        upper=blend(texture[j,i],texture[j,m],aweight)
        lower=blend(texture[n,i],texture[n,m],aweight)
        camera.pixels[region][visible]=np.rint(blend(upper,lower,bweight)).astype("uint8")
        camera.depth[region][visible]=depth[visible]
    require(np.isfinite(camera.depth).any(),"No visible terrain from the project camera")
    result=BytesIO()
    Image.fromarray(camera.pixels[::-1].copy()).save(result,format="PNG")
    return result.getvalue()
