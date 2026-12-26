"""Deterministic bounded layouts of labelled rectangles. Dimensions in micrometres."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations


@dataclass(frozen=True)
class Blank:
    id: str
    material: str
    thickness: int
    width: int
    height: int
    turn: bool

    def choices(self):
        yield self.width,self.height,False
        if self.turn and self.width!=self.height:
            yield self.height,self.width,True


@dataclass(frozen=True)
class Sheet:
    id: str
    serial: int
    material: str
    thickness: int
    width: int
    height: int

    def fits(self,part,edge):
        return (self.matches(part) and
                any(w+2*edge<=self.width and h+2*edge<=self.height for w,h,_ in part.choices()))

    def matches(self,part):
        return (self.material,self.thickness)==(part.material,part.thickness)


@dataclass(frozen=True)
class Placement:
    part: Blank
    sheet: Sheet
    x: int
    y: int
    turned: bool

    @property
    def box(self):
        width,height = self.part.width,self.part.height
        if self.turned:
            width,height = height,width
        return self.x,self.y,self.x+width,self.y+height


def _vacancies(old,box,gap):
    """Subtract the positive-side padded box from every intersected rectangle.

    Free rectangles may overlap. Discard contained rectangles after every split.
    A padded far edge of the sheet cancels the last part's trailing allowance.
    """
    x,y,u,v = box
    u += gap
    v += gap
    free = set()
    for a,b,c,d in old:
        if x>=c or y>=d or u<=a or v<=b:
            free.add((a,b,c,d))
            continue
        if a<x:
            free.add((a,b,x,d))
        if b<y:
            free.add((a,b,c,y))
        if u<c:
            free.add((u,b,c,d))
        if v<d:
            free.add((a,v,c,d))
    if len(free)>500:
        raise ValueError("Split this plate layout into smaller material batches")
    result = []
    for box in sorted(free,key=lambda f:(f[0],f[1],-f[2],-f[3])):
        a,b,c,d = box
        if not any(i<=a and j<=b and k>=c and l>=d for i,j,k,l in result):
            result.append(box)
    return result


def _place(parts,sheets,edge,gap,prefer_small):
    free = {s:[(edge,edge,s.width-edge+gap,s.height-edge+gap)] for s in sheets}
    used = set()
    choice = {}
    for part in parts:
        best = None
        for s in sheets:
            if not s.matches(part):
                continue
            for a,b,c,d in free[s]:
                for w,h,turn in part.choices():
                    u,v = c-a-w-gap,d-b-h-gap
                    if min(u,v)<0:
                        continue
                    if prefer_small:
                        score = (s not in used,s.width*s.height,min(u,v),max(u,v),b,a)
                    else:
                        score = (s not in used,-s.width*s.height,b+h,a,min(u,v),max(u,v))
                    if best is None or score<score_best:
                        best = Placement(part,s,a,b,turn)
                        score_best = score
        if best:
            used.add(best.sheet)
            choice[part.id] = best
            free[best.sheet] = _vacancies(free[best.sheet],best.box,gap)
    return choice


def verify_fit(placements,parts,sheets,edge,gap):
    """Check the final stock allocation independently of the free rectangles."""
    by_sheet = defaultdict(list)
    for key,p in placements.items():
        x,y,u,v = p.box
        s = p.sheet
        if (p.part.id!=key or p.part!=parts[key] or s not in sheets or not s.matches(p.part)
                or (p.turned and not p.part.turn)):
            raise ValueError("Inconsistent plate, rotation or stock allocation")
        if min(x,y,s.width-u,s.height-v)<edge:
            raise ValueError("Plate crosses the stock margin")
        by_sheet[s].append(p.box)
    for boxes in by_sheet.values():
        for (x,y,u,v),(a,b,c,d) in combinations(boxes,2):
            if max(a-u,b-v,x-c,y-d)<gap:
                raise ValueError("Insufficient gap between plates")


def layout(parts,sheets,edge,gap):
    """Try two part orders and two stock choices. Never add imaginary stock."""
    def score(items):
        used = {p.sheet for p in items.values()}
        return (-len(items),-sum(p.part.width*p.part.height for p in items.values()),
                sum(s.width*s.height for s in used),len(used))
    def area(p):
        return p.width*p.height
    def longest(p):
        return max(p.width,p.height)
    # Stable ordering prevents a source file reordering from changing assignments.
    sheets = sorted(sheets,key=lambda s:(s.id,s.serial))
    choices = []
    for a,b in ((longest,area),(area,longest)):
        order = sorted(parts.values(),key=lambda p:(-a(p),-b(p),p.turn,p.id))
        for small in (True,False):
            choices.append(_place(order,sheets,edge,gap,small))
    selected = min(choices,key=score)
    verify_fit(selected,parts,set(sheets),edge,gap)
    return selected
