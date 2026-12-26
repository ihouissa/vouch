"""Compression polygons and stress comparisons from the solved section fields."""
from __future__ import annotations

from .analysis import AnalysisError
from ._analysis_loads import fingerprint
from ._analysis_views import _Sheet,_display_text


def section_comparison(request,report,selection=None,canvas=None):
    from .drawings import INK,DIM,FILL,LINE,PAPER

    if report["input_sha256"]!=fingerprint(request):
        raise AnalysisError("Stale no-tension comparison")
    data=report["result"]
    sheet=_Sheet(report,"Compression-only concrete. Independent engineering review required.",canvas)
    line,text=sheet.line,sheet.text
    line([(10,10),(584,10),(584,410),(10,410)],INK,LINE["edge"],fill=PAPER)
    for y in (39,61,339,365,385):
        line([(10,y),(584,y)],DIM,LINE["edge"])
    text(18,28,"VOUCH   /   Elastic section comparison",8,bold=True)

    if report["operation"]=="cracked_section":
        if selection is not None:
            raise AnalysisError("The standalone section comparison has no selector")
        basis=data["basis"]
        parts=request["input"]["study"]["input"]["parts"]
        host=parts[basis["matrix"]]
        y0,z0=host["centre_yz_m"]
        w,h=host["depth_m"],host["width_m"]
        active=data["compression"]
        scale=min(235./w,184./h)
        def uv(y,z):
            return 153.+(y-y0)*scale,188.-(z-z0)*scale
        text(576,28,"Concrete state    /    "+data["state"].replace("_"," "),6.,bold=True,anchor="end")
        text(18,53,"Concrete compression and physical bars",5.2,bold=True)
        text(576,53,f"Area in compression    {active['net_fraction']*100:.5g} %",5.2,anchor="end",bold=True)
        line([(296,61),(296,339)],DIM,LINE["edge"])
        outer=[uv(y0+a*w,z0+b*h) for a,b in ((-.5,-.5),(.5,-.5),(.5,.5),(-.5,.5))]
        line(outer,INK,LINE["edge"],fill=PAPER)
        if active["outer_polygon_yz_m"]:
            line([uv(*point) for point in active["outer_polygon_yz_m"]],DIM,LINE["edge"],fill=FILL,
                 **{"data-compression":"concrete"})
        line(outer,INK,LINE["cut"])
        for uid,bar in data["bars"].items():
            part=parts[uid]
            x,y=uv(*part["centre_yz_m"])
            sheet.circle(x,y,.5*scale*part["diameter_m"],INK,LINE["dimension"],
                         INK if bar["centre_strain"]>0. else PAPER,
                         **{"data-bar":uid,"data-peak-pa":str(bar["max_Pa"])})
        x,y=uv(*basis["properties"]["elastic_centroid_yz_m"])
        line([(x-2.,y),(x+2.,y)],DIM,LINE["cut"])
        line([(x,y-2.),(x,y+2.)],DIM,LINE["cut"])
        text(153,80,f"Y    {w*1000:.5g} mm      /      Z    {h*1000:.5g} mm",4.5,anchor="middle")
        text(153,305,"Y increases right. Z increases up. The cross marks the elastic centre.",4.2,anchor="middle")
        text(153,319,"Dark bars have tensile strain at their centre. Shading shows compression.",4.2,
             anchor="middle",colour=DIM)
        before=data["comparison"]
        e,ky,kz=data["strain_curvature"]
        e0,ky0,kz0=data["uncracked_strain_curvature"]
        for x,key in ((305,"Quantity"),(501,"Uncracked"),(576,"No tension")):
            text(x,86,key,5.2,bold=True,anchor="start" if x==305 else "end")
        rows=[("Centre strain",e0,e),("Curvature Y (1/m)",ky0,ky),("Curvature Z (1/m)",kz0,kz),
              ("Concrete min (MPa)",before["uncracked_concrete"]["min_Pa"]/1.e6,active["minimum_Pa"]/1.e6),
              ("Concrete max (MPa)",before["uncracked_concrete"]["max_Pa"]/1.e6,active["maximum_Pa"]/1.e6),
              ("Steel min (MPa)",before["uncracked_bar_min_Pa"]/1.e6,data["minimum_bar_Pa"]/1.e6),
              ("Steel max (MPa)",before["uncracked_bar_max_Pa"]/1.e6,data["maximum_bar_Pa"]/1.e6)]
        for j,(label,prior,after) in enumerate(rows):
            y=108+18*j
            line([(305,y-11),(576,y-11)],FILL,LINE["grid"])
            text(305,y,label,4.8)
            for x,value in ((501,prior),(576,after)):
                text(x,y,f"{value:.6g}",4.9,bold=x==576,anchor="end")
        N,My,Mz=data["applied_N_Nm"]
        text(305,247,f"Applied    N  {N/1.e3:.5g} kN    /    My  {My/1.e3:.5g} kNm    /    Mz  {Mz/1.e3:.5g} kNm",4.7,bold=True)
        text(305,265,f"Maximum axial strain magnitude    {data['greatest_absolute_strain']:.6g}",4.7)
        label="Within trial bound" if data["within_strain_bound"] else "Outside trial bound"
        text(305,280,f"{label}    {basis['strain_bound']:.6g}",4.7,bold=True)
        text(305,302,f"Updates    {len(data['history'])}     /     Relative residual    {data['relative_residual']:.4g}",4.4)
        text(305,319,"Steel maximum    "+_display_text(data["maximum_bar"],64),4.2,colour=DIM)
    else:
        if data["status"]!="calculated":
            raise AnalysisError("Resolve the blocked section trials before the comparison drawing")
        if selection is None:
            target=data["peaks"]["bar_tension_Pa"]
            case,key=target["case"],target["support"]
        else:
            matches=[(c,p) for c,r in data["combinations"].items() for p in r["sections"] if c+"/"+p==selection]
            if len(matches)!=1:
                raise AnalysisError("Select a case and support for the no-tension trial")
            case,key=matches[0]
        rows=data["combinations"][case]["sections"][key]
        text(576,28,_display_text(case,24)+"   /   "+_display_text(key,30),5.8,bold=True,anchor="end")
        text(18,53,"Peak steel tension by cut    /    MPa",5.2,bold=True)
        text(576,53,"Common linear scale    /    Concrete compression by net area",5.2,bold=True,anchor="end")
        columns=[(18,"Cut"),(76,"Uncracked and no tension"),(345,"Before"),(409,"After"),(471,"Area (%)"),
                 (526,"Strain"),(576,"Updates")]
        for x,label in columns:
            text(x,77,label,4.5,anchor="start" if x<=76 else "end",bold=True)
        top=max(0.,*(v[k] for v in rows.values() for k in ("uncracked_maximum_bar_Pa","maximum_bar_Pa")))
        step=min(26.,230./len(rows))
        for j,(name,v) in enumerate(rows.items()):
            y=83+j*step
            before=max(0.,v["uncracked_maximum_bar_Pa"])
            after=max(0.,v["maximum_bar_Pa"])
            line([(18,y),(576,y)],FILL,LINE["grid"])
            text(18,y+.5*step+1.6,name,4.2,bold=True)
            for offset,value,colour in ((.31,before,FILL),(.69,after,INK)):
                a=y+offset*step
                if value>0.:
                    line([(76,a),(76+209.*value/top,a)],colour,min(3.5,.25*step),
                         **{"data-cut":name,"data-stress-pa":str(value)})
            for x,val in ((345,before/1e6),(409,after/1e6),(471,100.*v["net_compression_fraction"]),
                          (526,v["greatest_absolute_strain"]),(576,v["updates"])):
                text(x,y+.5*step+1.5,f"{val:.5g}",4.2,bold=x==409,anchor="end")
        text(18,328,"Light bars show uncracked tension. Dark bars show tension without tensile concrete. Compression-only values plot as zero.",4.4)
    text(18,350,"The local comparison keeps the original axial force and moments. It omits concrete tension and assumes elastic steel with perfect bond.",4.4)
    text(18,360,"No load history, crack width, yield, shear or anchorage calculation. Check all section responses against a separate model.",4.2)
    text(18,377,"Input SHA-256    "+report["input_sha256"],3.9,colour=DIM)
    text(576,377,"Revision    "+_display_text(report["revision"],36),4.2,anchor="end")
    text(18,400,"Trial only. Independent engineering review required.",5.4,bold=True)
    text(576,400,"A2    /    Diagram only    /    RC-01",4.5,anchor="end")
    return sheet.finish()
