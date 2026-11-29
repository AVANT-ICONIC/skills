"""Benchmark v2: fixed 64-frame evaluation set; defects seeded ON sample times."""
import json, subprocess, os
from PIL import Image, ImageDraw
W, H, FPS, DUR = 640, 360, 10, 40
N = FPS * DUR
SAMPLES = [(i + 0.5) * DUR / 64 for i in range(64)]
DEFECTS = [
  {"id": "A1", "t": SAMPLES[6],  "win": 0.4, "kind": "red error banner", "salience": "high"},
  {"id": "A2", "t": SAMPLES[18], "win": 0.4, "kind": "green Save button disappears", "salience": "medium"},
  {"id": "A3", "t": SAMPLES[30], "win": 0.4, "kind": "inverted colors", "salience": "high"},
  {"id": "A4", "t": SAMPLES[46], "win": 0.4, "kind": "status text reads FAIL", "salience": "low-small-text"},
  {"id": "A5", "t": SAMPLES[58], "win": 0.4, "kind": "small red dot bottom-right corner", "salience": "low-small-region"},
]
os.makedirs('/tmp/seed2frames', exist_ok=True)
for i in range(N):
    t = i / FPS
    img = Image.new('RGB', (W, H), (245, 245, 248))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 40], fill=(30, 34, 45))
    d.text((12, 12), "Demo App", fill=(240, 240, 240))
    x = 40 + (t * 60) % (W - 120)
    d.rectangle([x, 90, x + 80, 150], fill=(90, 140, 220))
    d.rectangle([40, 200, 200, 250], fill=(60, 180, 90))
    d.text((60, 216), "Save", fill=(255, 255, 255))
    d.text((40, 300), "Status: OK", fill=(20, 20, 20))
    for df in DEFECTS:
        if abs(t - df["t"]) < df["win"] / 2:
            if df["id"] == "A1":
                d.rectangle([0, 40, W, 80], fill=(200, 30, 30)); d.text((12, 52), "ERROR", fill=(255,255,255))
            elif df["id"] == "A2":
                d.rectangle([40, 200, 200, 250], fill=(245, 245, 248))
            elif df["id"] == "A3":
                img = Image.eval(img, lambda px: 255 - px)
            elif df["id"] == "A4":
                d.rectangle([35, 295, 250, 320], fill=(245, 245, 248)); d.text((40, 300), "Status: FAIL", fill=(200, 0, 0))
            elif df["id"] == "A5":
                d.rectangle([W-18, H-18, W-6, H-6], fill=(220, 0, 0))
    img.save(f'/tmp/seed2frames/f{i:05d}.png')
subprocess.run(['ffmpeg','-y','-loglevel','error','-framerate',str(FPS),'-i','/tmp/seed2frames/f%05d.png',
                '-c:v','libx264','-pix_fmt','yuv420p','/tmp/seeded2.mp4'], check=True)
json.dump({"video": "seeded2.mp4", "fps": FPS, "duration": DUR, "resolution": [W, H],
           "eval_frames": 64, "defects": DEFECTS}, open('/tmp/seed2_truth.json','w'), indent=2)
print('seeded2.mp4 + truth written;', len(DEFECTS), 'defects on sample times')
