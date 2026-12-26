"""One horizontal temporary platform with explicit bays, levels and open ends."""
from itertools import accumulate,pairwise
from math import hypot

from ._exchange_geometry import cross,vector
from ._ifc_import import import_ifc
from ._stock_common import _keys,_microns,_text
from ._temporary_geometry import System,attach_stock,neg
from ._temporary_stock import Requirement,inventory

_ROLES = ("standard","ledger","transom","deck","guard","toe","brace")
_UP = (0.,0.,1.)


def _span(value):
    return _microns(value)/1000


def _values(values,name,limit,*,ascending=False):
    if not isinstance(values,list) or not 1<=len(values)<=limit:
        raise ValueError(f"Supply one to {limit} {name}")
    nums = [_span(v) for v in values]
    if ascending and any(b<=a for a,b in pairwise(nums)):
        raise ValueError(f"Supply increasing {name}")
    return nums


def _openings(items,levels):
    if not isinstance(items,list) or len(items)>len(levels)*2:
        raise ValueError("List the open ends by level")
    endpoints = set()
    for item in items:
        _keys(item,"level","end")
        i,side = item["level"],item["end"]
        if (type(i) is not int or not 1<=i<=len(levels) or side not in ("start","finish") or (i,side) in endpoints):
            raise ValueError("Each open end needs a distinct level and start or finish")
        endpoints.add((i,side))
    return endpoints


class Platform:
    def __init__(self,system,trial):
        self.system = system
        _keys(trial["members"],*_ROLES)
        members = {k:Requirement.read(k,v,system.lots) for k,v in trial["members"].items()}
        self.standard,self.ledger,self.transom,self.board,self.guard,self.toe,self.brace = [members[k] for k in _ROLES]
        self.bays = _values(trial["bays_mm"],"bay spans",48)
        self.chain = list(accumulate(self.bays,initial=0.))
        self.levels = _values(trial["levels_mm"],"platform levels",12,ascending=True)
        self.guards = _values(trial["guard_heights_mm"],"guard heights",12,ascending=True)
        self.top = _span(trial["height_mm"])
        self.count = trial["boards_across"]
        if type(self.count) is not int or not 1<=self.count<=64:
            raise ValueError("Supply a board count from one to 64")
        self.width = self.count*self.board.width
        if max(self.width,self.chain[-1])>100000:
            raise ValueError("Choose a platform within 100 m in either plan direction")
        self.ends = _openings(trial["open_ends"],self.levels)
        self.edges = []
        self.posts = {}
        self._bounds()

    def _bounds(self):
        post = self.standard
        if min(self.bays)<=post.width or self.transom.width>post.width:
            raise ValueError("Check the bay spans and the widths of transoms and standards")
        if (self.ledger.width>post.depth or max(self.guard.width,self.toe.width)>min(post.width,post.depth)):
            raise ValueError("A longitudinal or end member exceeds the standard width")
        previous = 0.
        for height in self.levels:
            beam = height-self.board.depth-self.transom.depth/2
            if beam-max(self.transom.depth,self.ledger.depth)/2<previous-1.e-9:
                raise ValueError("Platform levels overlap or extend below the standards")
            previous = height+self.toe.depth
            for axis in self.guards:
                if height+axis-self.guard.depth/2<previous-1.e-9:
                    raise ValueError("The guards and toe boards overlap")
                previous = height+axis+self.guard.depth/2
        if previous>self.top+1.e-9:
            raise ValueError("A guard extends above the standards")

    def _sides(self):
        d = self.standard.depth
        return (("low",-d/2),("high",self.width+d/2))

    def _posts(self):
        member = self.standard
        for i,x in enumerate(self.chain):
            for side,y in self._sides():
                self.posts[i,side] = self.system.add(member,(x,y,0),(x,y,self.top),
                    (x-member.width/2,y-member.depth/2,0),(member.width,member.depth,self.top))

    def _cross(self,i,member,z):
        x = self.chain[i]
        return self.system.add(member,(x,0,z),(x,self.width,z),(x-member.width/2,0,z-member.depth/2),
                               (member.width,self.width,member.depth),
                               contacts=[self.posts[i,"low"],self.posts[i,"high"]])

    def _long(self,i,member,z):
        x = self.chain[i]+self.standard.width/2
        s = self.bays[i]-self.standard.width
        for side,y in self._sides():
            self.system.add(member,(x,y,z),(x+s,y,z),(x,y-member.width/2,z-member.depth/2),
                            (s,member.width,member.depth),contacts=[self.posts[i,side],self.posts[i+1,side]])

    def _level(self,level,height):
        b = self.board
        z = height-b.depth-self.transom.depth/2
        crosspieces = [self._cross(i,self.transom,z) for i in range(len(self.chain))]
        periphery = [(self.toe,height+self.toe.depth/2),*((self.guard,height+v) for v in self.guards)]
        for i,s in enumerate(self.bays):
            self._long(i,self.ledger,z)
            x = self.chain[i]
            for j in range(self.count):
                y = j*b.width
                line = (y+b.width/2,height-b.depth/2)
                self.system.add(b,(x,*line),(x+s,*line),(x,y,height-b.depth),(s,b.width,b.depth),
                                contacts=crosspieces[i:i+2])
            for member,axis in periphery:
                self._long(i,member,axis)
        for name,i in (("start",0),("finish",len(self.bays))):
            opened = (level,name) in self.ends
            parts = [] if opened else [self._cross(i,member,axis) for member,axis in periphery]
            self.edges.append(dict(level=level,end=name,open=opened,edge_members=parts))

    def _diagonals(self,settings):
        if not isinstance(settings,list) or len(settings)>256:
            raise ValueError("List at most 256 diagonal positions")
        u,v,z = self.system.axes
        b,d = self.brace,self.standard.depth
        for item in settings:
            _keys(item,"bay","side","start_mm","finish_mm")
            num,side = item["bay"],item["side"]
            if type(num) is not int or not 1<=num<=len(self.bays) or side not in ("low","high"):
                raise ValueError("Use a bay number from one and the low or high local Y side")
            a,f = _span(item["start_mm"]),_span(item["finish_mm"])
            i = num-1
            span = self.bays[i]
            cut = b.depth*hypot(span,f-a)/span
            if a==f or min(a,f)<cut/2 or max(a,f)+cut/2>self.top:
                raise ValueError("Use inclined braces with both ends within the standard height")
            y = -d if side=="low" else self.width+d+b.width
            x = self.chain[i]
            baseline = min(a,f)-cut/2
            start,finish = (x,y-b.width/2,a),(x+span,y-b.width/2,f)
            p,q = a-min(a,f),f-min(a,f)
            self.system.add(b,start,finish,(x,y,baseline),(span,abs(a-f)+cut,b.width),
                            axes=(u,z,neg(v)),profile=[(0,p),(span,q),(span,q+cut),(0,p+cut)],
                            contacts=[self.posts[i,side],self.posts[i+1,side]])

    def generate(self,braces):
        self._posts()
        for level,height in enumerate(self.levels,1):
            self._level(level,height)
        self._diagonals(braces)
        return dict(self.system.summary(),platform_levels_mm=self.levels,bays_mm=self.bays,
                    width_mm=self.width,length_mm=self.chain[-1],edge_register=self.edges,
                    deck_area_m2=self.chain[-1]*self.width*len(self.levels)/1.e6)


def prepare_platform(source,settings):
    _keys(settings,"source_sha256","source","revision","created_at","author","system","inventory","routes")
    model = import_ifc(source)
    if model["warnings"] or any(k in model for k in ("alignments","axis_members","terrains","facilities")):
        raise ValueError("Supply a physical IFC4 building study without external schedule or analysis links")
    if settings["source_sha256"]!=model["source_sha256"]:
        raise ValueError("The platform study requires a different source digest")
    trial = settings["system"]
    _keys(trial,"id","host","source","origin_m","x_axis","bays_mm","levels_mm","height_mm","boards_across",
          "guard_heights_mm","open_ends","braces","members")
    source_item = _text(trial["host"])
    host = next((x for x in model["elements"] if x["id"]==source_item),None)
    if host is None or host["type"]=="space":
        raise ValueError("The reference product must be a physical element in the source IFC")
    x = vector(trial["x_axis"])
    if x[2]!=0:
        raise ValueError("Use a horizontal direction for the deck axis")
    parts = []
    lots = inventory(settings["inventory"])
    group = System(model,parts,lots,trial,host,vector(trial["origin_m"]),(x,cross(_UP,x),_UP),
                   "Temporary access platform")
    platform = Platform(group,trial)
    system = platform.generate(trial["braces"])
    supply = attach_stock(model,parts,lots)
    report = dict(kind="platform",parts=parts,systems=[system],source_sha256=model["source_sha256"],**supply)
    return model,report,platform
