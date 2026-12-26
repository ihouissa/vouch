"""Bounded eight-neighbour watershed and rainfall travel-time studies.

Full raster cells have a separate area basis from the centre-sample TIN.
The elevation adjustment is a routing assumption, never a terrain edit.
"""
from __future__ import annotations

from collections import Counter,deque
import csv
from heapq import heapify,heappop,heappush
from io import StringIO
from math import floor,fsum,hypot,inf

from ._dxf import dxf
from .civil_geometry import count,label,mapping,named,number,positive,require,sequence

# East, southeast, south, southwest, west, northwest, north and northeast.
_STEPS=((1,0),(1,-1),(0,-1),(-1,-1),(-1,0),(-1,1),(0,1),(1,1))


class Raster:
    def __init__(self,grid):
        self.width,self.height=grid["columns"],grid["rows"]
        self.x,self.y=grid["origin"]
        self.dx,self.dy=grid["spacing"]
        self.area=self.dx*self.dy
        self.n=self.width*self.height
        self.moves=[(i,j,hypot(i*self.dx,j*self.dy),2**k) for k,(i,j) in enumerate(_STEPS)]

    def cell(self,k):
        return [k%self.width,k//self.width]

    def position(self,k):
        i,j=self.cell(k)
        return self.x+i*self.dx,self.y+j*self.dy

    def neighbours(self,k):
        i,j=self.cell(k)
        for a,b,d,code in self.moves:
            if 0<=i+a<self.width and 0<=j+b<self.height:
                yield k+a+b*self.width,d,code

    def perimeter(self):
        w,h=self.width,self.height
        return ({i for i in range(w)}|{self.n-i-1 for i in range(w)}|
                {i*w for i in range(h)}|{(i+1)*w-1 for i in range(h)})


def _fill(grid,raw,exits):
    """Minimum spill level to any allowed exit by a priority flood."""
    height=[inf]*grid.n
    queue=[]
    for k in exits:
        height[k]=raw[k]
        queue.append((raw[k],k))
    heapify(queue)
    while queue:
        z,k=heappop(queue)
        for v,_,_ in grid.neighbours(k):
            if height[v]==inf:
                # All later predecessors have level >= z, so the first
                # arrival minimises the maximum elevation on a path to v.
                height[v]=max(raw[v],z)
                heappush(queue,(height[v],v))
    require(max(height)<inf,"Some cells cannot reach the declared outlets")
    return height


def _routes(grid,levels,exits):
    """Assign maximum downslope gradient, then shortest escape on flats."""
    target=[None]*grid.n
    direction=[0]*grid.n
    lengths=[0.]*grid.n
    distance=[inf]*grid.n
    queue=[]
    for k,z in enumerate(levels):
        best=0.
        if k not in exits:
            for v,d,code in grid.neighbours(k):
                slope=(z-levels[v])/d
                if slope>best:
                    best=slope
                    target[k],lengths[k],direction[k]=v,d,code
        if k in exits or best>0:
            distance[k]=0.
            queue.append((0.,k))
    free=len(queue)
    heapify(queue)
    while queue:
        d,k=heappop(queue)
        if d!=distance[k]:
            continue
        for v,length,code in grid.neighbours(k):
            if levels[k]==levels[v] and d+length<distance[v]:
                distance[v]=d+length
                target[v]=k
                direction[v]=code*16 if code<16 else code//16  # opposite direction
                lengths[v]=length
                heappush(queue,(distance[v],v))
    require(max(distance)<inf,"Flat cells have no graded outlet")
    return target,lengths,direction,grid.n-free


def _accumulate(grid,target,lengths,exits):
    incoming=[0]*grid.n
    cells=[1]*grid.n
    for v in target:
        if v is not None:
            incoming[v]+=1
    queue=deque(i for i,n in enumerate(incoming) if n==0)
    order=[]
    while queue:
        k=queue.popleft()
        order.append(k)
        v=target[k]
        if v is not None:
            cells[v]+=cells[k]
            incoming[v]-=1
            if incoming[v]==0:
                queue.append(v)
    require(len(order)==grid.n,"Cyclic watershed routing")
    require(sum(cells[k] for k in exits)==grid.n,"Drainage areas do not reconcile")
    terminal=list(range(grid.n))
    distance=[0.]*grid.n
    for k in reversed(order):
        v=target[k]
        if v is not None:
            terminal[k]=terminal[v]
            distance[k]=distance[v]+lengths[k]
    return cells,terminal,distance


def watershed(spec,terrain):
    mapping(spec,"watershed","source boundary outlets max_raise_m stream_area_m2")
    require(terrain is not None and terrain.grid is not None,"Watershed requires a complete regular survey grid")
    require(terrain.breaklines is None,
            "Eight-neighbour routing does not enforce TIN breaklines. Supply a conditioned raster")
    grid=Raster(terrain.grid)
    source=label(spec.get("source"),"watershed source")
    boundary=spec.get("boundary")
    require(boundary in ("outlets_only","perimeter"),"Choose outlets_only or perimeter")
    max_raise=number(spec.get("max_raise_m"),"max_raise_m",0,24000)
    threshold=positive(spec.get("stream_area_m2"),"stream_area_m2",1e16)
    locations={}
    details={}
    for i,(key,row) in enumerate(named(spec.get("outlets"),"outlets",128),1):
        mapping(row,"outlet","id source cell")
        x,y=sequence(row.get("cell"),"outlet cell",2,2)
        k=count(y,"outlet row",0,grid.height-1)*grid.width+count(x,"outlet column",0,grid.width-1)
        require(k not in locations,"Duplicate outlet cell")
        locations[k]=i
        details[key]=dict(code=i,index=k,cell=[x,y],source=label(row.get("source"),"outlet source"),
                          xyz_m=list(terrain.points[k]))
    require(locations,"Supply an explicit outlet")
    exits=set(locations)
    if boundary=="perimeter":
        exits.update(grid.perimeter())
    raw=[p[2] for p in terrain.points]
    levels=_fill(grid,raw,exits)
    target,lengths,direction,flats=_routes(grid,levels,exits)
    cells,terminal,distance=_accumulate(grid,target,lengths,exits)
    codes=[locations.get(k,0) for k in terminal]
    assigned={i:[] for i in locations.values()}
    for k,code in enumerate(codes):
        if code:
            assigned[code].append(k)
    for row in details.values():
        members=assigned[row["code"]]
        start=max(members,key=lambda k:distance[k])
        count_cells=cells[row["index"]]
        require(len(members)==count_cells,"Outlet accumulation disagrees with routed cells")
        path=[start]
        while target[path[-1]] is not None:
            path.append(target[path[-1]])
        require(path[-1]==row["index"],"Longest path does not end at its outlet")
        row.update(cells=count_cells,area_m2=count_cells*grid.area,
                   mean_path_m=fsum(distance[k] for k in members)/count_cells,
                   longest_path_m=distance[start],longest_path_indices=path)
    depth=[z-g for z,g in zip(levels,raw)]
    peak=max(depth)
    loss=codes.count(0)
    flags=["Depression adjustment exceeds declared limit"] if peak>max_raise+1e-9 else []
    return dict(source=source,boundary=boundary,grid=terrain.grid,outlets=details,
                raster_footprint_m2=grid.area*grid.n,centre_span_m2=grid.area*(grid.width-1)*(grid.height-1),
                cell_area_m2=grid.area,unassigned_edge_cells=loss,unassigned_edge_area_m2=grid.area*loss,
                adjusted_cells=sum(h>0 for h in depth),adjustment_m3=fsum(depth)*grid.area,
                max_raise_m=peak,raise_limit_m=max_raise,flat_routed_cells=flats,
                stream_area_m2=threshold,stream_segments=sum(v is not None and n*grid.area>=threshold
                                                            for n,v in zip(cells,target)),
                raster=dict(conditioned_m=levels,direction=direction,downstream_index=target,
                            accumulated_cells=cells,outlet_code=codes,distance_m=distance),
                flags=flags,review_required=True,issue_allowed=False,
                basis=["Each cell represents its full footprint. TIN samples lie at cell centres.",
                       "Rows increase north from the southwest cell. Columns increase east.",
                       "Grades use horizontal grid distances. Ties use clockwise order from east.",
                       "Equal levels drain by shortest flat distance. Ties favour the first grid index.",
                       "Accumulation includes the current cell. Code zero marks an unnamed perimeter exit.",
                       "A named outlet absorbs all arriving cells. No offsite inflow is included.",
                       "Adjusted levels serve only to assign paths. No surface storage is routed.",
                       "Check culverts, ponds, flow barriers, edge assumptions and field levels separately."])


def rainfall_input(spec,study):
    """Translate one named outlet into an area-weighted delay distribution."""
    mapping(spec,"watershed runoff","source outlet coefficient speed_m_s bucket_s")
    require(study is not None,"A watershed study is required for terrain runoff")
    require(not study["flags"],"Resolve the terrain adjustment limit before rainfall routing")
    source=label(spec.get("source"),"watershed runoff source")
    outlet=label(spec.get("outlet"),"watershed outlet")
    require(outlet in study["outlets"],"Unknown watershed outlet")
    row=study["outlets"][outlet]
    speed=number(spec.get("speed_m_s"),"speed_m_s",1e-5,100)
    step=count(spec.get("bucket_s"),"bucket_s",1,1000000)
    coefficient=number(spec.get("coefficient"),"runoff coefficient",0,1)
    arrays=study["raster"]
    times=[distance/speed for code,distance in zip(arrays["outlet_code"],arrays["distance_m"])
           if code==row["code"]]
    quantised=[step*floor(t/step+.5) for t in times]
    frequencies=Counter(quantised)
    require(len(frequencies)<=64,"Increase bucket_s to reduce distinct delays to 64")
    require(max(quantised)<=1000000,"Watershed lag exceeds the storm time range")
    lags=[dict(delay_s=t,fraction=n/row["cells"]) for t,n in sorted(frequencies.items())]
    data=dict(id=outlet,source=source,coefficient=coefficient,area_m2=row["area_m2"],lags=lags)
    record=dict(outlet=outlet,cells=row["cells"],speed_m_s=speed,bucket_s=step,
                max_exact_delay_s=max(times),max_roundoff_s=max(abs(a-b) for a,b in zip(times,quantised)),
                assumption="Constant horizontal speed along every flow link. Equal runoff per cell.")
    return data,record


def _ascii(grid,values):
    """ESRI ASCII square cells, north first, centre-based origin."""
    lines=[f"ncols {grid.width}",f"nrows {grid.height}",f"xllcenter {grid.x}",f"yllcenter {grid.y}",
           f"cellsize {grid.dx}","NODATA_value -99999"]
    for j in reversed(range(grid.height)):
        row=values[j*grid.width:(j+1)*grid.width]
        lines.append(" ".join(map(str,row)))
    return ("\n".join(lines)+"\n").encode("ascii")


def watershed_files(study,terrain):
    grid=Raster(study["grid"])
    data=study["raster"]
    levels=data["conditioned_m"]
    adjustment=[z-p[2] for z,p in zip(levels,terrain.points)]
    out=StringIO()
    writer=csv.writer(out)
    writer.writerow(["cell_index","column","row","east_m","north_m","ground_m","routing_m","raise_m",
                     "direction","downstream_index","cells_inclusive","area_m2","outlet_code","path_m"])
    lines=[]
    for k,v in enumerate(data["downstream_index"]):
        cells=data["accumulated_cells"][k]
        writer.writerow([k,*grid.cell(k),*terrain.points[k],levels[k],adjustment[k],data["direction"][k],
                         v,cells,cells*grid.area,data["outlet_code"][k],data["distance_m"][k]])
        if v is not None and cells*grid.area>=study["stream_area_m2"]:
            lines.append(("LINE","THRESHOLD",[[*grid.position(i),levels[i]] for i in (k,v)]))
    for row in study["outlets"].values():
        path=row["longest_path_indices"]
        for a,b in zip(path,path[1:]):
            lines.append(("LINE","LONGEST",[[*grid.position(i),levels[i]] for i in (a,b)]))
    files={"watershed.csv":out.getvalue().encode("utf-8")}
    if lines:
        files["watershed.dxf"]=dxf(["THRESHOLD","LONGEST"],len(lines),lines)
    if grid.dx==grid.dy:
        for name,array in (("direction",data["direction"]),("accumulation",data["accumulated_cells"]),
                           ("outlet",data["outlet_code"]),("routing",levels),("raise",adjustment)):
            files["watershed-"+name+".asc"]=_ascii(grid,array)
    record=dict(cells=grid.n,square_cell_ascii=grid.dx==grid.dy,conditioned_dxf_links=len(lines),
                codes={str(row["code"]):name for name,row in study["outlets"].items()},
                directions="1 E, 2 SE, 4 S, 8 SW, 16 W, 32 NW, 64 N, 128 NE. Zero means outlet.",
                basis="Accumulation includes the current cell. DXF uses routing heights.")
    return files,record


def cell_polygons(study):
    """The complete raster footprint, including each outer half-cell."""
    grid=Raster(study["grid"])
    names={row["code"]:key for key,row in study["outlets"].items()}
    for k,code in enumerate(study["raster"]["outlet_code"]):
        i,j=grid.cell(k)
        points=[(grid.x+grid.dx*(i+a-.5),grid.y+grid.dy*(j+b-.5))
                for a,b in ((0,0),(1,0),(1,1),(0,1))]
        yield names.get(code,""),k,"named" if code else "perimeter",points
