"""Смайлики для чата из готовых наборов: static/emoji.css (неподвижные, одной картинкой) и static/emoji/*.webp (живые).
Запуск из корня проекта: python scripts/emoji/app.py. Нужны ffmpeg и Pillow."""
import base64, io, os, subprocess, sys
from PIL import Image
sys.path.insert(0, ".")
from app.react import KINDS, TONES
K = list(dict.fromkeys([*KINDS, *TONES])); Z = 72
STILL = {"star": 25, "bulb": 25, "wink": 45, "laugh": 25, "target": 40, "bolt": 15}      # кадр, где вид понятнее всего
os.makedirs("static/emoji", exist_ok=True)
sheet = Image.new("RGBA", (Z * len(K), Z))
for i, k in enumerate(K):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", f"app/packs/e_{k}.webm", "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
    fs = [Image.frombytes("RGBA", (100, 100), raw[j * 40000:(j + 1) * 40000]) for j in range(90)]
    sheet.paste(fs[STILL.get(k, 8)].resize((Z, Z), Image.LANCZOS), (i * Z, 0))
    fs[0].save(f"static/emoji/{k}.webp", save_all=True, append_images=fs[6::6], duration=200, loop=0, quality=50, method=6)
b = io.BytesIO(); sheet.save(b, "WEBP", quality=80, method=6)
with open("static/emoji.css", "w", encoding="utf-8") as f:
    f.write("/* Неподвижные смайлики одной картинкой. Строит scripts/emoji/app.py, руками не править. */\n"
            f".em {{ display: inline-block; flex: none; width: 1em; height: 1em; background: url(data:image/webp;base64,{base64.b64encode(b.getvalue()).decode()}) 0 0 / {len(K)}em 1em no-repeat; }}\n"
            + "".join(f".em-{k} {{ background-position-x: -{i}em; }}\n" for i, k in enumerate(K)) + ".plus3 { background-image: none !important; }\n")
