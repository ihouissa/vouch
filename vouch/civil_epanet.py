"""Bounded EPANET INP subset for hydraulic studies. No command execution.

Read declared pipe data, cyclic demand patterns, cylindrical storage and
constant speed pumps. Use the local pressure equations at each hydraulic step.
Stop on an active tank bound or a pump that would require status control.
"""
from __future__ import annotations

import csv
from hashlib import sha256
from io import StringIO
from math import fsum, pi
from pathlib import Path
import re

from .civil_geometry import CivilError, label, mapping, number, require
from .civil_water import pressure

_SECTIONS=("TITLE","JUNCTIONS","RESERVOIRS","TANKS","PIPES","PUMPS","CURVES","PATTERNS",
           "TIMES","OPTIONS","COORDINATES","END")
_FOOT=.3048
_UNITS={"GPM":448.831,"CFS":1.,"LPS":28.317,"LPM":1699.,"CMH":101.94,"CMD":2446.6}
_MAX_BYTES=1024**2


def load_network(request,directory,*,partial=False):
    """Only the CLI can resolve an adjacent INP file."""
    spec=request.get("hydraulics") if isinstance(request,dict) else None
    if not isinstance(spec,dict) or "file" not in spec:
        return request,None
    try:
        mapping(spec,"network file","source file")
        source=label(spec.get("source"),"pressure network source")
        name=label(spec["file"],"hydraulic file")
        path=Path(directory)/name
        require(Path(name).name==name and path.suffix.lower()==".inp","Keep a local INP beside the study")
        require(path.is_file() and not path.is_symlink() and 0<path.stat().st_size<=_MAX_BYTES,
                "Supply a local INP up to 1 MiB")
        raw=path.read_bytes()
        receipt=dict(file=name,bytes=len(raw),sha256=sha256(raw).hexdigest())
        return request|{"hydraulics":dict(source=source,inp=raw.decode("utf-8-sig"))},receipt
    except (ValueError,OSError) as exc:
        reason=str(exc) if isinstance(exc,CivilError) else "Cannot read local UTF-8 INP"
        if not partial:
            raise CivilError(reason) from exc
        return request|{"hydraulics":{"unavailable":reason}},None


def _rows(text):
    require(isinstance(text,str) and 0<len(text)<=_MAX_BYTES
            and not re.search(r"[\ud800-\udfff]",text) and len(text.encode())<=_MAX_BYTES,
            "Supply up to 1 MiB of UTF-8 INP text")
    lines=text.splitlines()
    require(len(lines)<=8192,"Too many network input lines")
    rows={}
    section=None
    for index,line in enumerate(lines,1):
        require(len(line)<=1024,f"INP line {index} too long")
        line=line.split(";",1)[0].strip()
        if not line:
            continue
        require(section!="END","Unexpected data after [END]")
        if line.startswith("["):
            key=line[1:-1].upper()
            require(line.endswith("]") and key in _SECTIONS and key not in rows,
                    f"Unknown or repeated INP section at line {index}")
            section=key
            rows[key]=[]
            continue
        require(section is not None,f"Declare a section before INP line {index}")
        if section!="TITLE":
            require(line.isascii() and all(c.isprintable() or c=="\t" for c in line),
                    f"Use ASCII fields on INP line {index}")
            row=line.split()
            require(len(row)<=64,f"Too many fields on INP line {index}")
            rows[section].append(row)
    require(section=="END","Supply an explicit [END]")
    return rows


def _key(x):
    require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,30}",x),"Invalid hydraulic ID")
    return x


def _num(x):
    require(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?",x),
            "Invalid hydraulic number")
    return number(float(x),"hydraulic number")


def _command(rows,section,known):
    params={}
    for row in rows.get(section,[]):
        key=" ".join(row[:-1]).upper()
        require(key in known and key not in params,f"Unsupported or repeated [{section}] option {key}")
        params[key]=row[-1]
    return params


def _seconds(value):
    require(re.fullmatch(r"[0-9]{1,3}(?::[0-5][0-9])?",value),
            "Use hours or hours:minutes for hydraulic times")
    hour,_,minutes=value.partition(":")
    return int(hour)*3600+int(minutes or "0")*60


def read_inp(text,source):
    """Convert a supported INP into checked metric network and time inputs."""
    source=label(source,"pressure network source")
    rows=_rows(text)
    opts=_command(rows,"OPTIONS",("UNITS","HEADLOSS","PATTERN"))
    units=opts.get("UNITS","").upper()
    require(units in _UNITS and opts.get("HEADLOSS","").upper()=="H-W",
            "Declare UNITS GPM, CFS, LPS, LPM, CMH or CMD and HEADLOSS H-W")
    # Reproduce the published EPANET 2.2 conversion constants. The local solver
    # takes exact metres and L/s after conversion from internal cubic feet/s.
    flow=_FOOT**3*1000/_UNITS[units]
    length=_FOOT if units in ("GPM","CFS") else 1.
    diameter=_FOOT/12 if units in ("GPM","CFS") else .001
    times=_command(rows,"TIMES",("DURATION","HYDRAULIC TIMESTEP","PATTERN TIMESTEP"))
    duration=_seconds(times.get("DURATION","0"))
    step=_seconds(times.get("HYDRAULIC TIMESTEP","1"))
    interval=_seconds(times.get("PATTERN TIMESTEP","1"))
    require(0<step<=interval and interval%step==0,
            "The hydraulic time step must divide the positive pattern step")
    states=(duration+step-1)//step+1
    require(states<=673,"Limit the hydraulic series to 673 states")
    patterns={}
    for row in rows.get("PATTERNS",[]):
        require(len(row)>1,"Empty demand pattern")
        values=patterns.setdefault(_key(row[0]),[])
        values.extend(number(_num(v),"demand multiplier",0,1000) for v in row[1:])
        require(len(values)<=672,"Limit a pattern to 672 multipliers")
    default=opts.get("PATTERN","1" if "1" in patterns else None)
    require(default is None or default in patterns,"Unknown default demand pattern")
    nodes,pipes,pumps=[],[],[]
    applied,tanks,curves,coordinates={},{},{},{}
    for row in rows.get("JUNCTIONS",[]):
        require(2<=len(row)<=4,"Expected junction ID, elevation, optional demand and pattern")
        key=_key(row[0])
        rate=number(_num(row[2])*flow if len(row)>2 else 0.,"base demand L/s",0,1e6)
        nodes.append(dict(id=key,elevation_m=_num(row[1])*length,demand_l_s=rate))
        pattern=row[3] if len(row)==4 else default
        if pattern is not None:
            require(pattern in patterns,f"Unknown demand pattern at junction {key}")
            applied[key]=pattern
    require(set(applied.values())==set(patterns),"Unreferenced hydraulic pattern")
    require(len({p.lower() for p in patterns})==len(patterns),"Duplicate hydraulic pattern")
    for row in rows.get("RESERVOIRS",[]):
        require(len(row)==2,"Use fixed reservoir heads without patterns")
        nodes.append(dict(id=_key(row[0]),head_m=_num(row[1])*length))
    for row in rows.get("TANKS",[]):
        require(len(row) in (6,7),"Use cylindrical tanks without a volume curve or overflow")
        key=_key(row[0])
        z,h,lo,hi,d=(_num(x)*length for x in row[1:6])
        require(len(row)==6 or _num(row[6])==0,"Use zero minimum volume for each tank")
        require(-12000<=z<12000 and 0<=lo<h<hi and z+hi<=12000 and .001<=d<=10000,
                "Start each cylindrical tank strictly inside its level range")
        tanks[key]=dict(base_m=z,level_m=h,minimum_m=lo,maximum_m=hi,
                        diameter_m=d,area_m2=pi*d*d/4)
        nodes.append(dict(id=key,head_m=z+h))
    for row in rows.get("PIPES",[]):
        require(6<=len(row)<=8 and (len(row)<8 or row[-1].upper()=="OPEN"),
                "Use open pipes with length, diameter, C and optional minor loss")
        pipes.append({"id":_key(row[0]),"from":_key(row[1]),"to":_key(row[2]),
                      "length_m":_num(row[3])*length,"diameter_m":_num(row[4])*diameter,
                      "hazen_williams_c":_num(row[5]),"minor_loss_k":_num(row[6]) if len(row)>6 else 0.})
    for row in rows.get("CURVES",[]):
        require(len(row)==3,"Supply pump curve ID, flow and head")
        curves.setdefault(_key(row[0]),[]).append([_num(row[1])*flow,_num(row[2])*length])
    used=set()
    for row in rows.get("PUMPS",[]):
        require(len(row)==5 and row[3].upper()=="HEAD" and row[4] in curves,
                "Use a named pump head curve at fixed speed")
        used.add(row[4])
        pumps.append({"id":_key(row[0]),"from":_key(row[1]),"to":_key(row[2]),"curve_l_s_m":curves[row[4]]})
    require(set(curves)==used,"Unreferenced hydraulic curve")
    require(len({c.lower() for c in curves})==len(curves),"Duplicate hydraulic curve")
    for items in (nodes,pipes+pumps):
        require(len({i["id"].lower() for i in items})==len(items),"Duplicate hydraulic ID")
    keys={node["id"] for node in nodes}
    for row in rows.get("COORDINATES",[]):
        require(len(row)==3 and row[0] in keys and row[0] not in coordinates,
                "Use one pair of diagram coordinates per known node")
        coordinates[row[0]]=list(map(_num,row[1:]))
    require(not coordinates or set(coordinates)==keys,"Incomplete hydraulic diagram")
    require(states*(len(nodes)+len(pipes)+len(pumps))<=60000,"Reduce network size or time steps")
    network=dict(source=source,basis="EPANET-2.2",nodes=nodes,pipes=pipes,pumps=pumps)
    return dict(network=network,input_units=units,input_unit_l_s=flow,duration_s=duration,
                timestep_s=step,pattern_timestep_s=interval,patterns=patterns,applied=applied,
                tanks=tanks,diagram_coordinates=coordinates)


def _normalized(text):
    rows=_rows(text)
    lines=["[TITLE]","Hydraulic review model"]
    for key in _SECTIONS[1:]:
        if key in rows:
            lines.extend(["",f"[{key}]"])
            lines.extend(" ".join(row) for row in rows[key])
    return "\n".join(lines)+"\n"


def _state(config,levels,time):
    network=config["network"]
    nodes=[]
    demand={}
    for node in network["nodes"]:
        key=node["id"]
        if key in levels:
            node=node|{"head_m":config["tanks"][key]["base_m"]+levels[key]}
        if "demand_l_s" in node:
            rate=node["demand_l_s"]
            if key in config["applied"]:
                pattern=config["patterns"][config["applied"][key]]
                rate*=pattern[(time//config["pattern_timestep_s"])%len(pattern)]
            demand[key]=rate
            node=node|{"demand_l_s":rate}
        nodes.append(node)
    result=pressure(network|{"nodes":nodes})
    state={k:result[k] for k in ("solver","heads_m","pressure_heads_m","negative_pressure_nodes",
           "fixed_head_supply_l_s","pipes","pumps","max_energy_residual_m","max_mass_residual_m3_s")}
    state.update(time_s=time,demand_l_s=demand,tank_level_m=levels.copy())
    return state,result


def _series(config):
    tanks=config["tanks"]
    levels={k:t["level_m"] for k,t in tanks.items()}
    states=[]
    first=None
    time=0
    while True:
        state,current=_state(config,levels,time)
        if first is None:
            first=current
        duration=min(config["duration_s"]-time,config["timestep_s"])
        fixed=state["fixed_head_supply_l_s"]
        state.update(interval_s=duration,demand_m3=duration*fsum(state["demand_l_s"].values())/1000,
                     reservoir_m3=duration*fsum(q for k,q in fixed.items() if k not in tanks)/1000,
                     hydraulic_kWh=duration*fsum(p["hydraulic_power_kW"] for p in state["pumps"].values())/3600)
        states.append(state)
        if duration==0:
            break
        for key,tank in tanks.items():
            levels[key]-=fixed[key]*duration/(1000*tank["area_m2"])
            require(tank["minimum_m"]<levels[key]<tank["maximum_m"],
                    f"Tank {key} reaches a level limit in {time} to {time+duration} s. "
                    "Explicit controls are required before this interval")
        time+=duration
    supplied=fsum(row["reservoir_m3"] for row in states)
    usage=fsum(row["demand_m3"] for row in states)
    store=fsum((levels[k]-tank["level_m"])*tank["area_m2"] for k,tank in tanks.items())
    residual=fsum([supplied,-usage,-store])
    require(abs(residual)<=max(1e-6,1e-8*max(abs(supplied),usage)),
            "Hydraulic series exceeds the volume balance tolerance")
    summary=dict(reservoir_m3=supplied,demand_m3=usage,storage_change_m3=store,mass_residual_m3=residual,
                 max_energy_residual_m=max(row["max_energy_residual_m"] for row in states),
                 max_mass_residual_m3_s=max(row["max_mass_residual_m3_s"] for row in states),
                 hydraulic_kWh=fsum(row["hydraulic_kWh"] for row in states),
                 negative_pressure_nodes=sorted(set().union(*(set(r["negative_pressure_nodes"]) for r in states))),
                 tank_levels_m={key:dict(minimum=min(s["tank_level_m"][key] for s in states),
                                         maximum=max(s["tank_level_m"][key] for s in states),
                                         final=levels[key]) for key in levels})
    data={k:v for k,v in config.items() if k!="network"}
    return first|dict(series=data|dict(states=states,summary=summary),
                      assumptions=first["assumptions"]+[
                          "Top-level heads and flows describe time zero. See series.states for later results.",
                          "Fixed flows apply over each interval. Demands repeat at the pattern boundary.",
                          "Positive supply leaves a reservoir or tank. A negative value adds stored water.",
                          "Tank storage uses the circular section. No active level constraints or controls.",
                          "The INP subset uses EPANET 2.2 unit constants. This is an independent solver."])


def analyse(spec):
    mapping(spec,"hydraulics")
    if "unavailable" in spec:
        raise CivilError(label(spec["unavailable"],"network error"))
    if "inp" not in spec:
        return pressure(spec)
    mapping(spec,"hydraulic INP","source inp")
    return _series(read_inp(spec["inp"],spec.get("source")))


def _csv(header,rows):
    stream=StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return stream.getvalue().encode()


def network_files(spec,result):
    """Write the checked INP subset and SI schedules with signed flow."""
    normalized=_normalized(spec["inp"])
    replay=read_inp(normalized,spec["source"])
    require(read_inp(spec["inp"],spec["source"])==replay,"Hydraulic input changed on reimport")
    require(_series(replay)==result,"Hydraulic results changed on reimport")
    nodes,links=[],[]
    states=result["series"]["states"]
    for state in states:
        time=state["time_s"]
        for key,head in state["heads_m"].items():
            kind=("tank" if key in state["tank_level_m"] else
                  "junction" if key in state["demand_l_s"] else "reservoir")
            nodes.append((time,key,kind,head,state["pressure_heads_m"].get(key),state["demand_l_s"].get(key),
                          state["fixed_head_supply_l_s"].get(key),state["tank_level_m"].get(key)))
        for kind in ("pipes","pumps"):
            for key,row in state[kind].items():
                links.append((time,key,kind[:-1],row["start"],row["end"],row["flow_l_s"],row["head_loss_m"],
                              row.get("velocity_m_s"),row.get("hydraulic_power_kW"),row["energy_residual_m"]))
    files={"network.inp":normalized.encode("ascii"),
           "hydraulic-nodes.csv":_csv(["time_s","node","kind","head_m","pressure_head_m","demand_l_s",
                                       "fixed_supply_l_s","tank_level_m"],nodes),
           "hydraulic-links.csv":_csv(["time_s","link","kind","from","to","flow_l_s","head_loss_m",
                                       "velocity_m_s","hydraulic_power_kW","energy_residual_m"],links)}
    return files,dict(states=len(states),node_rows=len(nodes),link_rows=len(links),
                      local_reimport=True,external_import=False)
