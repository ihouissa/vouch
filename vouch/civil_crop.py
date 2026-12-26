"""Explicit bounds for streamed, cell-centre or point survey crops."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from math import ceil,floor,isfinite

from .civil_geometry import EPS,require,sequence,xy
from .civil_terrain import MAX_GRID

MAX_STREAM=2*1024**3
MAX_SOURCE=100_000_000
MAX_BLOCK=64*1024**2


def rectangle(value,frame):
    coords=sequence(value,"crop_m",4,4)
    west,south=xy(coords[:2],"crop minimum")
    east,north=xy(coords[2:],"crop maximum")
    frame.check([(west,south),(east,north)])
    require(west<east and south<north,"Set increasing east and north crop limits")
    return west,south,east,north


def checked_hash(stream):
    digest=sha256()
    size=0
    while block:=stream.read(1024*1024):
        size+=len(block)
        require(size<=MAX_STREAM,"Crop input exceeds 2 GiB")
        digest.update(block)
    stream.seek(0)
    return size,digest.hexdigest()


def text_rows(stream):
    first=True
    while line:=stream.readline(4*1024*1024):
        require(len(line)<4*1024*1024,"Reduce survey text row size below 4 MiB")
        yield line.decode("utf-8-sig" if first else "utf-8")
        first=False


@dataclass(frozen=True)
class Window:
    """Pixel indices with exclusive increasing right and top bounds."""
    left:int
    right:int
    bottom:int
    top:int
    source_columns:int
    source_rows:int
    origin:tuple[float,float]
    spacing:tuple[float,float]

    @classmethod
    def select(cls,origin,spacing,cols,rows,crop):
        x,y=origin
        dx,dy=spacing
        require(all(isfinite(i) for i in (x,y,dx,dy)) and dx>EPS and dy>EPS,
                "Unresolved raster origin or spacing")
        require(cols*rows<=(MAX_SOURCE if crop else MAX_GRID),"Crop the raster before import")
        left,right,bottom,top=0,cols,0,rows
        if crop:
            west,south,east,north=crop
            left=max(0,ceil((west-x-EPS)/dx))
            bottom=max(0,ceil((south-y-EPS)/dy))
            right=min(cols,1+floor((east-x+EPS)/dx))
            top=min(rows,1+floor((north-y+EPS)/dy))
        require(right-left>=2 and top-bottom>=2,"Crop must include two rows and two columns of samples")
        require((right-left)*(top-bottom)<=MAX_GRID,"Crop the raster to at most 100,000 sample centres")
        return cls(left,right,bottom,top,cols,rows,(x+left*dx,y+bottom*dy),(dx,dy))

    @property
    def columns(self):
        return self.right-self.left

    @property
    def rows(self):
        return self.top-self.bottom

    def report(self):
        return dict(columns=self.columns,rows=self.rows,source_rows=self.source_rows,
                    source_columns=self.source_columns,first_column=self.left,first_south_row=self.bottom,
                    excluded_samples=self.source_rows*self.source_columns-self.rows*self.columns)

    def raster(self,heights):
        return dict(grid=dict(origin=list(self.origin),spacing=list(self.spacing),heights=heights))


def read_blocks(page,w):
    """Copy only selected pixels from sequentially decoded strips or tiles."""
    h=page.tilelength if page.is_tiled else min(w.source_rows,page.rowsperstrip)
    width=page.tilewidth if page.is_tiled else w.source_columns
    require(h*width*page.dtype.itemsize<=MAX_BLOCK and max(page.databytecounts)<=MAX_BLOCK,
            "Use TIFF strips or tiles no larger than 64 MiB")
    start=w.source_rows-w.top
    end=w.source_rows-w.bottom
    result=[[None]*w.columns for _ in range(w.rows)]
    pieces=0
    for data,(_,_,y,x,_),(_,rows,cols,_) in page.segments(maxworkers=1,buffersize=8*1024**2):
        first,last=max(start,y),min(end,y+rows)
        left,right=max(w.left,x),min(w.right,x+cols)
        if first>=last or left>=right:
            continue
        require(data is not None,"Sparse GeoTIFF block within crop")
        pieces+=1
        for j in range(first,last):
            row=result[end-j-1]
            part=data[0,j-y,left-x:right-x,0].tolist()
            require(len(part)==right-left and all(z is None for z in row[left-w.left:right-w.left]),
                    "Invalid or overlapping GeoTIFF blocks")
            row[left-w.left:right-w.left]=part
    require(all(value is not None for row in result for value in row),"Missing GeoTIFF samples within crop")
    return result,pieces
