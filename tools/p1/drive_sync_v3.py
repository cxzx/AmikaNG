import sys, time
from pathlib import Path
sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
from playwright.sync_api import sync_playwright
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
SRC = ROOT / "kaggle_publish" / "p1_v3_out"
URL = "https://drive.google.com/drive/folders/17_ek-poTtTktYxBWuV1xite2MyoasThf"
FILES = [SRC/"best.npz", SRC/"best.meta.json", SRC/"ckpt"/"best.pt", SRC/"ckpt"/"last.pt",
         SRC/"relay_meta.json", SRC/"tokenizer.json", SRC/"amika-ng-p1-train-gpu.log"]
LOG = ROOT / "kaggle_publish" / "drive_sync_v3.log"

def log(*a):
    line = " ".join(str(x) for x in a)
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")

def body(page):
    try: return page.locator("body").inner_text()
    except Exception: return ""

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=True,
        viewport={"width":1400,"height":950}, args=["--disable-blink-features=AutomationControlled"])
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto(URL, timeout=60000); page.wait_for_timeout(5000)
    log("OPEN", page.url)
    loc = page.get_by_text("ckpt_v3", exact=True)
    if loc.count() > 0:
        loc.first.dblclick(); page.wait_for_timeout(4000)
        log("ENTERED existing ckpt_v3", page.url)
    else:
        page.get_by_text("新建", exact=True).first.click(); page.wait_for_timeout(1200)
        page.locator('[role="menuitem"]:has-text("新建文件夹")').first.click(); page.wait_for_timeout(1500)
        page.locator('input[aria-label="新文件夹"]').first.fill("ckpt_v3"); page.wait_for_timeout(300)
        page.get_by_role("button", name="创建").first.click(); page.wait_for_timeout(3500)
        page.get_by_text("ckpt_v3", exact=True).first.dblclick(); page.wait_for_timeout(3500)
        log("CREATED ckpt_v3", page.url)
    files = [str(f) for f in FILES if Path(f).is_file()]
    log("FILES", [(Path(f).name, Path(f).stat().st_size) for f in files])
    page.get_by_text("新建", exact=True).first.click(); page.wait_for_timeout(1200)
    with page.expect_file_chooser(timeout=20000) as fc:
        page.locator('[role="menuitem"]:has-text("上传文件")').first.click()
    fc.value.set_files(files)
    t0 = time.time(); last = 0
    while time.time() - t0 < 3000:
        page.wait_for_timeout(10000)
        txt = body(page)
        names = [Path(f).name for f in files]
        missing = [n for n in names if n not in txt]
        busy = any(k in txt for k in ["正在上传", "上传中", "剩余时间", "准备上传"])
        elapsed = int(time.time()-t0)
        if elapsed - last >= 60:
            log("WAIT", elapsed, "missing=", missing, "busy=", busy); last = elapsed
        if not missing and not busy:
            page.wait_for_timeout(8000)
            log("DONE", elapsed, "s")
            break
    else:
        log("TIMEOUT", int(time.time()-t0))
    log("FINAL", page.url)
    log("TAIL", body(page)[-1200:].replace("\n", " | "))
    ctx.close()
