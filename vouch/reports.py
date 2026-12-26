"""Office derivatives and an editable report. All text comes from a saved study."""
import csv
from .typography import BODY, TITLE
from .intake import cited_sheets, chosen_mark
from io import BytesIO,StringIO
import textwrap
from docx import Document
from openpyxl import Workbook
from reportlab.pdfgen.canvas import Canvas


def safe(v):
    if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')):
        return "'"+v
    return v


def tables(state,boq,programme):
    model=state['model']
    bill=[['Trade','Measure','Unit','Measured','Order','Unit rate','Line cost','Labour hours','Plant hours']]
    parts=[['Measure','Element','Quantity','Parameters','Sheets']]
    for row in boq['rows']:
        bill.append([row.get(k) for k in ('trade','label','unit','quantity','order_quantity','rate','cost','labour_h','plant_h')])
        for part in row['parts']:
            sheets=cited_sheets(state['intake'],part['sources'])
            parts.append([row['metric'],part['id'],part['quantity'],', '.join(part['sources']),', '.join(sorted(sheets))])
    bill.extend([['Priced subtotal',boq['currency'],None,None,None,None,boq['priced_subtotal']],
                 ['Measured scope total',boq['currency'],None,None,None,None,boq['total']],
                 ['Rate basis',boq['basis'] or 'No rates supplied'],['Scope',boq['scope']]])
    register=[['Sheet','Revision','Type','Scale denominator','Status','Page','SHA-256','Source']]
    for doc in state['intake']['documents']:
        register.append([doc[k] for k in ('sheet','revision','kind','scale','state','page','hash','method')])
    tasks=[['ID','Activity','Zone','Crew','Start','End','Shifts','Float','Links','Parts','Measured','Measure','Daily output','Critical','Calendar source']]
    for task in programme['tasks']:
        tasks.append([task.get(k) for k in ('id','title','zone','crew','start','end','duration','float_days')]+
                     [', '.join(task.get('links',task['after'])),', '.join(task['parts']),task['quantity'],task['metric'],
                      task.get('per_day'),task.get('critical'),(programme['calendar'] or {}).get('source')])
    items=[['Element','Category','Material','Parent','Origin (m)','Local size (m)','Representation']]
    for e in model['elements']:
        items.append([e['id'],e['type'],e['material'],e.get('parent'),str(e['origin']),str(e['size']),
                      e.get('representation','extrusion')])
    facts=[['Parameter','Current SI or degrees','Extracted','Method','Sheet','Page','Source mark','Source geometry','Decision','Reason']]
    for k,values in sorted(state['intake']['facts'].items()):
        for v in values:
            decision=state['intake']['decisions'].get(k)
            selected=decision and chosen_mark(state['intake'],k) is v
            facts.append([k,model['params'].get(k),v['value'],v['method'],v['sheet'],v['page'],v['text'],
                          str(v.get('box',v.get('points',v.get('x')))),
                          'Selected' if selected else ('Other evidence' if decision else ''),
                          decision['reason'] if selected else ''])
    for field,item in state.get('citations',{}).items():
        facts.append([field,model['params'][field],item['value'],item['method'],item['name'],item['location'],
                      item['text'],str(item.get('box','')),'Tender decision',item['reason']])
    return {'Bill':bill,'Components':parts,'Sources':register,'Programme':tasks,'Elements':items,'Evidence':facts}


def tabular_files(data):
    wb=Workbook()
    wb.remove(wb.active)
    files={}
    for title,rows in data.items():
        text=StringIO()
        writer=csv.writer(text)
        sheet=wb.create_sheet(title)
        for row in rows:
            clean=[safe(x) for x in row]
            sheet.append(clean)
            writer.writerow(clean)
        sheet.freeze_panes='B2'
        sheet.auto_filter.ref=sheet.dimensions
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width=min(55,max(len(str(c.value or '')) for c in col)+4)
        files[title.lower()+'.csv']=text.getvalue().encode()
    stream=BytesIO()
    wb.save(stream)
    files['schedules.xlsx']=stream.getvalue()
    return files


def report_sections(state,boq,programme,delta):
    m=state['model']
    p=m['params']
    a=m['analysis']
    yield 'Basis',[
        f"Project {state['project_id']} / revision {state['rev']} / {state['action']}.",
        'Review only. A qualified engineer must verify all safety-critical inputs and results before use.',
        f"{len(m['frames'])} frames and {len(m['elements'])} physical elements. See sources.csv and evidence.csv.",
        'Analytical axes, display envelopes and measured quantities are separate representations.',
        *m['warnings']]
    if state.get('tender_pack'):
        pack=state['tender_pack']
        yield 'Original tender selection',[
            f"{pack['title']} / {pack['id']}",
            f"{len(pack['selected'])} PDFs selected. {pack['excluded']} other files excluded from the model.",
            'Check all other pack evidence separately. Different values detected for '+
            (', '.join(pack['conflicts']) or 'no recognised fields')+'.']
    if state.get('citations'):
        yield 'Tender decisions',[
            f"{key} from {item['name']} / {item['location']} ({item['text']}). Reason: {item['reason']}"
            for key,item in sorted(state['citations'].items())]
    if state['intake']['decisions']:
        lines=[]
        for key,choice in sorted(state['intake']['decisions'].items()):
            mark=chosen_mark(state['intake'],key)
            lines.append(f"{key} from {mark['sheet']} rev {mark['revision']} page {mark['page']} "
                         f"({mark['text']}). Reason: {choice['reason']}")
            if key in state['edits']:
                lines.append(f"Design edit overrides the source value with {state['edits'][key]} (SI or degrees).")
        yield 'Source decisions',lines
    yield 'Geometry and quantity checks',[
        f"Uniform slab area = {p['length']:g} m x {p['width']:g} m = {m['totals']['slab_m2']:g} m2.",
        f"Slab volume = area x {p['thickness']:g} m = {m['totals']['slab_m3']:g} m3.",
        *[f"{k} = {v:.8g}" for k,v in sorted(m['totals'].items()) if not k.startswith('slab_')]]
    yield 'Portal calculation',[
        a['scope'], 'Status '+a['status']+'.',
        *['Missing '+k for k in a['missing']], *a['issues'],
        *[f"{k} = {v}" for k,v in sorted(a['inputs'].items())],
        *[f"{k} = {v:.9g}" for k,v in sorted(a.get('summary',{}).items())],
        'Wind blocked. '+a['wind']['reason'],
        'See analysis.json for nodes, supports, member forces, displacements and equilibrium. No compliance claim.']
    yield 'Estimate',[
        boq['basis'] or 'Rates unavailable. No price assumed.',boq['scope'],
        *[f"{r['label']}   {r['quantity']:.5f} {r['unit']}   "+
          (f"{boq['currency']} {r['cost']:.2f}" if r['cost'] is not None else 'unpriced') for r in boq['rows']],
        f"Measured total {boq['currency']} {boq['total']}" if boq['total'] is not None else 'Incomplete rate coverage.']
    yield 'Construction sequence',[
        programme['warning'], (programme['calendar'] or {}).get('source','No project calendar source supplied.'),
        *[f"{t['id']}   {t['title']}   "+(f"{t['crew']}   {t['start']} to {t['end']}"
           if programme['dated'] else 'no productivity or calendar') for t in programme['tasks']]]
    yield 'Changes from previous snapshot',delta or ['No previous snapshot.']


def report_files(sections, *, title='Technical study', logo=None):
    stream=BytesIO()
    doc=Document()
    for style in ('Normal', 'Title', 'Heading 1'):
        doc.styles[style].font.name = 'Inter'
    pdf=Canvas(stream,pagesize=(595,842),invariant=1)
    pdf.setTitle('Vouch | '+title)
    if logo:
        from docx.shared import Pt
        doc.sections[0].header.paragraphs[0].add_run().add_picture(str(logo),width=Pt(24))
    doc.add_heading('Vouch   /   '+title,0)
    if title!='Technical study':
        doc.sections[0].footer.paragraphs[0].text='Unissued   /   Independent engineering review required'
    def page():
        pdf.setFont(TITLE,13)
        if logo:
            pdf.drawImage(str(logo),44,787,width=24,height=24,mask='auto')
        pdf.drawString(78 if logo else 44,794,'VOUCH     /     '+title.upper())
        pdf.setFont(BODY,9)
        pdf.drawString(44,36,'Unissued   /   Independent engineering review required')
        pdf.drawRightString(550,36,str(pdf.getPageNumber()))
        return 752
    y=page()
    for heading,lines in sections:
        if y<125:
            pdf.showPage()
            y=page()
        doc.add_heading(heading,1)
        pdf.setFont(TITLE,12)
        pdf.drawString(44,y,heading)
        y-=20
        for line in lines:
            doc.add_paragraph(str(line))
            # Escape unsupported glyphs in the PDF font. DOCX retains the original.
            printable = str(line).encode('cp1252','backslashreplace').decode('cp1252')
            for part in textwrap.wrap(printable,85):
                while part:
                    if y<60:
                        pdf.showPage()
                        y=page()
                    n = len(part)
                    while pdf.stringWidth(part[:n],BODY,10)>506:
                        n-=1
                    pdf.setFont(BODY,10)
                    pdf.drawString(44,y,part[:n])
                    y-=14
                    part=part[n:]
        y-=12
    pdf.save()
    editable=BytesIO()
    doc.save(editable)
    return {'report.pdf':stream.getvalue(),'report.docx':editable.getvalue()}
