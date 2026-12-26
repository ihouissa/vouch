"""Local depth-buffered axonometric review. Frames follow actual installation milestones."""
from io import BytesIO
from itertools import groupby
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from ._exchange_geometry import solids
from .intake import Review
from .typography import REGULAR

# Rendering palette for study materials, not measured surface finishes.
MATERIALS={'slab':(193,204,211),'footing':(150,164,177),'rafter':(57,91,116),
           'column':(57,91,116),'bolt':(88,83,76),'plate':(185,106,52),
           'wall':(127,172,173),'roof':(118,151,163)}
PAPER=(242,246,247)
INK=(22,45,59)
ACCENT=(19,115,109)


def milestones(programme):
    tasks=programme['tasks']
    if programme['dated']:
        for day,group in groupby(sorted(tasks,key=lambda t:t['end']),key=lambda t:t['end']):
            yield day,list(group)
    else:
        for i,t in enumerate(tasks,1):
            yield f'Step {i}',[t]


class Camera:
    def __init__(self,objects,width=1000,height=640):
        self.width=width
        self.height=height
        eye=np.array([.73,-1.,.59])
        eye/=np.linalg.norm(eye)
        right=np.cross([0.,0.,1.],eye)
        right/=np.linalg.norm(right)
        self.rotation=np.array([right,np.cross(eye,right),eye]).T
        vertices=np.array([p for body in objects for p in body.vertices()]) @ self.rotation
        self.center=(vertices.max(axis=0)+vertices.min(axis=0))/2
        self.scale=min((width-96)/np.ptp(vertices[:,0]),(height-180)/np.ptp(vertices[:,1]))
        self.pixels=np.full((height,width,3),PAPER,dtype=np.uint8)
        self.depth=np.full((height,width),-np.inf)

    def render(self,body):
        pts=np.asarray(body.vertices())@self.rotation-self.center
        pts*=np.array([self.scale,self.scale,1.])
        pts+=np.array([self.width/2,self.height/2-7,0.])
        base=np.array(MATERIALS.get(body.element['type'],(95,130,158)))
        for face in body.faces():
            a,b,c=pts[list(face)]
            u,v=b-a,c-a
            area=u[0]*v[1]-v[0]*u[1]
            if area<1e-8:
                continue
            x0,y0=np.ceil(np.minimum(np.minimum(a,b),c)[:2]).astype(int)
            x1,y1=np.floor(np.maximum(np.maximum(a,b),c)[:2]).astype(int)
            if x1<x0 or y1<y0:
                continue
            region=np.s_[y0:y1+1,x0:x1+1]
            y,x=np.ogrid[y0:y1+1,x0:x1+1]
            h=((x-a[0])*v[1]-(y-a[1])*v[0])/area
            k=(u[0]*(y-a[1])-u[1]*(x-a[0]))/area
            depth=a[2]+h*u[2]+k*v[2]
            visible=(h>=-1e-9)&(k>=-1e-9)&(h+k<=1.000000001)&(depth>self.depth[region])
            if not visible.any():
                continue
            normal=np.cross(u/[self.scale,self.scale,1],v/[self.scale,self.scale,1])
            light=max(0,normal@[-.35,.75,.55]/np.linalg.norm(normal))
            self.pixels[region][visible]=np.minimum(255,base*(.67+.43*light))
            self.depth[region][visible]=depth[visible]

    def frame(self,i,count,label,task,installed):
        image=Image.fromarray(self.pixels[::-1].copy())
        draw=ImageDraw.Draw(image)
        def text(x,y,value,size,colour=INK):
            draw.text((x,y),value,font=ImageFont.truetype(str(REGULAR) if REGULAR.is_file() else 'DejaVuSans.ttf',size),fill=colour)
        text(36,22,'VOUCH    /    ASSEMBLY REVIEW',14,ACCENT)
        text(36,44,task,23)
        text(800,36,label,21)
        text(36,574,f'{i} / {count}     {installed} elements',16)
        text(627,574,'Illustrative materials   /   For review only',16)
        draw.rectangle((36,609,964,614),fill=(211,221,226))
        draw.rectangle((36,609,36+928*i/count,614),fill=ACCENT)
        return image


def playback(model,programme):
    bodies={s.id:s for s in solids(model)}
    steps=list(milestones(programme))
    if len(steps)>150 or len(bodies)>4000:
        raise Review('Animation too large. Use interactive replay.')
    camera=Camera(bodies.values())
    frames=[]
    installed=set()
    for i,(day,tasks) in enumerate(steps,1):
        for task in tasks:
            for uid in task['parts']:
                if uid not in bodies or uid in installed:
                    raise Review('Missing or repeated activity part '+uid)
                camera.render(bodies[uid])
                installed.add(uid)
        title=' + '.join(dict.fromkeys(t['title'] for t in tasks))
        frames.append(camera.frame(i,len(steps),day,title,len(installed)))
    if installed!=set(bodies):
        raise Review('Unscheduled elements')
    out=BytesIO()
    frames[0].save(out,format='GIF',save_all=True,append_images=frames[1:],
                   loop=0,duration=[900]*(len(frames)-1)+[2400],optimize=False)
    return out.getvalue()
