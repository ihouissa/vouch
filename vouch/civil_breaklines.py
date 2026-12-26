"""Preserve measured survey lines as constrained Delaunay edges.

All orientation and circle tests run on the exact input XY lattice. No point
is moved, dropped or added. Supplied triangulations remain authoritative.
"""
from __future__ import annotations

from collections import defaultdict, deque
from math import dist, fsum

from ._dxf import dxf
from .civil_geometry import (EPS, area, assert_area, bounds, count, cross, label, mapping,
                             named, on_segment, pairs, require, sequence, xyz)
from .civil_terrain import Index, MAX_CLOUD, _circle, _integer_xy


def _edge(i,j):
    return (i,j) if i<j else (j,i)


def _expanded(a,b,points,xy,index):
    """Insert compatible measured collinear vertices in their original order."""
    left,right=points[a],points[b]
    require(dist(left[:2],right[:2])>EPS,"Repeated or coincident breakline controls")
    mid=[]
    for k in index.candidates(bounds([left,right])):
        if k==a or k==b or not on_segment(left[:2],right[:2],points[k][:2]):
            continue
        require(cross(xy[a],xy[b],xy[k])==0,
                "Point too close to a breakline. Resolve plan precision or specify it as a vertex")
        dx,dy=xy[b][0]-xy[a][0],xy[b][1]-xy[a][1]
        dot=(xy[k][0]-xy[a][0])*dx+(xy[k][1]-xy[a][1])*dy
        fraction=dot/(dx*dx+dy*dy)
        require(0<fraction<1,"Unresolved breakline endpoint")
        z=left[2]+fraction*(right[2]-left[2])
        require(abs(z-points[k][2])<=1e-7,
                "An intermediate survey height conflicts with the breakline. Supply a grade break")
        mid.append((dot,k))
    return [k for _,k in sorted(mid)]+[b]


def _constraints(raw,points,xy,remap):
    index=Index([(*p[:2],*p[:2]) for p in points])
    lookup={p:i for i,p in enumerate(points)}
    edges=set()
    traces=[]
    candidates=0
    for key,item in named(raw,"breaklines",1000):
        mapping(item,"breakline","id source indices xyz_m")
        source=label(item.get("source"),"breakline source")
        require(("indices" in item)!=("xyz_m" in item),"Supply indices or xyz_m for each breakline")
        if "indices" in item:
            ids=[remap[count(i,"breakline point index",0,len(remap)-1)] for i in
                 sequence(item["indices"],"breakline point indices",2,MAX_CLOUD)]
        else:
            controls=[xyz(p,"breakline point") for p in
                      sequence(item["xyz_m"],"breakline coordinates",2,MAX_CLOUD)]
            require(all(p in lookup for p in controls),"Breakline coordinates must match surveyed points")
            ids=[lookup[p] for p in controls]
        candidates+=len(ids)-1
        require(candidates<=MAX_CLOUD,"Reduce the number of breakline segments")
        path=[ids[0]]
        for a,b in zip(ids,ids[1:]):
            path.extend(_expanded(a,b,points,xy,index))
        require(len(set(path))==len(path)-(path[0]==path[-1]),
                "Split repeated breakline junctions into separate lines")
        for a,b in zip(path,path[1:]):
            edge=_edge(a,b)
            require(edge not in edges,"Duplicate or overlapping breakline edge")
            edges.add(edge)
        vertices=[points[k] for k in path]
        run=fsum(dist(a[:2],b[:2]) for a,b in zip(vertices,vertices[1:]))
        length=fsum(dist(a,b) for a,b in zip(vertices,vertices[1:]))
        traces.append(dict(id=key,source=source,indices=path,xyz_m=[list(v) for v in vertices],
                           inserted_existing=len(path)-len(ids),plan_m=run,length_m=length))
    require(edges,"Supply a measured breakline")
    return traces,edges


class _Network:
    def __init__(self,vertices,faces):
        self.xy=vertices
        self.edges=defaultdict(set)
        self.incident=defaultdict(set)
        self.faces=set()
        self.locked=set()
        self.recovered=self.optimised=self.visits=0
        for face in faces:
            self._add(face)

    def _visit(self):
        self.visits+=1
        require(self.visits<=2_000_000,"Breakline recovery reached its work limit. Crop the survey")

    def _add(self,face):
        f=tuple(sorted(face))
        require(f not in self.faces,"Repeated triangle in constrained surface")
        self.faces.add(f)
        for i,v in enumerate(f):
            self.incident[v].add(f)
            self.edges[_edge(f[i-1],f[i-2])].add(v)

    def _remove(self,face):
        f=tuple(sorted(face))
        self.faces.remove(f)
        for i,v in enumerate(f):
            self.incident[v].remove(f)
            e=_edge(f[i-1],f[i-2])
            self.edges[e].remove(v)
            if not self.edges[e]:
                del self.edges[e]

    def _crosses(self,e,other):
        a,b=(self.xy[i] for i in e)
        c,d=(self.xy[i] for i in other)
        return cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0

    def _walk(self,target):
        """Advance across the faces intersected by a single open segment."""
        u,v=target
        edge=None
        for face in sorted(self.incident[u]):
            other=tuple(i for i in face if i!=u)
            if self._crosses(other,target):
                edge=other
                break
        require(edge is not None,"Cannot locate a breakline path through terrain")
        previous=u
        while True:
            self._visit()
            require(edge not in self.locked,"Crossing breaklines require a shared measured point")
            yield edge
            adjoining=self.edges[edge]-{previous}
            require(len(adjoining)==1,"Breakline leaves the surveyed area")
            current=next(iter(adjoining))
            if current==v:
                break
            a,b=edge
            if self._crosses((a,current),target):
                previous,edge=b,_edge(a,current)
            else:
                require(self._crosses((b,current),target),"Breakline crosses an undeclared vertex")
                previous,edge=a,_edge(b,current)

    def _flip(self,edge,diagonal):
        a,b=edge
        c,d=diagonal
        require(diagonal not in self.edges,"Overlapping edge during breakline recovery")
        self._remove((a,b,c))
        self._remove((a,b,d))
        self._add((c,d,a))
        self._add((c,d,b))

    def recover(self,target):
        if target not in self.edges:
            queue=deque(self._walk(target))
            deferred=0
            while queue:
                self._visit()
                edge=queue.popleft()
                diagonal=tuple(sorted(self.edges[edge]))
                require(len(diagonal)==2,"Non-manifold edge during breakline recovery")
                if not self._crosses(edge,diagonal):
                    deferred+=1
                    require(deferred<=len(queue),"No convex swap available for this breakline")
                    queue.append(edge)
                    continue
                deferred=0
                self._flip(edge,diagonal)
                self.recovered+=1
                if self._crosses(diagonal,target):
                    queue.append(diagonal)
            require(target in self.edges,"Failed to recover a measured breakline")
        self.locked.add(target)

    def _illegal(self,edge,diagonal):
        a,b=edge
        c,d=diagonal
        _,scale,x,y,r2=_circle(self.xy,(a,b,c))
        px,py=self.xy[d]
        return (px*scale-x)**2+(py*scale-y)**2<r2

    def optimise(self):
        """Legalise non-constrained diagonals, keeping cocircular ties stable."""
        queue=deque(sorted(self.edges))
        while queue:
            self._visit()
            edge=queue.popleft()
            if edge in self.locked or len(self.edges.get(edge,()))!=2:
                continue
            diagonal=tuple(sorted(self.edges[edge]))
            if self._crosses(edge,diagonal) and self._illegal(edge,diagonal):
                self._flip(edge,diagonal)
                self.optimised+=1
                queue.extend(_edge(a,c) for a in edge for c in diagonal)
        require(self.locked<=self.edges.keys(),"Lost a constrained edge")
        for edge,adj in self.edges.items():
            require(len(adj)<=2,"Non-manifold constrained edge")
            if len(adj)==2 and edge not in self.locked:
                diagonal=tuple(adj)
                require(not self._crosses(edge,diagonal) or not self._illegal(edge,diagonal),
                        "Unresolved local Delaunay test")


def constrain(points,faces,remap,raw,explicit):
    require(explicit or len(points)<=MAX_CLOUD,
            f"Crop to {MAX_CLOUD} observations before constrained triangulation")
    vertices=_integer_xy(points)
    lines,required=_constraints(raw,points,vertices,remap)
    existing={_edge(a,b) for f in faces for a,b in pairs(f)}
    stats=dict(lines=lines,segments=len(required),already_present=len(existing&required),
               recovery_swaps=0,delaunay_swaps=0)
    if explicit:
        require(required<=existing,"Supplied TIN omits a breakline edge. Reconcile the faces first")
        return faces,stats
    mesh=_Network(vertices,faces)
    for edge in sorted(required):
        mesh.recover(edge)
    mesh.optimise()
    result=sorted(mesh.faces)
    require(len(result)==len(faces),"Breakline recovery changed the number of triangles")
    def coverage(items):
        return fsum(abs(area([points[k] for k in f])) for f in items)
    assert_area(coverage(faces),coverage(result),"Constrained TIN")
    stats.update(recovery_swaps=mesh.recovered,delaunay_swaps=mesh.optimised)
    return result,stats


def breakline_dxf(lines):
    layers={line["id"]:f"LINE_{i:04d}" for i,line in enumerate(lines,1)}
    parts=[]
    for line in lines:
        vertices=line["xyz_m"]
        parts.extend(("LINE",layers[line["id"]],[a,b]) for a,b in zip(vertices,vertices[1:]))
    return dxf(layers.values(),len(parts),parts),layers


def _chain(edges):
    """Order an undirected LINE set without guessing the path at a branch."""
    graph=defaultdict(set)
    for a,b in edges:
        require(a!=b and a not in graph[b],"Coincident or duplicate DXF breakline segment")
        graph[a].add(b)
        graph[b].add(a)
    require(all(len(v)<=2 for v in graph.values()),"Use a separate DXF layer for each branch")
    ends=[key for key,values in graph.items() if len(values)==1]
    require(len(ends) in (0,2),"Split disconnected DXF breaklines across layers")
    order=[ends[0] if ends else edges[0][0]]
    while graph[order[-1]]:
        a=order[-1]
        b=edges[0][1] if len(order)==1 and not ends else next(iter(graph[a]))
        order.append(b)
        graph[a].remove(b)
        graph[b].remove(a)
    require(len(order)==len(edges)+1,"Use one connected DXF breakline on each layer")
    return order


def match_dxf(data,survey,spec):
    """Pair vertices to unique measured XYZ values within a declared tolerance."""
    from ._dxf import read_dxf
    from .civil_terrain import _grid
    from .civil_geometry import CivilError,number
    mapping(spec,"breakline DXF","file format source match_tolerance_m layers")
    require(spec.get("format")=="dxf","Supply a DXF breakline companion")
    source=label(spec.get("source"),"breakline DXF source",512)
    tol=number(spec.get("match_tolerance_m"),"match_tolerance_m",0.,1e-4)
    names=mapping(spec.get("layers",{}),"breakline layers")
    if "grid" in survey:
        points=_grid(survey["grid"])[0]
    else:
        points=[xyz(p) for p in sequence(survey.get("points"),"survey",3,100000)]
    index=Index([(*p[:2],*p[:2]) for p in points])
    try:
        raw=read_dxf(data,require_z=True)
    except (ValueError,TypeError,OverflowError) as exc:
        raise CivilError(f"Invalid breakline DXF. {exc}") from exc
    records=raw["entities"]
    require(0<len(records)<=MAX_CLOUD,"Crop DXF breaklines to the survey")
    layers=defaultdict(list)
    worst=0.
    for row in records:
        require(row["type"]=="LINE","Companion DXF must contain only model-space LINE entities")
        ends=[]
        for p in row["points"]:
            x,y,z=xyz(p,"line endpoint")
            matches={points[i]:i for i in index.candidates((x-tol,y-tol,x+tol,y+tol))
                     if dist(points[i],(x,y,z))<=tol}
            require(len(matches)==1,"Each DXF endpoint must match one measured XYZ within the tolerance")
            vertex,k=next(iter(matches.items()))
            ends.append(k)
            worst=max(worst,dist(vertex,(x,y,z)))
        layers[row["layer"]].append(ends)
    require(not names or names.keys()==layers.keys(),"Breakline layer names must match the complete DXF")
    lines=[dict(id=label(names.get(k,k),"breakline layer",100),source=source,indices=_chain(v))
           for k,v in sorted(layers.items())]
    return lines,dict(sha256=raw["source_sha256"],format="dxf",segments=len(records),
                      scale_to_m=raw["source_length_to_m"],layers=sorted(layers),
                      match_tolerance_m=tol,max_position_gap_m=worst)
