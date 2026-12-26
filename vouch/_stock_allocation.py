"""Finite stock for one material and section. Lengths are whole micrometres."""
from dataclasses import dataclass
from itertools import accumulate,product
from math import prod


@dataclass(frozen=True)
class Stick:
    id: str
    serial: int
    length: int
    start: int
    end: int

    @property
    def capacity(self):
        return self.length-self.start-self.end


def _score(ordered,sticks,remaining,assigned,reusable):
    opened = [(s,r) for s,r in zip(sticks,remaining) if r!=s.capacity]
    return (-len(assigned),-sum(ordered[key] for key in assigned),
            sum(s.length for s,r in opened),len(opened),sum(r for s,r in opened if r<reusable))


def _greedy(keys,ordered,sticks,smallest):
    left = [s.capacity for s in sticks]
    assignment = {}
    for key in keys:
        length = ordered[key]
        def cost(i):
            unopened = sticks[i].capacity==left[i]
            if smallest:
                return unopened,left[i],sticks[i].length
            return unopened,-left[i],sticks[i].length
        pos = min((i for i,n in enumerate(left) if n>=length),key=cost,default=None)
        if pos is not None:
            left[pos] -= length
            assignment[key] = pos
    return left,assignment


def _patterns(categories,sticks,reusable,limit):
    """Process each stick once. Equal demand lengths are interchangeable.

    For a fixed prefix of inventory and fixed fulfilled counts, all remaining
    choices are identical. Only the least expensive prefix needs to survive.
    """
    sizes = tuple(categories)
    demand = tuple(len(keys) for keys in categories.values())
    empty = (0,)*len(sizes)
    paths = {empty:((0,0,0),())}
    visited = 0
    for index,stick in enumerate(sticks):
        available = [range(min(count,stick.capacity//size)+1) for count,size in zip(demand,sizes)]
        options = []
        for pattern in product(*available):
            leftover = stick.capacity-sum(a*b for a,b in zip(sizes,pattern))
            if leftover>=0 and pattern!=empty:
                options.append((pattern,leftover if leftover<reusable else 0))
        updated = paths.copy()  # This stock item can remain unused.
        for matched,(cost,path) in paths.items():
            for pattern,loss in options:
                if visited>=limit:
                    return visited,None
                visited += 1
                counts = tuple(a+b for a,b in zip(matched,pattern))
                if any(a>b for a,b in zip(counts,demand)):
                    continue
                candidate = (cost[0]+stick.length,cost[1]+1,cost[2]+loss)
                if counts not in updated or candidate<updated[counts][0]:
                    updated[counts] = (candidate,path+((index,pattern),))
        paths = updated
    def rank(counts):
        return -sum(counts),-sum(a*b for a,b in zip(counts,sizes)),paths[counts][0]
    _,best_path = paths[min(paths,key=rank)]
    pending = [iter(keys) for keys in categories.values()]
    left = [s.capacity for s in sticks]
    chosen = {}
    for index,pattern in best_path:
        for n,size,keys in zip(pattern,sizes,pending):
            left[index] -= n*size
            for _ in range(n):
                chosen[next(keys)] = index
    return visited,(left,chosen)


def allocate(required,inventory,reusable,*,limit=80000):
    """Try four deterministic orders, then a bounded exact search for small sets.

    Each required length already includes the specified saw allowance. A state
    keeps the residual capacities, bar lengths and number of demands met.
    It can merge symmetric assignments because the remaining demands are fixed.
    """
    sticks = sorted(inventory,key=lambda s:(s.length,s.id,s.serial))
    max_capacity = max((s.capacity for s in sticks),default=0)
    keys = sorted((k for k,v in required.items() if v<=max_capacity),key=lambda k:(-required[k],k))
    best,chosen = None,None
    def record(remaining,assigned):
        nonlocal best,chosen
        score = _score(required,sticks,remaining,assigned,reusable)
        if best is None or score<best:
            best,chosen = score,dict(assigned)
    for order in (keys,keys[::-1]):
        for smallest in (True,False):
            record(*_greedy(order,required,sticks,smallest))

    complete = not keys or (len(keys)<=32 and len(sticks)<=24 and limit>0)
    visited = 0
    categories = {}
    for key in keys:
        categories.setdefault(required[key],[]).append(key)
    if (complete and len(keys)>=12 and 2<=len(categories)<=4
            and prod(len(ids)+1 for ids in categories.values())<=4096):
        visited,plan = _patterns(categories,sticks,reusable,limit)
        complete = plan is not None
        if plan:
            record(*plan)
    elif complete and keys:
        suffix = list(accumulate((required[k] for k in reversed(keys)),initial=0))[::-1]
        state = {}
        left = [s.capacity for s in sticks]
        seen = set()
        def search(i,opened_length,free_open):
            nonlocal complete,visited
            if visited>=limit:
                complete = False
                return
            visited += 1
            if len(state)+len(keys)-i < -best[0]:
                return
            if i==len(keys):
                record(left,state)
                return
            if -best[0]==len(keys):
                # Existing open bars have free_open capacity. Any remaining
                # deficit needs at least that much additional raw stock.
                if opened_length+max(0,suffix[i]-free_open)>best[2]:
                    return
            signature = (i,len(state),tuple(sorted((s.length,s.capacity,r) for s,r in zip(sticks,left))))
            if signature in seen:
                return
            seen.add(signature)
            key = keys[i]
            need = required[key]
            same = set()
            for j in sorted(range(len(sticks)),key=lambda k:(left[k]==sticks[k].capacity,left[k])):
                s,r = sticks[j],left[j]
                pattern = s.length,s.capacity,r
                if need>r or pattern in same:
                    continue
                same.add(pattern)
                fresh = s.capacity==r
                state[key] = j
                left[j] -= need
                search(i+1,opened_length+(s.length if fresh else 0),free_open-need+(r if fresh else 0))
                left[j] += need
                del state[key]
                if not complete:
                    return
            if len(state)+len(keys)-i-1 >= -best[0]:
                search(i+1,opened_length,free_open)
        search(0,0,0)
    chosen = {key:sticks[index] for key,index in chosen.items()}
    # Check the returned ledger without reusing search residuals.
    usage = {s:0 for s in sticks}
    for key,s in chosen.items():
        usage[s] += required[key]
    if any(used>s.capacity for s,used in usage.items()):
        raise ValueError("The stock layout exceeds a supplied length")
    report = dict(search_complete=complete,visited=visited,selected=len(required),allocated=len(chosen),
                  raw_length_mm=best[2]/1000,opened=best[3],below_reuse_threshold_mm=best[4]/1000)
    return chosen,report
