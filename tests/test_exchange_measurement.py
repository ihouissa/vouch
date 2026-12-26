"""Independent vector controls and edited, returned PDF dimension records."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
from hashlib import sha256
from io import BytesIO
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pypdf import PdfReader,PdfWriter
from pypdf.generic import ArrayObject,FloatObject,NameObject,NumberObject,TextStringObject
from reportlab.pdfgen.canvas import Canvas

from vouch._exchange_cli import command
from vouch.exchange import audit_measurements,measurement_files,pdf_vectors


def rows(files, filename):
    return list(csv.DictReader(files[filename].decode().splitlines()))


def sheet(label="SCALE 1:200",*,width=5.,height=4.,curve=False,pages=1):
    stream = BytesIO()
    canvas = Canvas(stream,invariant=True,pagesize=(1000,800))
    for i in range(pages):
        canvas.drawString(10,20,f"Sheet {i+1} "+label)
        canvas.rect(72,72,72*width,72*height)
        canvas.line(72,72,72*(1+width),72*(1+height))
        canvas.line(72*(1+width),72,72,72*(1+height))
        if curve:
            canvas.circle(500,500,50)
        canvas.showPage()
    canvas.save()
    return stream.getvalue()


def data(raw=None):
    raw = raw or sheet()
    controls = [dict(edge=f"S{i:06d}",length_m=d,source="Trial") for i,d in ((1,25.4),(2,20.32))]
    marks = [dict(id="Length",subject="Control length",kind="distance",source="Trial",edges=["S000001"]),
             dict(id="Surface",subject="Control area",kind="area",source="Trial",
                  edges=["S000002","S000001","S000004","S000003"])]
    page = dict(page=1,sheet="A-001",scale=200,tolerance_mm=.001,controls=controls,marks=marks)
    return raw,dict(source_sha256=sha256(raw).hexdigest(),source="Trial",revision="Rev 1",author="Review",
                    created_at="2026-12-18T12:00:00+12:00",pages=[page])


def edit(raw,callback):
    writer = PdfWriter(clone_from=PdfReader(BytesIO(raw)))
    callback(writer.pages[0])
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


class PDFMeasure(TestCase):
    def test_native_records_calibration_and_quantity(self):
        raw,settings = data(sheet(pages=2))
        index = pdf_vectors(raw)
        self.assertEqual(len(index["pages"][0]["edges"]),6)
        self.assertEqual(index["pages"][1]["printed_scales"],[200])
        docs = measurement_files(raw,settings)
        report = json.loads(docs["measurements.json"])
        self.assertEqual(report["files"],{k:sha256(v).hexdigest() for k,v in docs.items() if k!="measurements.json"})
        self.assertEqual(len(rows(docs,"measurements.csv")),2)
        for item in rows(docs,"calibration.csv"):
            self.assertAlmostEqual(float(item["residual_mm"]),0)
        length,area = report["marks"]
        self.assertAlmostEqual(length["value"],25.4)
        self.assertAlmostEqual(area["value"],25.4*20.32)
        self.assertEqual(area["contents"],"516.128 m²")
        self.assertTrue(isclose(area["native_value"],25.4*20.32,rel_tol=1.e-7))
        doc = PdfReader(BytesIO(docs["measured.pdf"]))
        self.assertEqual(doc.pdf_header,"%PDF-1.7")
        self.assertNotIn("/VP",doc.pages[1])
        self.assertNotIn("/Annots",doc.pages[1])
        for i,kind in enumerate(("/Line","/Polygon")):
            entry = doc.pages[0]["/Annots"][i].get_object()
            self.assertEqual(entry["/Subtype"],kind)
            self.assertEqual(entry["/IT"],kind+"Dimension")
            self.assertEqual(entry["/CreationDate"],"D:20261218000000Z")
            self.assertAlmostEqual(entry["/Measure"]["/X"][0]["/C"],25.4/(5*72))
            self.assertEqual(entry["/Measure"]["/D"][0]["/C"],1)
            self.assertEqual(entry["/Measure"]["/A"][0]["/C"],1)
            self.assertEqual(entry["/Measure"]["/A"][0]["/U"],"m²")
        status = audit_measurements(raw,settings,docs["measured.pdf"])
        self.assertEqual(status["unchanged"],2)
        self.assertFalse(status["issue_allowed"])

    def test_moved_line_with_original_appearance_and_contents(self):
        raw,settings = data()
        marked = measurement_files(raw,settings)["measured.pdf"]
        def alter(page):
            ann = page["/Annots"][0].get_object()
            ann["/L"][2] = FloatObject(ann["/L"][2]-72)
            del page["/Annots"][1]
        result = audit_measurements(raw,settings,edit(marked,alter))
        change, = result["changed"]
        self.assertEqual(change["fields"],["points_pt","value"])
        self.assertEqual(change["before"]["contents"],change["after"]["contents"])
        self.assertAlmostEqual(change["before"]["value"]-change["after"]["value"],5.08,places=6)
        self.assertEqual(result["missing"],["Surface"])

    def test_returned_reply_must_target_the_original_markup(self):
        raw,settings = data()
        marked = measurement_files(raw,settings)["measured.pdf"]
        def reply(page):
            row = {"/Type":"/Annot","/Subtype":"/Text","/NM":"Review 1","/T":"Reviewer","/Contents":"Check source.",
                   "/IRT":page["/Annots"][0],"/Rect":[100,100,150,150]}
            page.indirect_reference.pdf.add_annotation(page,row)
        result = audit_measurements(raw,settings,edit(marked,reply))
        self.assertEqual(result["replies"][0]["parent"],"Length")
        self.assertEqual(result["unchanged"],2)
        def dangling(page):
            reply(page)
            del page["/Annots"][0]
        with self.assertRaisesRegex(ValueError,"reply"):
            audit_measurements(raw,settings,edit(marked,dangling))

    def test_mismatched_digests_scale_and_repeated_controls(self):
        raw,settings = data()
        with self.assertRaisesRegex(ValueError,"digest"):
            measurement_files(sheet("SCALE 1:100"),settings)
        for text in ("", "SCALE 1:100", "SCALE 1:200 SCALE 1:200"):
            with self.assertRaisesRegex(ValueError,"printed"):
                measurement_files(*data(sheet(text)))
        with self.assertRaisesRegex(ValueError,"calibration"):
            measurement_files(*data(sheet(width=5.001)))
        for change in (dict(edge="S000001",length_m=25.4),dict(edge="S000005"),dict(edge="missing"),
                       dict(length_m=True),dict(length_m=float("inf"))):
            newer = deepcopy(settings)
            newer["pages"][0]["controls"][1].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                measurement_files(raw,newer)

    def test_disconnected_or_crossed_area_and_duplicate_id(self):
        raw,settings = data()
        for selection in ([1,2,3],[1,3,2,4],[1,2,1],[1,6,3,5]):
            newer = deepcopy(settings)
            newer["pages"][0]["marks"][1]["edges"] = [f"S{i:06d}" for i in selection]
            with self.subTest(selection=selection),self.assertRaises(ValueError):
                measurement_files(raw,newer)
        settings["pages"][0]["marks"][0]["id"] = "Surface"
        with self.assertRaisesRegex(ValueError,"unique"):
            measurement_files(raw,settings)

    def test_invalid_viewport_and_annotation_edits(self):
        raw,settings = data()
        marked = measurement_files(raw,settings)["measured.pdf"]
        def bad_unit(page):
            page["/VP"][0]["/Measure"]["/D"][0][NameObject("/U")] = TextStringObject("mm")
        def bad_factor(page):
            page["/Annots"][0].get_object()["/Measure"]["/X"][0][NameObject("/C")] = FloatObject(1.)
        def different_page(page):
            page[NameObject("/Rotate")] = NumberObject(90)
        def repeated(page):
            page["/Annots"].append(page["/Annots"][0])
        def hide_scale(page):
            del page[NameObject("/VP")]
        for change in (bad_unit,bad_factor,different_page,repeated,hide_scale):
            with self.subTest(change=change),self.assertRaises(ValueError):
                audit_measurements(raw,settings,edit(marked,change))
        with self.assertRaises(ValueError):
            audit_measurements(raw,settings,measurement_files(*data(sheet("SCALE 1:200 - REV 2")))["measured.pdf"])

    def test_unsupported_sheet_and_label_inputs(self):
        raw,settings = data()
        for altered in (b"not a PDF",b"%PDF-1.7\n",sheet(curve=True),measurement_files(raw,settings)["measured.pdf"],
                edit(raw,lambda p:p.__setitem__(NameObject("/UserUnit"),NumberObject(10))),
                edit(raw,lambda p:p.__setitem__(NameObject("/CropBox"),ArrayObject(map(NumberObject,(1,2,3,4)))))):
            with self.assertRaises(ValueError):
                pdf_vectors(altered)
        settings["pages"][0]["marks"][0]["subject"] = "=SUM(1)"
        files = measurement_files(raw,settings)
        self.assertEqual(rows(files,"measurements.csv")[0]["subject"],"'=SUM(1)")

    def test_determinism_and_new_output_only(self):
        raw,spec = data()
        before = deepcopy(spec)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"original.pdf").write_bytes(raw)
            (root/"review.json").write_text(json.dumps(spec))
            source,trial = str(root/"original.pdf"),str(root/"review.json")
            self.assertEqual(command(["pdf-vectors",source])["source_sha256"],sha256(raw).hexdigest())
            argv = ["pdf-measure",source,trial,str(root/"new")]
            self.assertEqual(command(argv)["marks"],2)
            with self.assertRaisesRegex(ValueError,"new exchange folder"):
                command(argv)
            check = command(["audit-measures",source,trial,str(root/"new/measured.pdf")])
            self.assertEqual(check["unchanged"],2)
            expected = {p.name:p.read_bytes() for p in (root/"new").iterdir()}
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertTrue(all(item==expected for item in pool.map(lambda _:measurement_files(raw,spec),range(6))))
        self.assertEqual(before,spec)
