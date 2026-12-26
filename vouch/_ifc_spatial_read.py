"""Read one supported native IFC4 spatial case without executing a solver."""
from collections import defaultdict
from hashlib import sha256
import re

from ._exchange_geometry import IDENTITY,number,vector
from ._ifc_import import _one,_label
from ._ifc_spatial import (ACTION,COMMON,EXTRA_UNITS,FACTORS,FRAME,MEMBER_TYPES,REGULAR,SCOPE,
                           SECTION,SELECTION,SHEAR,TITLE,TRACE)
from ._ifc_spatial_geometry import check_geometry
from ._ifc_structural_import import _Study,_ZERO,_boolean,_require
from ._step_reader import Entity,Ref
from ._work_cost_data import label

_KINDS = {v:k for k,v in MEMBER_TYPES.items()}
_DOMAINS = {"IFCSTRUCTURALANALYSISMODEL","IFCSTRUCTURALLOADCASE","IFCSTRUCTURALPOINTCONNECTION",
            "IFCSTRUCTURALCURVEMEMBER","IFCSTRUCTURALPOINTACTION","IFCSTRUCTURALCURVEACTION",
            "IFCSTRUCTURALLOADLINEARFORCE","IFCSTRUCTURALLOADSINGLEFORCE"}


def _text(value):
    value = _label(value)
    _require(value.strip() and len(value)<=8192,"Expected a stated study source")
    return value


def _field(row,kind,unit=None):
    _require(len(row.args)==4 and row[3]==unit and isinstance(row[2],Entity)
             and row[2].name==kind and len(row[2].args)==1,"Wrong spatial property type or unit")
    value = row[2][0]
    return _text(value) if kind=="IFCTEXT" else number(value)


def _section(props,units,kind):
    props = dict(props)
    def quantities(table):
        terms = {}
        for field,(name,measure,unit) in table.items():
            value = _field(props.pop(name),measure,units[unit])
            _require(value>0,f"{name} must be positive")
            terms[field] = value
        return terms
    member = dict(kind=kind,**quantities(COMMON))
    if kind=="frame":
        member.update(quantities(FRAME))
        if "ShearAreaSource" in props:
            member["shear_areas_m2"] = dict(quantities(SHEAR),source=_field(props.pop("ShearAreaSource"),"IFCTEXT"))
    span = [_field(props.pop(k),"IFCRATIOMEASURE") for k in ("StartRatio","EndRatio")]
    _require(not props,"Unexpected spatial section properties")
    return member,span


class _Spatial(_Study):
    def _roots(self,kind,limit):
        rows = dict(self.step.entities(kind))
        _require(len(rows)<=limit,f"Too many {kind} records")
        for row in rows.values():
            self._reserve_guid(row[0])
        return rows

    def _condition(self,ref):
        entry = self.record(ref,"IFCBOUNDARYNODECONDITION")
        _require(len(entry.args)==7,"Expected three translations and three rotations")
        self.conditions.add(ref)
        return [_boolean(v) for v in entry.args[1:]]

    def _named(self,owners):
        fields = {}
        for _,rel in self.step.entities("IFCRELDEFINESBYPROPERTIES"):
            pset = self.record(rel[5])
            if not owners.intersection(rel[4]):
                _require(pset[2] not in (TRACE,SECTION,FACTORS),"Unexpected spatial property owner")
                continue
            key = _one(rel[4],"Expected one analytical property owner")
            _require(key not in fields and pset.name=="IFCPROPERTYSET" and pset[2] in (TRACE,SECTION,FACTORS),
                     "Unexpected or repeated analytical property set")
            self._reserve_guid(rel[0])
            self._reserve_guid(pset[0])
            props = [self.record(r,"IFCPROPERTYSINGLEVALUE") for r in pset[4]]
            table = {label(p[0]):p for p in props}
            _require(len(props)==len(table),"Duplicate spatial property field")
            fields[key] = (pset[2],table)
        return fields

    def _basis(self,fields,analysis,case_ref,case):
        group,props = fields.pop(analysis)
        _require(group==TRACE,"Missing spatial analysis basis")
        metadata = {k:_field(v,"IFCTEXT") for k,v in props.items()}
        for k in ("input_sha256","basis_sha256"):
            _require(re.fullmatch("[0-9a-f]{64}",metadata[k]),"Invalid spatial source digest")
        factors = {}
        if metadata["operation"]=="warehouse_space":
            _require(set(metadata)==set(REGULAR+SELECTION) and label(metadata["combination"])==case[2],
                     "Identify the selected spatial combination")
            group,props = fields.pop(case_ref)
            _require(group==FACTORS,"Expected explicit selected load factors")
            factors = {k:_field(v,"IFCREAL") for k,v in props.items()}
        else:
            _require(metadata["operation"]=="profile_frame" and set(metadata)==set(REGULAR)
                     and case[2]==ACTION,"Expected a spatial profile study")
        return metadata,factors

    def _frame(self):
        _require(self.step.schema=="IFC4","Expected a local IFC4 spatial frame")
        unsupported = {r.name for r in self.step.records.values()
                       if r.name.startswith("IFCSTRUCTURAL") and r.name not in _DOMAINS}
        _require(not unsupported,"Unsupported spatial action, load, result or structural member")
        physical = self.read(True)
        analysis_ref,analysis = next(iter(self._objects("IFCSTRUCTURALANALYSISMODEL",1).items()))
        case_ref,case = next(iter(self._objects("IFCSTRUCTURALLOADCASE",1).items()))
        _,building = _one(list(self.step.entities("IFCRELSERVICESBUILDINGS")),"Expected a building service link")
        owner = _one(building[5],"Expected a single physical building")
        _require(building[4]==analysis_ref and self.record(owner,"IFCBUILDING")[0]==physical["building"]["ifc_guid"],
                 "The spatial model does not serve the selected building")
        self._reserve_guid(building[0])
        self.shared = analysis[9]
        _require(analysis[2]==TITLE and analysis.args[5:9]==(".LOADING_3D.",None,(case_ref,),None)
                 and self.placement(self.shared)==(_ZERO,IDENTITY),"Expected a global 3D model without results")
        _require(case.args[5:]==(".LOAD_CASE.",".NOTDEFINED.",".NOTDEFINED.",1.,None,_ZERO),
                 "Expected one applied case with no implicit self-weight")
        nodes = self._roots("IFCSTRUCTURALPOINTCONNECTION",160)
        members = self._roots("IFCSTRUCTURALCURVEMEMBER",384)
        actions = self._roots("IFCSTRUCTURALPOINTACTION",len(nodes))|self._roots("IFCSTRUCTURALCURVEACTION",len(members))
        groups = {analysis_ref:nodes.keys()|members.keys()}
        if actions:
            groups[case_ref] = actions.keys()
        for _,rel in self.step.entities("IFCRELASSIGNSTOGROUP"):
            self._reserve_guid(rel[0])
            _require(len(rel[4])==len(set(rel[4])) and groups.pop(rel[6],None)==set(rel[4]),
                     "Incorrect analytical group membership")
        _require(not groups,"Missing analytical group")
        fields = self._named({analysis_ref,case_ref}|nodes.keys()|members.keys()|actions.keys())
        basis,factors = self._basis(fields,analysis_ref,case_ref,case)
        _require(fields.keys()==members.keys(),"Expected one property set per analytical segment")
        self.conditions = set()
        points,labels,vertices,supports = {},{},{},{}
        for ref,node in nodes.items():
            key = label(node[2])
            vertex = self._topology(node,"Vertex")
            _require(len(node.args)==9 and node[8] is None and vertex not in vertices and key not in points,
                     "Duplicate spatial node, vertex or skew support")
            points[key] = list(self.point(self.record(vertex,"IFCVERTEXPOINT")[0]))
            vertices[vertex] = ref
            labels[ref] = key
            if node[7] is not None:
                supports[key] = self._condition(node[7])
        _require(set(vertices)==dict(self.step.entities("IFCVERTEXPOINT")).keys(),"Unassigned spatial vertex")
        ends = self._ends(nodes,members)
        mapped = self._physical_links(physical,members)
        applied = self._applied(nodes,members,actions)
        loads = {labels[r]:applied.pop(r) for r in nodes if r in applied}
        curves,links = {},{}
        edges = set()
        units = self._units(EXTRA_UNITS)
        for ref,item in members.items():
            key = label(item[2])
            edge_ref = self._topology(item,"Edge")
            edge = self.record(edge_ref,"IFCEDGE")
            a,b = (vertices[v] for v in edge.args)
            _require(a!=b and {a,b}==ends[ref].keys() and key not in curves and edge_ref not in edges,
                     "Repeated or inconsistent curve topology")
            edges.add(edge_ref)
            group,props = fields[ref]
            _require(group==SECTION and item[7] in _KINDS,"Unsupported spatial section or member type")
            member,fraction = _section(props,units,_KINDS[item[7]])
            member.update(start=labels[a],end=labels[b])
            z = list(self.direction(item[8]))
            joints = [ends[ref][r] for r in (a,b)]
            if member["kind"]=="frame":
                member.update(reference_z=z,joints=joints)
                if ref in applied:
                    member["uniform"] = applied.pop(ref)
            else:
                _require(joints==["ball","ball"],"An axial bar must have free end rotations")
            curves[key] = member
            links[key] = dict(physical_id=mapped[ref],axis_z=z,fraction=fraction)
        _require(not applied,"Unexpected load on an axial member")
        _require(edges==dict(self.step.entities("IFCEDGE")).keys(),"Unassigned spatial edge")
        _require(self.conditions==dict(self.step.entities("IFCBOUNDARYNODECONDITION")).keys(),
                 "Unassigned boundary condition")
        data = dict(nodes=points,members=curves,supports=supports,loads=loads)
        check_geometry(physical,data,links)
        identities = dict(project=physical["ifc_project_guid"],analysis=analysis[0],case=case[0],
                          nodes={row[2]:row[0] for row in nodes.values()},members={row[2]:row[0] for row in members.values()},
                          products={p["id"]:p["ifc_guid"] for p in physical["elements"]})
        counts = dict(nodes=len(points),members=len(curves),products=len(physical["elements"]),supports=len(supports),
                      nodal_actions=len(loads),uniform_actions=len(actions)-len(loads),
                      axial_members=sum(m["kind"]=="truss" for m in curves.values()),
                      shear_members=sum("shear_areas_m2" in m for m in curves.values()))
        return dict(input=data,links=links,physical=physical,basis=basis,factors=factors,identities=identities,
                    source_sha256=self.digest,counts=counts,review_required=True,issue_allowed=False,scope=SCOPE)

    def _ends(self,nodes,members):
        ends = defaultdict(dict)
        for _,rel in self.step.entities("IFCRELCONNECTSSTRUCTURALMEMBER"):
            self._reserve_guid(rel[0])
            uid,node = rel[4],rel[5]
            _require(uid in members and node in nodes and node not in ends[uid] and rel.args[7:]==(None,None,None),
                     "Unexpected member connection, offset or additional end condition")
            flags = self._condition(rel[6])
            _require(all(flags[:3]) and len(set(flags[3:]))==1,"Expected a rigid or spherical end")
            ends[uid][node] = "rigid" if flags[-1] else "ball"
        return ends

    def _physical_links(self,model,members):
        products = {Ref(p["ifc_source"]["record"]):p["id"] for p in model["elements"]}
        mapped = {}
        for _,rel in self.step.entities("IFCRELASSIGNSTOPRODUCT"):
            self._reserve_guid(rel[0])
            ref = _one(rel[4],"Expected one analytical curve per product assignment")
            _require(ref in members and ref not in mapped and rel[6] in products and rel[2]=="Context",
                     "Missing or repeated physical product assignment")
            mapped[ref] = products[rel[6]]
        _require(mapped.keys()==members.keys(),"Expected one product reference per analytical curve")
        return mapped

    def _applied(self,nodes,members,actions):
        result,seen,values = {},set(),set()
        for _,rel in self.step.entities("IFCRELCONNECTSSTRUCTURALACTIVITY"):
            self._reserve_guid(rel[0])
            target,ref = rel[4],rel[5]
            _require(ref in actions and ref not in seen and target not in result,"Repeated or unknown action")
            seen.add(ref)
            action = actions[ref]
            point = action.name=="IFCSTRUCTURALPOINTACTION"
            owners = nodes if point else members
            shared = (".GLOBAL_COORDS.",None)
            suffix = shared if point else (*shared,".TRUE_LENGTH.",".CONST.")
            _require(target in owners and action[2]==owners[target][2] and action[5]==self.shared
                     and action[6] is None and action.args[8:]==suffix,"Mismatched global spatial action")
            record = self.record(action[7],"IFCSTRUCTURALLOADSINGLEFORCE" if point else "IFCSTRUCTURALLOADLINEARFORCE")
            values.add(action[7])
            _require(len(record.args)==7 and (point or record.args[4:]==(None,None,None)),
                     "Unexpected line moment or structural load component")
            row = list(vector(record.args[1:] if point else record.args[1:4],6 if point else 3))
            _require(any(row),"Expected nonzero applied action")
            result[target] = row
        expected = dict(self.step.entities("IFCSTRUCTURALLOADSINGLEFORCE","IFCSTRUCTURALLOADLINEARFORCE"))
        _require(seen==actions.keys() and values==expected.keys(),"Unassigned spatial action or force")
        return result


def read_spatial_ifc(data,*,expected_sha256=None):
    if not isinstance(data,bytes) or (expected_sha256 is not None and sha256(data).hexdigest()!=expected_sha256):
        raise ValueError("Received IFC does not match the spatial study digest")
    try:
        return _Spatial(data)._frame()
    except (KeyError,IndexError,TypeError,ArithmeticError,AttributeError,RecursionError) as error:
        raise ValueError("Incomplete spatial IFC records") from error
