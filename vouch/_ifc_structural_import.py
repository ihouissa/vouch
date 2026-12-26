"""Read the supported IFC4 transverse study from topology and typed properties."""
from collections import defaultdict

from ._exchange_geometry import IDENTITY, number, solids
from ._ifc_import import _Reader, _one, _label
from ._ifc_structural import _DERIVED, _PLANE, _SECTIONS, _check_axis
from ._step_reader import Entity

_ZERO = (0.,0.,0.)


def _require(test,message):
    if not test:
        raise ValueError(message)


def _boolean(value):
    _require(isinstance(value,Entity) and value.name == "IFCBOOLEAN" and value.args in ((".F.",),(".T.",)),
             "Expected free or fixed support conditions")
    return value[0] == ".T."


class _Study(_Reader):
    def _units(self,additional=None):
        units = {}
        for ref in self.record(self.project[8],"IFCUNITASSIGNMENT")[0]:
            item = self.record(ref,"IFCSIUNIT","IFCDERIVEDUNIT")
            _require(item[1] not in units,"Duplicate analytical unit")
            units[item[1]] = ref
        for key,name in ((".FORCEUNIT.",".NEWTON."),(".LENGTHUNIT.",".METRE."),(".AREAUNIT.",".SQUARE_METRE.")):
            si = self.record(units.get(key),"IFCSIUNIT")
            _require(si[2] is None and si[3] == name,"Expected unscaled SI units")
        for key,expected in {**_DERIVED,**(additional or {})}.items():
            definition = self.record(units.get(key),"IFCDERIVEDUNIT")
            parts = [self.record(r,"IFCDERIVEDUNITELEMENT") for r in definition[0]]
            _require(len(parts)==len(expected) and {p[0]:p[1] for p in parts} ==
                     {units[unit]:n for unit,n in expected.items()},"Unexpected derived unit exponents")
        return units

    def _objects(self,kind,count):
        items = dict(self.step.entities(kind))
        _require(len(items)==count,f"Expected {count} {kind} records")
        for e in items.values():
            self._reserve_guid(e[0])
        return items

    def _topology(self,e,kind):
        _require(e[5] == self.shared,"Structural items need the shared placement")
        definition = self.record(e[6],"IFCPRODUCTDEFINITIONSHAPE")
        rep = self.record(_one(definition[2],"Expected one topology"),"IFCTOPOLOGYREPRESENTATION")
        _require(self.context(rep[0]) == (_ZERO,IDENTITY),"Unexpected analytical world transform")
        _require((rep[1],rep[2]) == ("Reference",kind),"Expected reference topology")
        return _one(rep[3],"Expected one topological item")

    def _nodes(self,connections):
        vertices,labels,nodes,supports = {},{},{},{}
        for ref,e in connections.items():
            name = _label(e[2])
            vertex = self._topology(e,"Vertex")
            _require(name and name not in nodes and vertex not in vertices,"Repeated node or vertex")
            p = self.point(self.record(vertex,"IFCVERTEXPOINT")[0])
            _require(abs(p[0]-self.x)<=1e-8,"Node off the study plane")
            _require(e[8] is None,"Skew support axes are unsupported")
            if e[7] is not None:
                c = self.record(e[7],"IFCBOUNDARYNODECONDITION")
                _require(all(c[i] is None for i in (1,5,6)),"Unexpected out-of-plane support")
                supports[name] = [_boolean(c[i]) for i in (2,3,4)]
                _require(all(supports[name][:2]),"Expected restrained base translations")
            vertices[vertex] = ref
            labels[ref] = name
            nodes[name] = list(p[1:])
        _require(len(supports) == 2,"Expected two base conditions")
        return vertices,labels,nodes,supports

    def _properties(self):
        units = self._units()
        sections = {}
        for _,relation in self.step.entities("IFCRELDEFINESBYPROPERTIES"):
            group = self.record(relation[5])
            if group.name != "IFCPROPERTYSET" or group[2] != "Vouch_Section":
                continue
            props = [self.record(r,"IFCPROPERTYSINGLEVALUE") for r in group[4]]
            _require(len(props) == len(_SECTIONS),"Unexpected section fields")
            fields = {}
            for field,(label,measure,unit) in _SECTIONS.items():
                p = _one([v for v in props if v[0]==label],f"Expected one {label}")
                _require(isinstance(p[2],Entity) and p[2].name == measure and p[3] == units[unit],
                         f"Wrong analytical type or unit for {label}")
                value = number(p[2][0])
                _require(value>0,"Expected positive analytical section terms")
                fields[field] = value
            for ref in relation[4]:
                _require(ref not in sections,"Repeated section")
                sections[ref] = fields
        return sections

    def _actions(self,actions):
        force,used = {},set()
        for _,relation in self.step.entities("IFCRELCONNECTSSTRUCTURALACTIVITY"):
            target,load = relation[4],relation[5]
            _require(load in actions and target not in force and load not in used,"Invalid action assignment")
            used.add(load)
            e = actions[load]
            _require(e[5]==self.shared and e[6] is None and e.args[8:] ==
                     (".GLOBAL_COORDS.",None,".TRUE_LENGTH.",".CONST."),"Expected uniform global true-length load")
            q = self.record(e[7],"IFCSTRUCTURALLOADLINEARFORCE")
            _require(all(q[k] is None for k in (1,2,4,5,6)),"Expected vertical line load only")
            value = number(q[3])
            _require(value<=0,"Expected downward load")
            force[target] = [0.,value]
        _require(len(force)==len(actions),"Unused action")
        return force

    def _study(self):
        physical = self.read(True)
        products = {b.element["ifc_source"]["record"]:b for b in solids(physical)}
        analysis_ref,analysis = next(iter(self._objects("IFCSTRUCTURALANALYSISMODEL",1).items()))
        self.shared = analysis[9]
        _require(self.placement(self.shared)==(_ZERO,IDENTITY),"Expected the project placement")
        origin,plane = self.axis(analysis[6])
        self.x = origin[0]
        _require(analysis[5]==".IN_PLANE_LOADING_2D." and plane == _PLANE and origin[1:] == (0.,0.),
                 "Expected a transverse in-plane model")
        frame = _label(analysis[2])
        nodes_in = self._objects("IFCSTRUCTURALPOINTCONNECTION",5)
        curves = self._objects("IFCSTRUCTURALCURVEMEMBER",4)
        actions = self._objects("IFCSTRUCTURALCURVEACTION",2)
        cases = self._objects("IFCSTRUCTURALLOADCASE",1)
        case_ref,case = next(iter(cases.items()))
        _require(analysis[7]==(case_ref,) and analysis[8] is None and case[5]==".LOAD_CASE." and case[8]==1.
                 and case[10]==_ZERO,"Expected one unfactored case and no self-weight or results")
        groups = list(self.step.entities("IFCRELASSIGNSTOGROUP"))
        expected = {analysis_ref:set(nodes_in)|set(curves),case_ref:set(actions)}
        _require(len(groups)==2 and {r[6]:set(r[4]) for _,r in groups} == expected,
                 "Check analytical group membership")
        vertices,labels,nodes,supports = self._nodes(nodes_in)
        sections = self._properties()
        _require(set(sections)==set(curves),"Section properties do not match members")
        force = self._actions(actions)
        ends = defaultdict(list)
        for _,r in self.step.entities("IFCRELCONNECTSSTRUCTURALMEMBER"):
            _require(r[4] in curves and r[5] in nodes_in and all(v is None for v in r.args[6:]),
                     "Unexpected release, offset or member endpoint")
            ends[r[4]].append(r[5])
        mapped = {}
        for _,r in self.step.entities("IFCRELASSIGNSTOPRODUCT"):
            member = _one(r[4],"Expected one analytical member per product")
            _require(member in curves and member not in mapped and r[6].id in products,"Unknown physical link")
            mapped[member] = r[6].id
        _require(len(mapped)==4 and set(mapped.values())==set(products),"Expected four distinct product links")
        members,links = {},{}
        for ref,e in curves.items():
            name = _label(e[2])
            _require(name and name not in members and e[7] == ".RIGID_JOINED_MEMBER." and
                     self.direction(e[8])==_PLANE[2],"Unexpected member identity, fixity or axis")
            edge = self.record(self._topology(e,"Edge"),"IFCEDGE")
            endpoints = [vertices[v] for v in edge.args]
            _require(len(set(endpoints))==2 and len(ends[ref])==2 and set(ends[ref])==set(endpoints),
                     "Topological edge differs from member endpoints")
            start,end = [labels[v] for v in endpoints]
            body = products[mapped[ref]]
            _require(body.element.get("parent")==frame,"Physical frame label mismatch")
            _check_axis(body,[(self.x,*nodes[start]),(self.x,*nodes[end])])
            member = dict(kind="frame",start=start,end=end,**sections[ref])
            if body.element["type"] == "rafter":
                _require(ref in force,"Missing rafter action")
                member["uniform"] = force.pop(ref)
            members[name] = member
            links[name] = body.id
        _require(not force,"Unexpected load target")
        return dict(frame_id=frame,frame_x_m=self.x,physical=physical,links=links,
                    input=dict(nodes=nodes,members=members,supports=supports,loads={}),
                    source_sha256=self.digest,review_required=True,issue_allowed=False)


def import_structural_ifc(data):
    """Return a plane solver input. No external instructions or analysis run."""
    try:
        return _Study(data)._study()
    except (TypeError,AttributeError,RecursionError,OverflowError,IndexError,KeyError) as error:
        raise ValueError(f"Invalid structural IFC: {error}") from error
