"""识屏：截图 + 离线 OCR（Windows 自带 Windows.Media.Ocr），给同事一双能看屏幕的眼睛。

用法：
  python screen.py grab            截一张存到 D:\AmikaNG\artifacts\screen\
  python screen.py ocr <png>       识别图片文字
  python screen.py look            截图并识别，输出可直接塞进提示词的文本
  python screen.py langs           本机可用的 OCR 语言
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path

OUT = Path(r"D:\AmikaNG\artifacts\screen")
JOURNAL = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\logs\journal.jsonl")
MAX_CHARS = 2600


def _journal(kind: str, **kw) -> None:
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": kind}
        rec.update(kw)
        with JOURNAL.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _ps(script: str, timeout: int = 90) -> str:
    f = Path(tempfile.gettempdir()) / f"amika_screen_{abs(hash(script)) % 10**8}.ps1"
    f.write_text(script, encoding="utf-8-sig")
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(f)],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore",
                       timeout=timeout)
    try:
        f.unlink()
    except OSError:
        pass
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "powershell 失败")[:400])
    return r.stdout


GRAB_PS = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$bmp.Save('{out}', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output "$($b.Width)x$($b.Height)"
"""

OCR_PS = r"""
param()
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $t) { $asTask.MakeGenericMethod($t).Invoke($null, @($op)).GetAwaiter().GetResult() }
[Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{img}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = $null
if ('{lang}' -ne 'auto') {
    $l = New-Object Windows.Globalization.Language '{lang}'
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($l)
}
if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($null -eq $engine) { Write-Error 'no-ocr-engine'; exit 3 }
$result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
foreach ($line in $result.Lines) { Write-Output $line.Text }
"""

LANGS_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { Write-Output $_.LanguageTag }
"""


def grab(path: Path | str | None = None) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    p = Path(path) if path else OUT / f"{time.strftime('%Y%m%d-%H%M%S')}-screen.png"
    p.parent.mkdir(parents=True, exist_ok=True)
    _ps(GRAB_PS.format(out=str(p).replace("'", "''")))
    _journal("screen_grab", out=str(p))
    return p


UPSCALE_PS = r"""
Add-Type -AssemblyName System.Drawing
$src = [System.Drawing.Image]::FromFile('{img}')
$w = [int]($src.Width * {k}); $h = [int]($src.Height * {k})
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($src, 0, 0, $w, $h)
$bmp.Save('{out}', [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose(); $src.Dispose()
Write-Output "$w x $h"
"""


def _size(img: Path) -> tuple[int, int]:
    ps = ("Add-Type -AssemblyName System.Drawing;"
          f"$i=[System.Drawing.Image]::FromFile('{str(img).replace(chr(39), chr(39)*2)}');"
          'Write-Output "$($i.Width) $($i.Height)"; $i.Dispose()')
    out = _ps(ps, timeout=60).split()
    return (int(out[0]), int(out[1])) if len(out) >= 2 else (0, 0)


def ocr(img: Path | str, lang: str = "auto") -> str:
    img = Path(img)
    if not img.exists():
        raise RuntimeError(f"图片不存在：{img}")
    use, tmp_scaled = img, None
    try:
        w, _h = _size(img)
        if 0 < w < 2400:  # 小图先放大，Windows OCR 在小字上错得厉害
            k = min(3.0, max(2.0, 2400 / max(w, 1)))
            tmp_scaled = Path(tempfile.gettempdir()) / f"amika_ocr_{int(time.time()*1000)}.png"
            _ps(UPSCALE_PS.replace("{img}", str(img).replace("'", "''"))
                .replace("{out}", str(tmp_scaled).replace("'", "''"))
                .replace("{k}", f"{k:.2f}"), timeout=90)
            use = tmp_scaled
    except Exception:  # noqa: BLE001  放大失败就用原图
        use = img
    try:
        out = _ps(OCR_PS.replace("{img}", str(use).replace("'", "''")).replace("{lang}", lang),
                  timeout=120)
    finally:
        if tmp_scaled is not None:
            try:
                tmp_scaled.unlink()
            except OSError:
                pass
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    text = "\n".join(lines)
    _journal("screen_ocr", img=str(img), chars=len(text), lang=lang)
    return text


def langs() -> list[str]:
    return [l.strip() for l in _ps(LANGS_PS).splitlines() if l.strip()]


def look(question: str = "", lang: str = "auto") -> str:
    """截当前屏幕并识别，返回一段可直接给成员看的文本。"""
    p = grab()
    try:
        text = ocr(p, lang)
    except Exception as exc:  # noqa: BLE001
        return f"[识屏失败] {exc}；截图在 {p}"
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n…（后面还有 {len(text) - MAX_CHARS} 字，已截断）"
    head = f"[屏幕内容 {time.strftime('%H:%M:%S')}]" + (f" 关注：{question}" if question else "")
    _journal("screen_look", chars=len(text), question=question[:60])
    return f"{head}\n{text}" if text else f"{head}\n（这一屏没识别到文字，可能是图片或视频画面）"


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "look"
    if cmd == "grab":
        print(grab(sys.argv[2] if len(sys.argv) > 2 else None))
    elif cmd == "ocr":
        print(ocr(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "auto"))
    elif cmd == "look":
        print(look(sys.argv[2] if len(sys.argv) > 2 else ""))
    elif cmd == "langs":
        print("\n".join(langs()))
    else:
        print(__doc__)