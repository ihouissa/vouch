"""Horizontal NZGD2000 and GDA2020 projection on GRS80.

Sixth-order Krüger series on GRS80. The intermediate sphere is conformal
with the same ellipsoid for both grids. No datum or height change occurs.
Equations and coefficient references are recorded in civil-research.md.
"""
from __future__ import annotations

from math import asinh, atan, atan2, atanh, cos, cosh, degrees, fsum, hypot, radians, sin, sinh, sqrt, tan

from .civil_geometry import require,xy

_F=1/298.257222101
_E=sqrt(_F*(2-_F))
_N=_F/(2-_F)
_A=6378137/(1+_N)*(1+_N**2/4+_N**4/64+_N**6/256)


def _series(table):
    return [fsum(c*_N**p for p,c in enumerate(row,j)) for j,row in enumerate(table,1)]


# Rows multiply powers of the third flattening from n^j through n^6.
_FORWARD=_series(((1/2,-2/3,5/16,41/180,-127/288,7891/37800),
                  (13/48,-3/5,557/1440,281/630,-1983433/1935360),
                  (61/240,-103/140,15061/26880,167603/181440),
                  (49561/161280,-179/168,6601661/7257600),
                  (34729/80640,-3418889/1995840),(212378941/319334400,)))
_INVERSE=_series(((-1/2,2/3,-37/96,1/360,81/512,-96199/604800),
                  (-1/48,-1/15,437/1440,-46/105,1118711/3870720),
                  (-17/480,37/840,209/4480,-5569/90720),
                  (-4397/161280,11/504,830251/7257600),
                  (-4583/161280,108847/3991680),(-20648693/638668800,)))


def _rectify(xi,eta,coeff):
    # Real and imaginary parts of sin(2 j (xi + i eta)).
    ns=[xi]
    es=[eta]
    for j,c in enumerate(coeff,1):
        a,b=2*j*xi,2*j*eta
        ns.append(c*sin(a)*cosh(b))
        es.append(c*cos(a)*sinh(b))
    return fsum(ns),fsum(es)


def _conformal(lat):
    return atan(sinh(asinh(tan(lat))-_E*atanh(_E*sin(lat))))


_LAT0=-radians(36+52/60+47/3600)
_LON0=radians(174+45/60+51/3600)
_ZERO=_rectify(_conformal(_LAT0),0.,_FORWARD)[0]


def mount_eden_to_nztm(point):
    """Read and return east, north in metres. Source EPSG:2105, target EPSG:2193."""
    x,y=xy(point,"Mount Eden east,north")
    require(100000<x<650000 and 500000<y<1150000,
            "Outside the Mount Eden conversion window. Check coordinate order")
    xi,eta=_rectify(_ZERO+(y-800000)/(.9999*_A),(x-400000)/(.9999*_A),_INVERSE)
    t=sin(xi)/hypot(sinh(eta),cos(xi))
    lon=_LON0+atan2(sinh(eta),cos(xi))
    # EPSG's rectangular metadata extent is a preliminary guard only.
    require(radians(171.99)<=lon<=radians(176.12) and
            _conformal(radians(-39.01))<=atan(t)<=_conformal(radians(-34.10)),
            "Outside EPSG:2105 bounding coordinates. Verify the survey circuit")
    return _forward(t,lon,173.,1600000.)


def _forward(t,lon,meridian,false_east):
    dl=lon-radians(meridian)
    north,east=_rectify(atan2(t,cos(dl)),asinh(sin(dl)/hypot(t,cos(dl))),_FORWARD)
    return false_east+.9996*_A*east,10000000+.9996*_A*north


# Area-of-use rectangles from the local EPSG database. A point inside
# the rectangle may still be outside the applicable onshore datum.
_EXTENTS={"EPSG:2193":(166.37,-47.33,178.63,-34.1),
          "EPSG:7849":(108.,-37.84,114.01,-10.72),
          "EPSG:7850":(114.,-38.53,120.01,-12.06),
          "EPSG:7851":(120.,-38.07,126.01,-10.46),
          "EPSG:7852":(125.99,-37.38,132.,-9.1),
          "EPSG:7853":(132.,-40.71,138.01,-8.88),
          "EPSG:7854":(138.,-48.19,144.01,-9.08),
          "EPSG:7855":(144.,-50.89,150.01,-9.23),
          "EPSG:7856":(150.,-58.96,156.,-13.87)}


def geodetic_to_grid(lon_lat,source_crs,target_crs):
    """Same-datum projection only. Inputs longitude then latitude in degrees."""
    lon,lat=xy(lon_lat,"longitude, latitude")
    require(isinstance(target_crs,str) and target_crs in _EXTENTS,"Unknown projection target")
    west,south,east,north=_EXTENTS[target_crs]
    require(west<=lon<=east and south<=lat<=north,
            "Outside the declared projection extent. Check grid, zone and axis order")
    nz=target_crs=="EPSG:2193"
    require(source_crs==("EPSG:4959" if nz else "EPSG:7843"),"The ellipsoid and projected datum must match")
    meridian=173. if nz else 6*int(target_crs[-2:])-183.
    return _forward(tan(_conformal(radians(lat))),radians(lon),meridian,1600000. if nz else 500000.)


def nztm_to_geodetic(point):
    """NZTM2000 east, north in metres to longitude, latitude in NZGD2000 degrees."""
    e,n=xy(point,"NZTM2000 coordinates")
    require(950000<=e<=2200000 and 4500000<=n<=6300000,"Check NZTM2000 coordinates")
    xi,eta=_rectify((n-10000000)/(.9996*_A),(e-1600000)/(.9996*_A),_INVERSE)
    lon=173.+degrees(atan2(sinh(eta),cos(xi)))
    sphere=asinh(sin(xi)/hypot(sinh(eta),cos(xi)))
    tangent=sinh(sphere)
    # Invert the conformal latitude by fixed-point iteration on tan(phi).
    for _ in range(8):
        tangent=sinh(sphere+_E*atanh(_E*tangent/hypot(1.,tangent)))
    lat=degrees(atan(tangent))
    w,s,u,v=_EXTENTS["EPSG:2193"]
    require(w-1e-11<=lon<=u+1e-11 and s-1e-11<=lat<=v+1e-11,"Check NZTM2000 area of use")
    return lon,lat
