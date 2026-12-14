import sys, glob, cv2
sys.path.insert(0, "/home/claude/LMap LiDAR")
from obralidar.fotos_orto import leer_foto
from obralidar.fotogrametria import _altitud_gps
fs = sorted(glob.glob("/mnt/user-data/uploads/Documents/DJI_001/*.JPG"))[:50]
vw = cv2.VideoWriter("/tmp/vid/DJI_0001.MP4", cv2.VideoWriter_fourcc(*"mp4v"), 30, (1920, 1440))
srt = []
def ts(s): h=int(s//3600); m=int(s%3600//60); x=s%60; return f"{h:02d}:{m:02d}:{int(x):02d},{int(round((x%1)*1000)):03d}"
k = 0
for i, f in enumerate(fs):
    im = cv2.resize(cv2.imread(f), (1920, 1440), interpolation=cv2.INTER_AREA)
    ft = leer_foto(f); alt = _altitud_gps(f)
    for r in range(15):
        vw.write(im); t0 = k / 30; k += 1
        srt.append(f"{k}\n{ts(t0)} --> {ts(k/30)}\n<font size=\"28\">FrameCnt: {k}, DiffTime: 33ms\n[iso: 100] [shutter: 1/500.0] [fnum: 2.8] [ev: 0] [latitude: {ft.lat:.6f}] [longitude: {ft.lon:.6f}] [rel_alt: {ft.alt_rel:.3f} abs_alt: {alt:.3f}] </font>\n")
vw.release()
open("/tmp/vid/DJI_0001.SRT", "w").write("\n".join(srt))
print("ok", k)
