import sys,base64,io,json,asyncio
from playwright.sync_api import sync_playwright
from PIL import Image
def page(p):
    b=p.chromium.launch(args=["--no-sandbox"]); g=b.new_page(); g.set_content("<canvas id=c width=1024 height=1024></canvas>"); g.on("pageerror",lambda e:print("ERR",e)); g.add_script_tag(content=open("nos.js").read()+";window.S=S;")
    g.evaluate("""async ps=>{PL=await Promise.all(ps.map(s=>new Promise(r=>{const i=new Image();i.onload=()=>r(i);i.src='data:image/png;base64,'+s})));}""",[base64.b64encode(open(f"p/{i}.png","rb").read()).decode() for i in range(90)])
    return b,g
JS="""([k,f,set,raw])=>{const c=document.getElementById('c');X=c.getContext('2d');X.setTransform(1,0,0,1,0,0);X.clearRect(0,0,1024,1024);X.scale(2,2);if(raw){X.translate(128,128);X.scale(.5,.5);(set=='E'?E:S)[k](f/90)}else drawFit(set,k,f);return c.toDataURL('image/png').slice(22)}"""
def frame(g,k,f,z=512,set="S",raw=False): return Image.open(io.BytesIO(base64.b64decode(g.evaluate(JS,[k,f,set,raw])))).resize((z,z),Image.LANCZOS)
def fit(g,ks,set):
    """Рамка сцены по всем кадрам: заметное (не слабое свечение) обязано влезть целиком."""
    for k in ks:
        x0=y0=9e9; x1=y1=-9e9
        for f in range(0,90,3):
            a=frame(g,k,f,256,set,True).getchannel("A").point(lambda v:255 if v>38 else 0).getbbox(); x0=min(x0,a[0]);y0=min(y0,a[1]);x1=max(x1,a[2]);y1=max(y1,a[3])
        x0,y0,x1,y1=[(v*2-128)*2 for v in (x0,y0,x1,y1)]; m=5 if set=="S" else 9; z=min((512-2*m)/(x1-x0),(512-2*m)/(y1-y0),1.35)
        g.evaluate("([k,r])=>{FIT[k]=r}",[set+k,[256-z*(x0+x1)/2,256-z*(y0+y1)/2,z]])
if __name__=="__main__":
    fr=int(sys.argv[1]); set=sys.argv[3] if len(sys.argv)>3 else "S"
    with sync_playwright() as p:
        b,g=page(p); ks=g.evaluate(f"Object.keys({set})"); fit(g,ks,set); z=int(sys.argv[4]) if len(sys.argv)>4 else 300; C=6; R=-(-len(ks)//C); im=Image.new("RGB",(C*z,R*z),(24,34,45) if len(sys.argv)<6 else (255,255,255))
        for i,k in enumerate(ks): a=frame(g,k,fr,z,set); im.paste(a,(i%C*z,i//C*z),a)
        im.save(sys.argv[2]); print(ks)
