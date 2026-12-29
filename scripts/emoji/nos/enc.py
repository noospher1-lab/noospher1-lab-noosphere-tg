
import sys,os,subprocess
from multiprocessing import Pool
from shot import page,frame,fit
from playwright.sync_api import sync_playwright
os.makedirs("o",exist_ok=True)
def job(a):
    set,ks=a; z,pre,brs,lim=(512,"ns",(500,430,360,300,240),250) if set=="S" else (100,"ne",(105,88,72,58),62)
    with sync_playwright() as p:
        b,g=page(p); fit(g,ks,set)
        for k in ks:
            raw=b"".join(frame(g,k,f,z,set).convert("RGBA").tobytes() for f in range(90)); out=f"o/{pre}_{k}.webm"
            for br in brs:
                for ps in (1,2): subprocess.run(["ffmpeg","-y","-loglevel","error","-f","rawvideo","-pix_fmt","rgba","-s",f"{z}x{z}","-r","30","-i","-","-c:v","libvpx-vp9","-pix_fmt","yuva420p","-b:v",f"{br}k","-pass",str(ps),"-passlogfile",f"/tmp/n{set}{k}","-auto-alt-ref","0","-an","-t","3",out],input=raw,check=True)
                if os.path.getsize(out)<=lim*1024: break
            print(set,k,os.path.getsize(out)//1024,br,flush=True)
        b.close()
if __name__=="__main__":
    with sync_playwright() as p: b,g=page(p); S=g.evaluate("Object.keys(S)"); E=g.evaluate("Object.keys(E)"); b.close()
    with Pool(2) as q: q.map(job,[("S",S[::2]),("S",S[1::2]),("E",E[::2]),("E",E[1::2])],chunksize=1)
