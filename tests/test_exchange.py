"""Check geometry and identity across physical exchange formats."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import struct
from unittest import TestCase
from uuid import UUID

from vouch._exchange_geometry import solid
from vouch._ifc import compress_guid
from vouch.exchange import exchange_files, ifc_bytes


def sample(length=17.25):
    return {
        "project_id":"alternate",
        "elements":[
            {"id":"S-1", "type":"slab", "size":[length,9.5,.172], "origin":[-4.25,1.5,-.172],
             "material":"Owner's concrete", "sources":["A-14", "S-02"],
             "quantities":{"slab_m3":length*9.5*.172,"slab_m2":length*9.5}},
            {"id":"G-1", "type":"wall", "size":[9.5,1.4,.12], "origin":[0,0,5],
             "axes":[[0,1,0],[0,0,1],[1,0,0]], "profile":[[0,0],[9.5,0],[4.75,1.4]],
             "material":"Pōhutukawa", "parent":"wall-set"},
            {"id":"B-1", "type":"bolt", "size":[.016,.016,.27], "origin":[0,0,0],
             "cylinder":True, "material":"Steel", "quantities":{"bolts_each":1}},
        ]}


def slab_guid(file):
    return re.search(rb"IFCSLAB\('([^']+)'",file).group(1)


class ExchangeTests(TestCase):
    def test_ids_and_reproducibility(self):
        known = UUID("0ceade81-79f7-455e-8e5c-3cc7b83f8b9d")
        # Independent example UUID encoded in the IFC alphabet.
        self.assertEqual(compress_guid(known), "0Cwjw1UVT5NevSFCUuFukT")
        m = sample()
        baseline = exchange_files(m)
        self.assertEqual(set(baseline),{"model."+ext for ext in ("ifc","stl","dxf","glb","gltf","obj")})
        self.assertEqual(exchange_files(m),baseline)
        with ThreadPoolExecutor(max_workers=4) as workers:
            self.assertTrue(all(v == baseline for v in workers.map(exchange_files,[m]*12)))
        modified = sample(21.5)
        modified["elements"].reverse()
        self.assertEqual(slab_guid(ifc_bytes(modified)),slab_guid(baseline["model.ifc"]))
        modified["project_id"] = "different"
        self.assertNotEqual(slab_guid(ifc_bytes(modified)),slab_guid(baseline["model.ifc"]))
        self.assertEqual(exchange_files(m,"ifc"), {"model.ifc":baseline["model.ifc"]})

    def test_ifc_syntax_and_references(self):
        data = ifc_bytes(sample()).decode("ascii")
        self.assertIn("FILE_SCHEMA(('IFC4'))",data)
        self.assertIn("'Owner''s concrete'",data)
        self.assertIn("IFCCIRCLEPROFILEDEF",data)
        self.assertIn("IFCARBITRARYCLOSEDPROFILEDEF",data)
        self.assertIn("IFCQUANTITYCOUNT('bolts_each',$,$,1.0,$)",data)
        self.assertIn("IFCQUANTITYVOLUME('slab_m3'",data)
        self.assertIn("IFCRELASSOCIATESMATERIAL",data)
        records = re.findall(r"^#(\d+)=",data,re.M)
        self.assertEqual(len(records),len(set(records)))
        self.assertEqual(set(records),set(re.findall(r"#(\d+)",data)))
        roots = re.findall(r"IFC[A-Z]+\('([0-3][0-9A-Za-z_$]{21})'",data)
        self.assertEqual(len(roots),len(set(roots)))
        self.assertGreater(len(roots),20)

    def test_escaped_names(self):
        m=sample()
        m["elements"][0]["id"]="Name\n#1=IFCSITE('unsafe');"
        m["elements"][0]["material"]="oak\\X2\\00ED\\X0\\"
        files=exchange_files(m)
        for name in ("model.ifc","model.obj","model.dxf"):
            self.assertNotIn(b"unsafe');",files[name])
        self.assertEqual(json.loads(files["model.gltf"])["nodes"][0]["name"],m["elements"][0]["id"])

    def test_glb_length_offsets_and_orientation(self):
        files=exchange_files(sample(),("glb","gltf"))
        blob=files["model.glb"]
        self.assertEqual(struct.unpack_from("<4sII",blob),(b"glTF",2,len(blob)))
        length,tag=struct.unpack_from("<I4s",blob,12)
        self.assertEqual(tag,b"JSON")
        self.assertEqual(length%4,0)
        scene=json.loads(blob[20:20+length])
        start=28+length
        self.assertEqual(struct.unpack_from("<I4s",blob,20+length),(len(blob)-start,b"BIN\0"))
        self.assertEqual(scene["buffers"][0]["byteLength"],len(blob)-start)
        for view in scene["bufferViews"]:
            self.assertEqual(view["byteOffset"]%4,0)
            self.assertLessEqual(view["byteOffset"]+view["byteLength"],len(blob)-start)
        self.assertEqual(scene["nodes"][0]["matrix"][12:],[-4.25,-.172,-1.5,1])
        decoded=json.loads(files["model.gltf"])
        uri=decoded["buffers"][0].pop("uri")
        self.assertEqual(base64.b64decode(uri.split(",")[1]),blob[start:])
        self.assertEqual(decoded,scene)

    def test_closed_outward_stl(self):
        data=exchange_files(sample(),"stl")["model.stl"]
        self.assertIn(b"millimetres",data[:80])
        count=struct.unpack_from("<I",data,80)[0]
        self.assertEqual(count,12+8+188)
        self.assertEqual(len(data),84+50*count)
        edges=set()
        volume=0
        for tri in struct.iter_unpack("<12fH",data[84:]):
            n,a,b,c=tri[:3],tri[3:6],tri[6:9],tri[9:12]
            self.assertAlmostEqual(math.hypot(*n),1,places=6)
            for p,q in ((a,b),(b,c),(c,a)):
                self.assertNotIn((p,q),edges)
                edges.add((p,q))
            volume+=sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3))/6
        self.assertTrue(all((q,p) in edges for p,q in edges))
        # STL has 48 inscribed chords. Use polygon apothem times perimeter/2.
        circle=48*.008*math.cos(math.pi/48)*.008*math.sin(math.pi/48)*.27
        self.assertAlmostEqual(volume/1e9,17.25*9.5*.172+9.5*1.4*.12/2+circle,places=7)

    def test_bad_inputs(self):
        for override in [
            dict(id=""),dict(type=None),dict(size=[1,2,0]),dict(size=[1,2,-1]),
            dict(size=[1,True,1]),dict(size=[1,2]),dict(origin=[0,1,float("nan")]),
            dict(origin=[0,1,float("inf")]),dict(axes=[[1,0,0],[1,1,0],[0,0,1]]),
            dict(axes=[[1,0,0],[0,1,0],[0,0,-1]]),dict(cylinder=True),
            dict(cylinder=1),dict(profile=[]),dict(profile=[[0,0],[1,0],[1,1]]),
            dict(size=[1,1,1],profile=[[0,0],[1,1],[0,1],[1,0]]),
        ]:
            with self.subTest(override=override),self.assertRaises(ValueError):
                exchange_files({"elements":[dict(sample()["elements"][0],**override)]})
        e=sample()["elements"][0]
        for m in (None,{},{"elements":[]},{"elements":[e,e]}):
            with self.assertRaises(ValueError):
                exchange_files(m)
        for formats in (["x"],[],["../model.ifc"]):
            with self.assertRaises(ValueError):
                exchange_files(sample(),formats)
        # A valid local section can disappear after float32 translation.
        m=sample()
        m["elements"][2]["origin"]=[1e7,0,0]
        with self.assertRaisesRegex(ValueError,"precision"):
            exchange_files(m,"stl")
        self.assertTrue(exchange_files(m,"ifc"))

    def test_bounded_mesh(self):
        e=sample()["elements"][2]
        m={"elements":[dict(e,id=str(i)) for i in range(1330)]}
        with self.assertRaisesRegex(ValueError,"250,000"):
            exchange_files(m)
        s=solid(dict(e,cylinder=False,profile=[[0,0],[0,.016],[.016,0],[0,0]]))
        self.assertGreater(s.volume,0)
