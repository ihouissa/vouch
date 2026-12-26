"""Synthetic wall defined directly in STEP uses no exporter and no Vouch trace."""
from copy import deepcopy
from math import isclose
from unittest import TestCase

from vouch.exchange import exchange_files, ifc_bytes, import_ifc
from vouch._step_reader import parse_step
from .test_exchange import sample

# Local millimetres. A 4 x 0.2 m wall, rotated 90 degrees about Z, on a 2 m
# datum. The wall starts at (11, 2, 2), so it runs to y = 6.
FOREIGN = rb"""ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Reference model'),'2;1');
FILE_NAME('manual.ifc','2026-01-25T02:30:03',('Independent'),('Tests'),'Test','Test','');
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
/* Empty #3000=IFCBUILDING(); */
#1 = IFCPROJECT('1WxuVXyHDG2eEuHxyzBNzx',$,'\X2\014C\X0\tautahi',$,$,$,$,(#3),#8);
#2 = IFCCARTESIANPOINT((10000.,0.,0.));
#3 = IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#4,$);
#4 = IFCAXIS2PLACEMENT3D(#2,$,$);
#5 = IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);
#8 = IFCUNITASSIGNMENT((#5));
#10 = IFCCARTESIANPOINT((0.,0.,2000.));
#11 = IFCAXIS2PLACEMENT3D(#10,$,$);
#12 = IFCLOCALPLACEMENT($,#11);
#13 = IFCCARTESIANPOINT((1000.,2000.,0.));
#14 = IFCDIRECTION((0.,0.,10.));
#15 = IFCDIRECTION((0.,2.,0.));
#16 = IFCAXIS2PLACEMENT3D(#13,#14,#15);
#17 = IFCLOCALPLACEMENT(#12,#16);
#20 = IFCCARTESIANPOINT((2000.,100.));
#21 = IFCAXIS2PLACEMENT2D(#20,$);
#22 = IFCRECTANGLEPROFILEDEF(.AREA.,$,#21,4000.,200.);
#23 = IFCEXTRUDEDAREASOLID(#22,$,#14,3000.);
#24 = IFCSHAPEREPRESENTATION(#3,'Body','SweptSolid',(#23));
#25 = IFCPRODUCTDEFINITIONSHAPE($,$,(#24));
#26 = IFCWALL('0kWOiQ8YzJvhj8tM4C6iE5',$,'Wall #26; O''Brien',$,$,#17,#25,$,.NOTDEFINED.);
#27 = IFCMATERIAL('C20',$,$);
#28 = IFCRELASSOCIATESMATERIAL('1lJiFDihXJmA93980_NXTp',$,$,$,(#26),#27);
ENDSEC;
END-ISO-10303-21;
"""


def training_ifc2x3():
    """Apply the older wall layout with a fictional owner and application."""
    data = FOREIGN.replace(b"'IFC4'", b"'IFC2X3'").replace(b",.NOTDEFINED.);", b");")
    data = data.replace(b"IFCMATERIAL('C20',$,$)", b"IFCMATERIAL('C20')")
    data = data.replace(b"IFCEXTRUDEDAREASOLID(#22,$,", b"IFCEXTRUDEDAREASOLID(#22,#46,")
    for guid in (b'1WxuVXyHDG2eEuHxyzBNzx', b'0kWOiQ8YzJvhj8tM4C6iE5', b'1lJiFDihXJmA93980_NXTp'):
        data = data.replace(guid + b"',$,", guid + b"',#44,")
    return data.replace(b'DATA;', b"""DATA;
#40=IFCORGANIZATION($,'Training group',$,$,$);
#41=IFCPERSON($,'Reviewer',$,$,$,$,$,$);
#42=IFCPERSONANDORGANIZATION(#41,#40,$);
#43=IFCAPPLICATION(#40,'1','Example','EX');
#44=IFCOWNERHISTORY(#42,#43,$,.ADDED.,$,$,$,1234567890);
#45=IFCCARTESIANPOINT((0.,0.,0.));
#46=IFCAXIS2PLACEMENT3D(#45,$,$);""")


class ImportTests(TestCase):
    def test_prior_property_names_preserve_identity(self):
        data=ifc_bytes(sample())
        self.assertIn(b'Vouch_Trace',data)
        self.assertNotIn(b'Proven',data)
        old=import_ifc(data.replace(b'Vouch_',b'Proven_'))
        def ids(model):
            return [(e['id'],e['ifc_guid']) for e in model['elements']]
        self.assertEqual(ids(old),ids(import_ifc(data)))

    def test_foreign_mm(self):
        m = import_ifc(FOREIGN)
        self.assertEqual(m["project_id"],"Ōtautahi")
        self.assertEqual(m["source_length_to_m"],.001)
        self.assertEqual(m["issues"],[])
        wall, = m["elements"]
        self.assertEqual(wall["type"],"wall")
        self.assertEqual(wall["ifc_name"],"Wall #26; O'Brien")
        self.assertEqual(wall["origin"],[11,2,2])
        self.assertEqual(wall["axes"],[[0,1,0],[-1,0,0],[0,0,1]])
        self.assertEqual(wall["size"],[4,.2,3])
        self.assertAlmostEqual(wall["body_volume_m3"],2.4)
        self.assertEqual(wall["material"],"C20")
        self.assertEqual(wall["sources"][0]["record"],26)
        self.assertEqual(wall["sources"][0]["sha256"],m["source_sha256"])
        converted = import_ifc(ifc_bytes(m))
        self.assertEqual(converted["source_length_to_m"],1)
        self.assertEqual(converted["ifc_project_guid"],m["ifc_project_guid"])
        self.assertEqual(converted["elements"][0]["ifc_guid"],wall["ifc_guid"])

    def test_alternate_length(self):
        foot = FOREIGN.replace(b"#8 = IFCUNITASSIGNMENT((#5));",b"""
#6 = IFCMEASUREWITHUNIT(IFCLENGTHMEASURE(304.8),#5);
#7 = IFCCONVERSIONBASEDUNIT(#9,.LENGTHUNIT.,'FOOT',#6);
#8 = IFCUNITASSIGNMENT((#7));
#9 = IFCDIMENSIONALEXPONENTS(1,0,0,0,0,0,0);""")
        m = import_ifc(foot)
        self.assertAlmostEqual(m["source_length_to_m"],.3048)
        self.assertAlmostEqual(m["elements"][0]["size"][0],1219.2)
        with self.assertRaisesRegex(ValueError,"cyclic"):
            import_ifc(foot.replace(b"304.8),#5",b"304.8),#7"))

    def test_reopen_edit_reexport(self):
        original = sample()
        data = ifc_bytes(original)
        m = import_ifc(data)
        self.assertEqual(len(m["elements"]),3)
        self.assertTrue(m["review_required"])
        for expected,actual in zip(original["elements"],m["elements"]):
            for key,value in expected.items():
                self.assertEqual(value,actual[key])
        edited = deepcopy(m)
        edited["elements"][1]["size"][2] = .25
        revised = import_ifc(ifc_bytes(edited))
        wall = revised["elements"][1]
        self.assertEqual(wall["ifc_guid"],m["elements"][1]["ifc_guid"])
        self.assertAlmostEqual(wall["body_volume_m3"],9.5*1.4*.25/2)
        with self.assertRaisesRegex(ValueError,"duplicate IFC"):
            edited["elements"][1]["ifc_guid"] = edited["elements"][0]["ifc_guid"]
            ifc_bytes(edited)

    def test_product_geometry_not_taken_from_report(self):
        data = ifc_bytes(sample())
        with self.assertRaisesRegex(ValueError,"disagrees"):
            import_ifc(data.replace(b"'BodyVolume',$,$,28.1865",b"'BodyVolume',$,$,500."))
        with self.assertRaisesRegex(ValueError,"disagrees"):
            import_ifc(data.replace(b",17.25,9.5);",b",16.25,9.5);"))
        with self.assertRaisesRegex(ValueError,"identity"):
            import_ifc(data.replace(b"IFCTEXT('S-1')",b"IFCTEXT('wrong')"))

    def test_explicit_partial_review(self):
        bad = ifc_bytes(sample()).replace(b"IFCCIRCLEPROFILEDEF",b"IFCELLIPSEPROFILEDEF")
        with self.assertRaisesRegex(ValueError,"IFCELLIPSE"):
            import_ifc(bad)
        m = import_ifc(bad,strict=False)
        self.assertEqual(len(m["elements"]),2)
        self.assertEqual(len(m["issues"]),1)
        with self.assertRaisesRegex(ValueError,"incomplete"):
            exchange_files(m)

    def test_no_implicit_units_skew_or_gross_opening(self):
        cases = [
            (b".LENGTHUNIT.",b".VOLUMEUNIT.","length unit"),
            (b"#12 = IFCLOCALPLACEMENT($",b"#12 = IFCLOCALPLACEMENT(#17","Cyclic"),
            (b"#22,$,#14",b"#22,$,#15","Skew"),
            (b"ENDSEC;\nEND-ISO-",b"#50=IFCRELVOIDSELEMENT('1a',$,$,$,#26,#26);\nENDSEC;\nEND-ISO-","opening"),
            (b"IFC4",b"IFC2X3","IFC4"),
            (b"#17,#25",b"#1700,#25","Missing STEP reference"),
            (b"#10 =",b"#14 =","Repeated STEP"),
            (b"3000.);",b"1.E999);","Nonfinite"),
        ]
        for old,new,error in cases:
            with self.subTest(error=error),self.assertRaisesRegex(ValueError,error):
                import_ifc(FOREIGN.replace(old,new))

    def test_step_scanner(self):
        for data in [FOREIGN[:-5],FOREIGN+b"extra",b"not a drawing",
                     FOREIGN.replace(b"4000.",b"("*40+b"1000."+b")"*40),
                     FOREIGN.replace(b"4000.",b"nan"),
                     FOREIGN.replace(rb"\X2\014C",rb"\X2\XYZ"),
                     FOREIGN.replace(b"#17,",b"#-17,")]:
            with self.assertRaises(ValueError):
                import_ifc(data)
        # \S\ with apostrophe operand is an escaped character, not a quote.
        test = FOREIGN.replace(b"C20",rb"\S\' and \X4\0001F300\X0\ ")
        self.assertEqual(parse_step(test).records[27][0],"\u00a7 and \U0001f300 ")
        self.assertTrue(isclose(import_ifc(test)["elements"][0]["body_volume_m3"],2.4))
